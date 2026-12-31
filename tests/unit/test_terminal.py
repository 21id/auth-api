from dataclasses import replace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.application.qr import digest
from app.application.terminal import TerminalLogin, _poll_digest
from app.config import Settings
from app.main import create_app
from tests.fakes import STUDENT

if TYPE_CHECKING:
    from tests.conftest import World

TOKEN = "t" * 40
POLL = "p" * 43


def service(world: World, records: AsyncMock) -> TerminalLogin:
    return TerminalLogin(records, world.users, world.audit, None, "https://auth.test")


async def test_issue_stores_only_digests(world: World) -> None:
    records = AsyncMock()
    out = await service(world, records).issue()
    scan = out["qr"].split("#")[1]
    assert out["qr"] == f"https://auth.test/auth/scan#{scan}"
    assert scan == scan.lower()
    record = records.replace_one.await_args.args[1]
    assert record["scan"] == digest(scan)
    assert record["browser"] == _poll_digest(out["poll"])
    assert record["purpose"] == "terminal"
    assert record["state"] == "pending"
    assert scan not in str(record)
    assert out["poll"] not in str(record)


async def test_poll_consumes_once_and_rechecks_user(world: World) -> None:
    records = AsyncMock()
    svc = service(world, records)
    approved = {"state": "approved", "subject": STUDENT.id, "telegram_id": STUDENT.telegram_id}
    records.find_one_and_delete.side_effect = [approved, None, approved, {"state": "denied"}]
    records.find_one.return_value = None
    assert await svc.poll(POLL) == {
        "status": "approved",
        "subject": STUDENT.id,
        "display": STUDENT.login,
    }
    query = records.find_one_and_delete.await_args.args[0]
    assert query["browser"] == _poll_digest(POLL)
    assert query["purpose"] == "terminal"
    assert (await svc.poll(POLL))["status"] == "expired"
    world.users.users[STUDENT.id] = replace(STUDENT, is_verified=False)
    assert (await svc.poll(POLL))["status"] == "denied"
    assert (await svc.poll(POLL))["status"] == "denied"


async def test_revoked_credential_is_denied(world: World) -> None:
    records = AsyncMock()
    hardware = AsyncMock()
    hardware.active.return_value = False
    svc = TerminalLogin(records, world.users, world.audit, hardware, "https://auth.test")
    records.find_one_and_delete.return_value = {
        "state": "approved",
        "subject": STUDENT.id,
        "method": "passkey",
        "credential_id": "c",
    }
    assert (await svc.poll(POLL))["status"] == "denied"


async def test_http_requires_bearer_and_redirects_scan(world: World) -> None:
    settings = Settings(environment="test", terminal_api_token=SecretStr(TOKEN))
    app = create_app(settings)
    records = AsyncMock()
    app.state.terminal = service(world, records)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://t") as http:
        assert (await http.post("/auth/terminal/issue", json={})).status_code == 403
        bad = {"Authorization": "Bearer nope"}
        assert (await http.post("/auth/terminal/issue", json={}, headers=bad)).status_code == 403
        ok = {"Authorization": f"Bearer {TOKEN}"}
        issued = await http.post("/auth/terminal/issue", json={}, headers=ok)
        assert issued.status_code == 200
        assert set(issued.json()) == {"qr", "poll", "interval", "expires_in"}
        cancel = await http.post("/auth/terminal/cancel", json={"poll": POLL}, headers=ok)
        assert cancel.json() == {"ok": True}
        assert (
            await http.post("/auth/terminal/poll", json={"poll": "x"}, headers=ok)
        ).status_code == 422
        redirect = await http.get("/auth/scan", follow_redirects=False)
        assert redirect.status_code == 307
        assert redirect.headers["location"] == f"{settings.portal_origin}/scan"


async def test_disabled_without_token(client: AsyncClient) -> None:
    response = await client.post(
        "/auth/terminal/issue", json={}, headers={"Authorization": "Bearer "}
    )
    assert response.status_code == 403
