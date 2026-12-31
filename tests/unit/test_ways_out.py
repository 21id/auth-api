"""Cancel, deny and error states: every sign-in page leads somewhere."""

import re
from dataclasses import replace
from typing import TYPE_CHECKING

import httpx
import pytest
from fastapi import status

from app.application.device import DeviceService
from app.application.ports import ClientInfo
from app.domain.errors import (
    AttemptLockedError,
    AttemptStateError,
    BindingError,
    NotFoundError,
    RateLimitedError,
)
from app.infrastructure.hydra import HydraAdminClient
from tests.fakes import STUDENT, FakeUsers
from tests.unit.test_login_security import answer, start

if TYPE_CHECKING:
    from httpx import AsyncClient

    from tests.conftest import World

DENIED = "https://app.example.org/cb?error=access_denied"


def csrf_of(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match
    return match[1]


async def test_cancel_on_the_login_page_tells_the_app(client: AsyncClient, world: World) -> None:
    page = await client.get("/auth/login?login_challenge=lc")
    assert 'action="/auth/login/cancel"' in page.text
    form = {"login_challenge": "lc", "csrf_token": csrf_of(page.text)}
    forged = await client.post("/auth/login/cancel", data={**form, "csrf_token": "x"})
    assert forged.status_code == status.HTTP_403_FORBIDDEN
    assert world.hydra.calls == []
    response = await client.post("/auth/login/cancel", data=form)
    assert response.headers["location"] == DENIED


async def test_nothing_signs_in_after_a_cancel(world: World) -> None:
    flow = await start(world)
    assert await world.login.cancel_attempt(flow.attempt.id, flow.binding_token) == DENIED
    await answer(world, flow)
    with pytest.raises(AttemptStateError):
        await world.login.complete(flow.attempt.id, flow.binding_token)
    assert [name for name, _ in world.hydra.calls] == ["reject_login"]


async def test_only_the_browser_that_started_an_attempt_may_cancel_it(world: World) -> None:
    flow = await start(world)
    with pytest.raises(BindingError):
        await world.login.cancel_attempt(flow.attempt.id, "another-browser")
    assert world.hydra.calls == []


async def test_a_waiting_student_can_choose_another_way(client: AsyncClient, world: World) -> None:
    world.settings.hydra_public_url = "https://hydra.example.org"
    page = await client.get("/auth/login?login_challenge=lc")
    form = {"csrf_token": csrf_of(page.text)}
    waiting = await client.post(
        "/auth/login", data={**form, "login_challenge": "lc", "login": "alice"}
    )
    attempt = waiting.headers["location"]
    assert f'action="{attempt}/restart"' in (await client.get(attempt)).text

    restarted = await client.post(f"{attempt}/restart", data=form)
    assert restarted.headers["location"] == "/auth/login?login_challenge=lc"
    # The abandoned attempt neither signs in nor blocks the next one.
    again = await client.post(
        "/auth/login", data={**form, "login_challenge": "lc2", "login": "alice"}
    )
    assert again.headers["location"].startswith("/auth/login/attempt/")
    assert world.hydra.calls == []


async def test_an_approval_after_leaving_does_nothing(world: World) -> None:
    flow = await start(world)
    await world.login.leave(flow.attempt.id, flow.binding_token)
    await answer(world, flow)
    with pytest.raises(AttemptStateError):
        await world.login.complete(flow.attempt.id, flow.binding_token)


async def test_only_the_owner_may_leave_and_never_a_reported_sign_in(world: World) -> None:
    flow = await start(world)
    with pytest.raises(BindingError):
        await world.login.leave(flow.attempt.id, "another-browser")
    await answer(world, flow, outcome="not_me", chosen=None)
    with pytest.raises(AttemptLockedError):
        await world.login.leave(flow.attempt.id, flow.binding_token)


async def test_a_reported_sign_in_still_leads_back_to_the_app(world: World) -> None:
    flow = await start(world)
    await answer(world, flow, outcome="not_me", chosen=None)
    assert await world.login.cancel_attempt(flow.attempt.id, flow.binding_token) == DENIED


async def test_own_clients_are_named_by_id_not_by_metadata(
    client: AsyncClient, world: World
) -> None:
    for client_id, own in (("21id-docs", True), ("21id-cli", True), ("someone-else", False)):
        world.hydra.client = ClientInfo(
            id=client_id,
            name="21ID",
            metadata={"tier": "first-party"},
            scopes=frozenset({"openid"}),
        )
        page = await client.get("/auth/consent?consent_challenge=cc&lang=en")
        assert ("Made by 21ID" in page.text) is own
        assert ("Unverified application" in page.text) is not own
        await start(world, challenge=client_id)
        assert world.publisher.sent[-1].client_reviewed is own
        world.limiter.open.clear()


async def test_known_students_see_their_account_language(client: AsyncClient, world: World) -> None:
    world.users.users = FakeUsers(replace(STUDENT, language="ru")).users
    english = {"accept-language": "en-US,en"}
    page = await client.get("/auth/consent?consent_challenge=cc", headers=english)
    assert '<html lang="ru">' in page.text
    chosen = await client.get("/auth/consent?consent_challenge=cc&lang=uz", headers=english)
    assert '<html lang="uz">' in chosen.text


async def test_wrong_device_code_can_be_typed_again(client: AsyncClient, world: World) -> None:
    page = await client.get("/auth/device?device_challenge=d&lang=en")
    form = {"device_challenge": "d", "user_code": "ZZZZZZZZ", "csrf_token": csrf_of(page.text)}

    world.hydra.wrong_code = True
    answer_page = await client.post("/auth/device", data=form)
    assert "This code is wrong or has expired." in answer_page.text
    assert 'action="/auth/device"' in answer_page.text
    cancelled = await client.get("/auth/device/cancelled")
    assert "Device not connected" in cancelled.text


async def test_typed_device_codes_keep_their_case(client: AsyncClient) -> None:
    """Hydra's codes mix cases; a phone keyboard must not capitalize them."""
    page = await client.get("/auth/device?device_challenge=d")
    assert 'autocapitalize="none"' in page.text


async def test_styles_are_revalidated_after_a_release(client: AsyncClient) -> None:
    static = await client.get("/auth/static/app.css")
    assert static.headers["cache-control"] == "no-cache"
    assert static.headers["etag"]
    assert (await client.get("/auth")).headers["cache-control"] == "no-store"


async def test_device_codes_cannot_be_guessed(world: World) -> None:
    world.hydra.wrong_code = True
    device = DeviceService(hydra=world.hydra, audit=world.audit, limiter=world.limiter)
    for _ in range(world.limiter.limits.ip_starts):
        with pytest.raises(NotFoundError):
            await device.confirm("d", "ZZZZZZZZ", "203.0.113.7")
    with pytest.raises(RateLimitedError):
        await device.confirm("d", "ZZZZZZZZ", "203.0.113.7")
    with pytest.raises(NotFoundError):
        await device.confirm("d", "ZZZZZZZZ", "198.51.100.9")


async def test_hydra_answers_a_wrong_device_code_with_400() -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(400))
    async with httpx.AsyncClient(transport=transport, base_url="http://hydra") as http:
        with pytest.raises(NotFoundError):
            await HydraAdminClient(http, b"k").accept_device("d", user_code="ZZZZZZZZ")


async def test_oauth_errors_are_branded_and_never_echo_text(client: AsyncClient) -> None:
    page = await client.get(
        "/auth/error?error=invalid_client&error_description=Call+this+number&lang=en"
    )
    assert page.status_code == status.HTTP_400_BAD_REQUEST
    assert "Error code: invalid_client" in page.text
    assert "Call this number" not in page.text
    assert "Pay now" not in (await client.get("/auth/error?error=Pay+now")).text


@pytest.mark.parametrize("login", ["jdoe", "nobody"])
async def test_waiting_for_telegram_offers_the_bot_to_everyone(
    client: AsyncClient, login: str
) -> None:
    page = await client.get("/auth/login?login_challenge=lc")
    sent = await client.post(
        "/auth/login",
        data={"login_challenge": "lc", "csrf_token": csrf_of(page.text), "login": login},
    )
    waiting = await client.get(sent.headers["location"])
    assert "/signin?challenge=lc&amp;method=telegram" in waiting.text
