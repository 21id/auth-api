"""Back, other ways and fast sign-in: one login challenge survives a change of mind."""

from typing import TYPE_CHECKING

import pytest
from fastapi import status
from pydantic import ValidationError

from app.application.login import StartedFlow
from app.config import Settings
from app.domain.attempt import AttemptStatus, RequestContext
from app.domain.errors import (
    AttemptStateError,
    LoginRestartRequiredError,
    MethodUnavailableError,
    RateLimitedError,
)
from tests.unit.test_login_security import HOME, answer, start
from tests.unit.test_ways_out import csrf_of

if TYPE_CHECKING:
    from httpx import AsyncClient, Response

    from tests.conftest import World

AUTHORIZE = "https://hydra.example.org/oauth2/auth?redirect_uri=https://app.example.org/cb"
DEVICE = "https://hydra.example.org/oauth2/device/verify"


def signed_in_portal(client: AsyncClient) -> None:
    client.cookies.set("__Host-21id", "session")


async def submit(client: AsyncClient, name: str, challenge: str = "lc") -> Response:
    page = await client.get("/auth/login", params={"login_challenge": challenge})
    form = {"login_challenge": challenge, "login": name, "csrf_token": csrf_of(page.text)}
    return await client.post("/auth/login", data=form)


@pytest.mark.parametrize("request_url", [AUTHORIZE, DEVICE])
async def test_back_and_a_corrected_nickname_continue(
    client: AsyncClient, world: World, request_url: str
) -> None:
    world.hydra.request_url = request_url
    wrong = await submit(client, "alise")
    assert wrong.status_code == status.HTTP_303_SEE_OTHER
    # The browser's Back button, then the right nickname on the same page.
    right = await submit(client, "alice")
    assert right.headers["location"].startswith("/auth/login/attempt/")
    first, second = world.attempts.items.values()
    assert first.status is AttemptStatus.EXPIRED
    assert second.status is AttemptStatus.PENDING
    await answer(world, StartedFlow(second, ""))
    token = csrf_of((await client.get(right.headers["location"])).text)
    done = await client.post(f"{right.headers['location']}/complete", data={"csrf_token": token})
    assert done.headers["location"] == "https://hydra.example.org/after-login"


async def test_the_replaced_attempt_can_no_longer_sign_in(world: World) -> None:
    flow = await start(world)
    await world.login.submit_login(
        "lc", "alice", context=HOME, locale="", binding_token=flow.binding_token
    )
    await answer(world, flow)
    with pytest.raises(AttemptStateError):
        await world.login.complete(flow.attempt.id, flow.binding_token)


async def test_another_browser_cannot_replace_an_attempt(world: World) -> None:
    await start(world)
    with pytest.raises(AttemptStateError):
        await world.login.submit_login(
            "lc", "ghost", context=HOME, locale="", binding_token="someone-else"
        )


@pytest.mark.parametrize("request_url", [AUTHORIZE, DEVICE])
async def test_other_ways_stay_on_the_same_challenge(
    client: AsyncClient, world: World, request_url: str
) -> None:
    world.hydra.request_url = request_url
    attempt = (await submit(client, "alice")).headers["location"]
    form = {"csrf_token": csrf_of((await client.get(attempt)).text)}
    left = await client.post(f"{attempt}/restart", data=form)
    assert left.headers["location"] == "/auth/login?login_challenge=lc"
    # Choosing another way must not be answered with the portal's one.
    signed_in_portal(client)
    page = await client.get(left.headers["location"])
    assert page.status_code == status.HTTP_200_OK
    assert (await submit(client, "alice")).status_code == status.HTTP_303_SEE_OTHER


async def test_a_challenge_allows_five_attempts(client: AsyncClient, world: World) -> None:
    world.settings.hydra_public_url = "https://hydra.example.org"
    for n in range(5):
        # Different students, so only the challenge's own limit applies.
        assert (await submit(client, f"ghost{n}")).status_code == status.HTTP_303_SEE_OTHER
    sixth = await submit(client, "alice")
    assert sixth.status_code == status.HTTP_409_CONFLICT
    last = list(world.attempts.items.values())[-1]
    form = {"csrf_token": csrf_of((await client.get(f"/auth/login/attempt/{last.id}")).text)}
    # An app's sign-in can still start over; a device's code cannot be reused.
    fresh = await client.post(f"/auth/login/attempt/{last.id}/restart", data=form)
    assert fresh.headers["location"].startswith("https://hydra.example.org/oauth2/auth?")
    world.hydra.request_url = DEVICE
    spent = await client.post(f"/auth/login/attempt/{last.id}/restart", data=form)
    assert spent.status_code == status.HTTP_409_CONFLICT
    assert "on the device" in spent.text


