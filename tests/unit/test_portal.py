from dataclasses import replace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient

from app.application.portal import PortalHandoff, PortalLogin
from app.domain.errors import BindingError
from app.main import create_app
from tests.fakes import STUDENT

if TYPE_CHECKING:
    from tests.conftest import World


async def test_unlinked_email_handoff_is_bound_and_consumed_once(world: World) -> None:
    world.users.users[STUDENT.id] = replace(STUDENT, telegram_id=None)
    records = AsyncMock()
    records.handoff.return_value = PortalHandoff("lc", STUDENT.id, "email")
    records.bound.side_effect = [False, True, True]
    records.consume.side_effect = [True, False]
    app = create_app(world.settings)
    app.state.services = world.services
    app.state.portal_login = PortalLogin(records, world.hydra, world.users, world.audit)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://testserver"
    ) as client:
        start = await client.get("/auth/login?login_challenge=lc")
        assert start.cookies.get("21id_portal")
        assert "/signin?challenge=lc&amp;method=email" in start.text
        assert "/signin?challenge=lc&amp;method=face" in start.text
        path = "/auth/portal/complete"
        payload = {"token": "a" * 43}

        wrong_origin = await client.post(
            path, data=payload, headers={"Origin": "https://other.test"}
        )
        assert wrong_origin.status_code == 403
        records.handoff.assert_not_awaited()

        headers = {"Origin": world.settings.portal_origin}
        wrong_browser = await client.post(path, data=payload, headers=headers)
        assert wrong_browser.status_code == 403
        records.consume.assert_not_awaited()

        complete = await client.post(
            path, data=payload, headers={"Origin": "null", "Sec-Fetch-Site": "same-origin"}
        )
        assert complete.status_code == 303
        assert world.hydra.calls[-1][1]["subject"] == STUDENT.id
        assert world.hydra.calls[-1][1]["amr"] == ["email"]
        assert (await client.post(path, data=payload, headers=headers)).status_code == 404
        assert len(world.hydra.calls) == 1


async def test_unbound_portal_requests_leave_handoff_untouched(world: World) -> None:
    records = AsyncMock()
    service = PortalLogin(records, world.hydra, world.users, world.audit)
    with pytest.raises(BindingError):
        await service.complete("token", None)
    records.handoff.assert_not_awaited()
