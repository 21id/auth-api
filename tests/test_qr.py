from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest

from app.application.qr import QRLogin, digest
from app.domain.attempt import RequestContext
from app.domain.errors import BindingError
from tests.fakes import STUDENT

if TYPE_CHECKING:
    from httpx import AsyncClient

    from tests.conftest import World


async def test_issue_separates_browser_and_scanner(world: World) -> None:
    records = AsyncMock()
    service = QRLogin(records, world.hydra, world.users, world.audit)
    context = RequestContext("203.0.113.7", "Chrome on macOS", "Tashkent", "Uzbekistan")
    pair = await service.issue("challenge", "browser", context)
    assert pair
    token, poll = pair
    record = records.replace_one.await_args.args[1]
    assert record["scan"] == digest(token)
    assert record["browser"] == digest("browser" + poll)
    assert token != poll
    assert record["secure"] is False
    assert (record["ip"], record["device"]) == ("203.0.113.7", "Chrome on macOS")
    assert (record["city"], record["country"]) == ("Tashkent", "Uzbekistan")
    assert record["state"] == "pending"
    assert token not in str(record)
    assert poll not in str(record)
    world.hydra.skip = True
    assert await service.issue("challenge", "browser", context) is None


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


async def test_face_approval_needs_face_sign_in_and_a_current_enrolment(world: World) -> None:
    records, faces = AsyncMock(), AsyncMock()
    record = {
        "state": "approved",
        "subject": STUDENT.id,
        "method": "face",
        "credential_id": "3",
        "challenge": "lc",
    }
    records.find_one_and_delete.return_value = record
    service = QRLogin(records, world.hydra, world.users, world.audit)
    with pytest.raises(BindingError):
        await service.poll("key", "browser")
    service.faces = faces
    faces.active_face.return_value = False
    with pytest.raises(BindingError):
        await service.poll("key", "browser")
    faces.active_face.return_value = True
    assert (await service.poll("key", "browser"))["status"] == "approved"
    assert world.hydra.calls[-1][1]["amr"] == ["qr", "face"]


async def test_qr_posts_require_csrf(client: AsyncClient) -> None:
    for path in ("issue", "poll"):
        response = await client.post(
            "/auth/qr/" + path, data={"challenge": "lc", "poll": "a" * 43, "csrf_token": "fake"}
        )
        assert response.status_code == 403
