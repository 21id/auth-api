from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

from app.application.qr import QRLogin, digest
from tests.fakes import STUDENT

if TYPE_CHECKING:
    from httpx import AsyncClient

    from tests.conftest import World


async def test_issue_separates_browser_and_scanner(world: World) -> None:
    records = AsyncMock()
    service = QRLogin(records, world.hydra, world.users, world.audit)
    pair = await service.issue("challenge", "browser")
    assert pair
    token, poll = pair
    record = records.replace_one.await_args.args[1]
    assert record["scan"] == digest(token)
    assert record["browser"] == digest("browser" + poll)
    assert token != poll
    assert record["secure"] is False
    assert record["state"] == "pending"
    assert token not in str(record)
    assert poll not in str(record)
    world.hydra.skip = True
    assert await service.issue("challenge", "browser") is None


async def test_once_only_approval(world: World) -> None:
    records = AsyncMock()
    service = QRLogin(records, world.hydra, world.users, world.audit)
    records.find_one_and_delete.side_effect = [
        {
            "state": "approved",
            "subject": STUDENT.id,
            "telegram_id": STUDENT.telegram_id,
            "challenge": "lc",
        },
        None,
        {"state": "denied"},
    ]
    records.find_one.return_value = None
    assert (await service.poll("key", "browser"))["status"] == "approved"
    query = records.find_one_and_delete.await_args.args[0]
    assert query["browser"] == digest("browserkey")
    assert "$gt" in query["expires_at"]
    assert (await service.poll("key", "browser"))["status"] == "expired"
    assert (await service.poll("new", "browser"))["status"] == "denied"
    assert len(world.hydra.calls) == 1


async def test_qr_posts_require_csrf(client: AsyncClient) -> None:
    for path in ("issue", "poll"):
        response = await client.post(
            "/auth/qr/" + path, data={"challenge": "lc", "poll": "a" * 43, "csrf_token": "fake"}
        )
        assert response.status_code == 403
