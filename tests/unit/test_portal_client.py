"""The student portal signs in through the hosted pages as a first-party client."""

from dataclasses import replace
from typing import TYPE_CHECKING

from app.application.consent import ConsentRedirect

if TYPE_CHECKING:
    from tests.conftest import World


async def test_portal_is_granted_without_a_consent_screen(world: World) -> None:
    world.hydra.client = replace(world.hydra.client, id="21id-portal", scopes=frozenset({"openid"}))
    assert isinstance(await world.consent.begin("cc"), ConsentRedirect)
    call = world.hydra.calls[-1][1]
    assert call["grant_scope"] == ["openid"]
    assert call["remember"] is False


async def test_other_apps_still_ask(world: World) -> None:
    assert not isinstance(await world.consent.begin("cc"), ConsentRedirect)
