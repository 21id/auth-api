"""A reload shows no page while the student is signed in and has answered the same request."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from pydantic import ValidationError

from app.application.claims import AppProfile
from app.application.consent import ConsentPrompt, ConsentRedirect
from app.application.ports import PastConsent
from app.config import Settings
from app.infrastructure.hydra import HydraAdminClient
from tests.fakes import REQUEST_URL, STUDENT

if TYPE_CHECKING:
    from collections.abc import Collection

    from httpx import AsyncClient

    from app.application.claims import ScopeSpec
    from tests.conftest import World

DEVICE = "https://hydra.example.org/oauth2/device/verify?client_id=x"
MONTH = 2_592_000


async def asked(world: World) -> bool:
    return isinstance(await world.consent.begin("cc"), ConsentPrompt)


async def test_the_same_request_is_answered_once(world: World) -> None:
    world.hydra.scopes = ("openid", "profile", "email", "phone")
    assert await asked(world)
    await world.consent.accept("cc", ["email"])
    assert world.hydra.calls[-1][1]["remember_for"] == MONTH
    # The phone was left off: that is an answer too, and it is repeated as it was given.
    assert isinstance(await world.consent.begin("cc"), ConsentRedirect)
    assert world.hydra.calls[-1][1]["grant_scope"] == ["openid", "profile", "email"]
    assert world.audit.events[-1][1]["skipped"] is True


async def test_new_scopes_ask_again_and_old_ones_do_not(world: World) -> None:
    world.hydra.scopes = ("openid", "profile")
    await world.consent.accept("cc", [])
    world.hydra.scopes = ("openid", "profile", "email")
    assert await asked(world)
    await world.consent.accept("cc", ["email"])
    for scopes in (("openid", "profile"), ("openid", "profile", "email")):
        world.hydra.scopes = scopes
        assert not await asked(world)
        assert world.hydra.calls[-1][1]["grant_scope"] == list(scopes)


async def test_the_newest_answer_about_a_scope_wins(world: World) -> None:
    world.hydra.scopes = ("openid", "email")
    await world.consent.accept("cc", ["email"])
    world.hydra.request_url = f"{REQUEST_URL}&prompt=consent"
    assert await asked(world)
    await world.consent.accept("cc", [])
    world.hydra.request_url = REQUEST_URL
    # Hydra itself would still find the first, wider answer.
    world.hydra.skip = True
    assert not await asked(world)
    assert world.hydra.calls[-1][1]["grant_scope"] == ["openid"]


async def test_repeating_an_answer_does_not_prolong_it(world: World) -> None:
    now = datetime.now(UTC)
    scopes = frozenset({"openid"})
    world.hydra.remembered = [
        PastConsent(scopes, scopes, now - timedelta(days=29), now + timedelta(days=1))
    ]
    assert not await asked(world)
    assert 86_000 < world.hydra.calls[-1][1]["remember_for"] <= 86_400


async def test_revoked_access_asks_again(world: World) -> None:
    await world.consent.accept("cc", [])
    assert not await asked(world)
    world.hydra.remembered.clear()
    # Even if Hydra says it may be skipped.
    world.hydra.skip = True
    assert await asked(world)


class Profiles:
    required: frozenset[str] = frozenset()

    async def actions(self, ids: Collection[str] | None, *, sandbox: bool) -> list[ScopeSpec]:
        return []

    async def profile(self, client_id: str) -> AppProfile:
        return AppProfile(required=self.required)


async def test_a_scope_that_became_required_is_asked_about(world: World) -> None:
    profiles = Profiles()
    world.consent._actions = profiles
    world.hydra.scopes = ("openid", "email", "phone")
    await world.consent.accept("cc", ["phone"])
    assert not await asked(world)
    profiles.required = frozenset({"email"})
    prompt = await world.consent.begin("cc")
    assert isinstance(prompt, ConsentPrompt)
    assert [scope.name for scope in prompt.locked] == ["openid", "email"]
    assert [scope.name for scope in prompt.optional] == ["phone"]
    await world.consent.accept("cc", [])
    assert world.hydra.calls[-1][1]["grant_scope"] == ["openid", "email"]


@pytest.mark.parametrize(
    "request_url",
    [
        DEVICE,
        "https://hydra.example.org/oauth2/auth?redirect_uri=http://127.0.0.1:9000/cb",
        "https://hydra.example.org/oauth2/auth?redirect_uri=myapp://cb",
    ],
)
async def test_codes_and_claimable_addresses_are_never_silent(
    client: AsyncClient, world: World, request_url: str
) -> None:
    await world.consent.accept("cc", [])
    world.hydra.request_url = request_url
    world.hydra.skip = True
    assert await asked(world)
    await world.consent.accept("cc", [])
    assert world.hydra.calls[-1][1]["remember"] is False
    page = await client.get("/auth/login?login_challenge=lc")
    assert page.status_code == httpx.codes.OK
    assert 'action="/auth/login/remembered"' in page.text


async def test_managing_apps_is_confirmed_every_time(world: World) -> None:
    world.hydra.client = replace(
        world.hydra.client, id="21id-docs", scopes=frozenset({"openid", "apps:manage"})
    )
    world.hydra.scopes = ("openid", "apps:manage")
    await world.consent.accept("cc", ["apps:manage"])
    assert world.hydra.calls[-1][1]["remember"] is False
    assert await asked(world)


async def test_a_remembered_sign_in_shows_no_page(client: AsyncClient, world: World) -> None:
    world.hydra.skip = True
    result = await client.get("/auth/login?login_challenge=lc")
    assert result.headers["location"] == "https://hydra.example.org/after-login"
    assert world.hydra.calls[-1][1]["subject"] == STUDENT.id


async def test_a_locked_account_is_not_signed_in_silently(
    client: AsyncClient, world: World
) -> None:
    world.hydra.skip = True
    world.users.users = {
        key: replace(user, is_verified=False) for key, user in world.users.users.items()
    }
    page = await client.get("/auth/login?login_challenge=lc")
    assert page.status_code == httpx.codes.OK
    assert world.hydra.calls == []


async def test_the_portal_learns_which_login_session_to_end(
    client: AsyncClient, world: World
) -> None:
    for scopes in (("openid",), ("openid",)):
        world.hydra.scopes = scopes
        response = await client.get("/auth/consent?consent_challenge=cc")
        cookie = next(
            value
            for value in response.headers.get_list("set-cookie")
            if value.startswith("21id_login=sid;")
        )
        assert "HttpOnly" in cookie
        assert f"Max-Age={MONTH}" in cookie
        assert "Path=/;" in cookie
        await world.consent.accept("cc", [])


def test_a_remembered_login_always_ends() -> None:
    settings = Settings(environment="test", _env_file=None)
    assert (settings.remember_login, settings.remember_login_seconds) == (True, MONTH)
    for seconds in (0, MONTH + 1):
        with pytest.raises(ValidationError):
            Settings(environment="test", remember_login_seconds=seconds, _env_file=None)


async def test_hydra_answers_are_read_from_every_page() -> None:
    now = datetime.now(UTC)

    def row(client: str, minutes: int, **extra: Any) -> dict[str, Any]:
        return {
            "consent_request": {"client": {"client_id": client}, "requested_scope": ["openid"]},
            "grant_scope": ["openid"],
            "remember": True,
            "remember_for": 3600,
            "handled_at": (now - timedelta(minutes=minutes)).isoformat(),
            **extra,
        }

    pages = {
        None: [row("app", 30), row("other", 1), row("app", 61), row("app", 2, remember=False)],
        "two": [row("app", 5)],
    }

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.params["subject"] == STUDENT.id
        token = request.url.params.get("page_token")
        path = f"{request.url.path}?page_size=500&page_token=two&subject={STUDENT.id}"
        headers = {} if token else {"link": f'<{path}>; rel="next"'}
        return httpx.Response(200, json=pages[token], headers=headers)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), base_url="https://hydra.example"
    ) as http:
        found = await HydraAdminClient(http, b"key" * 16).past_consents(STUDENT.id, "app")
    assert [round((now - past.answered_at).total_seconds() / 60) for past in found] == [5, 30]