async def test_fallbacks_still_offer_each_method_once(world: World) -> None:
    flow = await start(world)
    world.clock.advance(121)
    view = await world.login.status(flow.attempt.id, flow.binding_token)
    assert view.fallbacks == ("otp_telegram", "otp_email")
    code = await world.login.fallback(
        flow.attempt.id, "otp_telegram", flow.binding_token, context=HOME
    )
    world.clock.advance(301)
    await world.login.status(code.id, flow.binding_token)
    with pytest.raises(MethodUnavailableError):
        await world.login.fallback(
            flow.attempt.id, "otp_telegram", flow.binding_token, context=HOME
        )


async def test_the_limit_names_a_restart(world: World) -> None:
    for n in range(5):
        flow = await world.login.submit_login("lc", f"g{n}", context=HOME, locale="")
        await world.login.leave(flow.attempt.id, flow.binding_token)
    with pytest.raises(LoginRestartRequiredError):
        await start(world)


async def test_a_device_sign_in_cannot_change_account_on_consent(
    client: AsyncClient, world: World
) -> None:
    world.settings.hydra_public_url = "https://hydra.example.org"
    for request_url, expected in ((AUTHORIZE, 303), (DEVICE, 409)):
        world.hydra.request_url = request_url
        page = await client.get("/auth/consent?consent_challenge=cc&lang=en")
        form = {"consent_challenge": "cc", "action": "switch", "csrf_token": csrf_of(page.text)}
        assert (await client.post("/auth/consent", data=form)).status_code == expected


async def test_a_portal_session_is_reused_once_per_sign_in(
    client: AsyncClient, world: World
) -> None:
    world.hydra.request_url = AUTHORIZE
    signed_in_portal(client)
    direct = await client.get("/auth/login?login_challenge=l%26c")
    assert direct.status_code == status.HTTP_303_SEE_OTHER
    assert direct.headers["location"] == "/signin?challenge=l%26c"
    # The portal sends a browser without a live session back: it gets the page.
    back = await client.get("/auth/login?login_challenge=l%26c")
    assert back.status_code == status.HTTP_200_OK


async def test_asking_for_permissions_again_is_not_asking_for_a_new_sign_in(
    client: AsyncClient, world: World
) -> None:
    world.hydra.request_url = f"{AUTHORIZE}&prompt=consent"
    signed_in_portal(client)
    direct = await client.get("/auth/login?login_challenge=lc")
    assert direct.headers["location"] == "/signin?challenge=lc"


@pytest.mark.parametrize(
    "request_url",
    [f"{AUTHORIZE}&prompt=login", f"{AUTHORIZE}&max_age=0", DEVICE],
)
async def test_a_strict_or_device_request_always_gets_the_page(
    client: AsyncClient, world: World, request_url: str
) -> None:
    world.hydra.request_url = request_url
    signed_in_portal(client)
    page = await client.get("/auth/login?login_challenge=lc")
    assert page.status_code == status.HTTP_200_OK


async def test_no_session_and_the_portal_itself_get_the_page(
    client: AsyncClient, world: World
) -> None:
    assert (await client.get("/auth/login?login_challenge=a")).status_code == status.HTTP_200_OK
    world.settings.portal_client_id = world.hydra.client.id
    signed_in_portal(client)
    own = await client.get("/auth/login?login_challenge=b")
    assert own.status_code == status.HTTP_200_OK


async def test_a_campus_address_starts_more_sign_ins(world: World) -> None:
    settings = Settings(
        environment="test",
        limit_ip_starts=1,
        campus_networks="198.51.100.0/24, 2001:db8::/32",
        campus_ip_multiplier=2,
    )
    world.limiter.limits = settings.rate_limits

    async def begin(ip: str, n: int) -> None:
        await world.login.submit_login(
            f"{ip}-{n}", f"ghost{n}", context=RequestContext(ip=ip), locale=""
        )

    for campus in ("198.51.100.4", "2001:db8::7"):
        await begin(campus, 1)
        await begin(campus, 2)
        with pytest.raises(RateLimitedError):
            await begin(campus, 3)
    await begin("203.0.113.1", 1)
    with pytest.raises(RateLimitedError):
        await begin("203.0.113.1", 2)


def test_everyone_is_not_a_campus() -> None:
    with pytest.raises(ValidationError):
        Settings(environment="test", campus_networks="0.0.0.0/0")


async def test_the_catalog_names_admin_granted_scopes(client: AsyncClient) -> None:
    scopes = {row["id"]: row for row in (await client.get("/auth/scopes")).json()}
    assert scopes["school:students:read"]["admin_granted"] is True
    assert scopes["email"]["admin_granted"] is False
