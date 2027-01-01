"""A face, card or QR approval is not a fresh sign-in for 21ID's CLI and docs."""

from dataclasses import replace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest

from app.application.portal import PortalHandoff, PortalLogin
from tests.fakes import STUDENT

if TYPE_CHECKING:
    from tests.conftest import World


@pytest.mark.parametrize(
    ("auth_time", "cli", "asks"),
    [(None, True, True), (1_700_000_000, True, False), (None, False, False)],
)
async def test_the_cli_is_sent_to_telegram_when_the_age_is_unknown(
    world: World, *, auth_time: int | None, cli: bool, asks: bool
) -> None:
    world.hydra.client = replace(world.hydra.client, id="21id-cli" if cli else "other")
    records = AsyncMock()
    records.handoff.return_value = PortalHandoff(
        "lc", STUDENT.id, "face", credential_id="2", auth_time=auth_time
    )
    service = PortalLogin(
        records,
        world.hydra,
        world.users,
        world.audit,
        face_enabled=True,
        first_party=frozenset({"21id-cli"}),
    )
    url = await service.complete("token", "browser")
    accepted = [name for name, _ in world.hydra.calls if name == "accept_login"]
    assert (url == "/auth/login?login_challenge=lc") is asks
    assert bool(accepted) is not asks
