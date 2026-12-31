"""Sources behind proxies, per-source limits, and consent answered in Telegram."""

import asyncio
import json
import re
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.api.context import client_ip
from app.api.i18n import CATALOGS
from app.application.claims import Provider, ScopeSpec
from app.application.login import StartedFlow
from app.application.results import handle_result
from app.config import Settings
from app.domain import signing
from app.domain.attempt import Attempt, AttemptStatus, RequestContext
from app.domain.errors import AttemptLockedError, AttemptStateError, RateLimitedError
from app.domain.policy import RateLimits
from app.infrastructure.security_events import security_event
from tests.fakes import START, STUDENT

if TYPE_CHECKING:
    from httpx import Response

    from tests.conftest import World

SECRET = b"s" * 32
STRANGER = RequestContext(ip="198.51.100.9")
HOME = RequestContext(ip="203.0.113.7", device="Chrome on macOS", city="Tashkent")


async def start(world: World, challenge: str = "lc", context: RequestContext = HOME) -> StartedFlow:
    return await world.login.submit_login(challenge, "alice", context=context, locale="en")


async def answer(world: World, flow: StartedFlow, **fields: object) -> None:
    payload = {
        "v": 2,
        "attempt_id": flow.attempt.id,
        "outcome": "chosen",
        "chosen": flow.attempt.number,
        "consent": None,
        "granted_scopes": [],
        "at": int(datetime.now(UTC).timestamp()),
        **fields,
    }
    raw = json.dumps(signing.with_signature(SECRET, payload))
    await handle_result(world.login, SECRET, raw)


async def signed_in(world: World, flow: StartedFlow) -> None:
    await world.login.complete(flow.attempt.id, flow.binding_token)


def granted_scopes(world: World) -> list[list[str]]:
    return [call["grant_scope"] for name, call in world.hydra.calls if name == "accept_consent"]


@pytest.mark.parametrize(
    ("peer", "forwarded", "expected"),
    [
        ("10.0.0.2", "203.0.113.7", "203.0.113.7"),
        ("10.0.0.2", "198.51.100.1", "198.51.100.1"),
        # The client prepended a fake address; only the proxy-appended hop counts.
        ("10.0.0.2", "1.1.1.1, 203.0.113.7", "203.0.113.7"),
        ("10.0.0.2", "203.0.113.7, 10.0.0.3", "203.0.113.7"),
        ("10.0.0.2", "not-an-ip", "10.0.0.2"),
        ("192.0.2.5", "203.0.113.7", "192.0.2.5"),
    ],
)
async def test_client_ip_behind_trusted_proxies(peer: str, forwarded: str, expected: str) -> None:
    app = FastAPI()
    app.state.settings = Settings(environment="test", trusted_proxies="10.0.0.0/8")

    @app.get("/")
    async def who(request: Request) -> str:
        return client_ip(request)

    transport = ASGITransport(app=app, client=(peer, 1234))
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        response = await http.get("/", headers={"X-Forwarded-For": forwarded})
    assert response.json() == expected


@pytest.mark.parametrize("value", ["*", "0.0.0.0/0", "::/0", "proxy.local"])
def test_trusting_everyone_is_refused(value: str) -> None:
    with pytest.raises(ValidationError):
        Settings(environment="test", trusted_proxies=value)


async def test_stranger_not_me_does_not_lock_the_student_out(world: World) -> None:
    flow = await start(world, "bad", STRANGER)
    await answer(world, flow, outcome="not_me", chosen=None)
    with pytest.raises(AttemptLockedError):
        await start(world, "bad-2", STRANGER)
    assert (await start(world)).attempt.status is AttemptStatus.PENDING


async def test_stranger_holding_a_request_does_not_block_the_student(world: World) -> None:
    await start(world, "a", STRANGER)
    with pytest.raises(RateLimitedError):
        await start(world, "b", STRANGER)
    assert (await start(world)).attempt.status is AttemptStatus.PENDING


async def test_unfamiliar_sources_share_a_budget_a_familiar_one_skips(world: World) -> None:
    flow = await start(world)
    await answer(world, flow)
    await signed_in(world, flow)
    world.limiter.limits = RateLimits(target_starts=2)
    world.limiter.counts.clear()
    for n in range(2):
        await start(world, f"s{n}", RequestContext(ip=f"198.51.100.{n}"))
    with pytest.raises(RateLimitedError):
        await start(world, "s9", RequestContext(ip="198.51.100.99"))
    assert (await start(world, "home")).attempt.status is AttemptStatus.PENDING


async def test_unknown_nicknames_count_against_the_source(world: World) -> None:
    world.limiter.limits = RateLimits(ip_starts=2)
    for name in ("ghost1", "ghost2"):
        await world.login.submit_login(name, name, context=STRANGER, locale="")
    with pytest.raises(RateLimitedError):
        await world.login.submit_login("lc", "ghost3", context=STRANGER, locale="")


async def test_push_carries_context_and_offers_chat_consent(world: World) -> None:
    world.hydra.scopes = ("openid", "profile", "email")
    await start(world)
    payload = world.publisher.sent[0].to_payload()
    assert payload["v"] == 2
    assert (payload["ip"], payload["city"], payload["country"]) == (HOME.ip, "Tashkent", None)
    assert payload["app"] == {"name": "Demo app", "domain": "app.example.org", "reviewed": False}
    assert payload["consent_mode"] == "chat"
    assert [s["id"] for s in payload["scopes"]] == ["profile", "email"]
    assert payload["consent_url"] is None


async def test_sensitive_scope_goes_to_the_page_whatever_the_bot_says(world: World) -> None:
    world.hydra.scopes = ("openid", "profile", "messages:send")
    flow = await start(world)
    assert world.publisher.sent[0].consent_mode == "page"
    await answer(world, flow, consent="granted", granted_scopes=["messages:send"])
    await signed_in(world, flow)
    assert await world.login.chat_consent("cc", flow.binding_token) is None
    assert granted_scopes(world) == []


async def test_chat_consent_is_limited_to_the_request_and_used_once(world: World) -> None:
    world.hydra.scopes = ("openid", "profile", "email", "phone")
    flow = await start(world)
    await answer(world, flow, consent="granted", granted_scopes=["email", "apps:manage"])
    await signed_in(world, flow)
    assert await world.login.chat_consent("cc", "another-browser") is None
    assert await world.login.chat_consent("cc", flow.binding_token)
    assert granted_scopes(world) == [["openid", "profile", "email"]]
    assert await world.login.chat_consent("cc", flow.binding_token) is None


@pytest.mark.parametrize("change", ["scopes", "client", "expired"])
async def test_chat_consent_is_bound_to_its_attempt(world: World, change: str) -> None:
    world.hydra.scopes = ("openid", "email")
    flow = await start(world)
    await answer(world, flow, consent="granted", granted_scopes=["email"])
    await signed_in(world, flow)
    if change == "scopes":
        world.hydra.scopes = ("openid", "email", "phone")
    elif change == "client":
        world.hydra.client = replace(world.hydra.client, id="app-2")
    elif change == "expired":
        world.clock.advance(901)
    assert await world.login.chat_consent("cc", flow.binding_token) is None
    assert granted_scopes(world) == []


@pytest.mark.parametrize("right_number", [True, False])
async def test_dont_allow_ends_the_login_without_any_browser(
    world: World, *, right_number: bool
) -> None:
    world.hydra.scopes = ("openid", "email")
    flow = await start(world)
    number = flow.attempt.number
    if not right_number:
        number = next(n for n in flow.attempt.numbers if n != number)
    await answer(world, flow, chosen=number, consent="denied")
    # No cookie, page or clock involved: Hydra was already told.
    assert world.hydra.calls == [("reject_login", {"challenge": "lc", "error": "access_denied"})]
    with pytest.raises(AttemptStateError):
        await signed_in(world, flow)
    with pytest.raises(AttemptLockedError):
        await start(world)
    world.clock.advance(3600)
    assert world.attempts.items[flow.attempt.id].status is AttemptStatus.LOCKED
    assert world.limiter.locked == set()
    name, fields = world.audit.events[-1]
    shared = security_event(name, START, fields)
    assert shared
    assert (shared["action"], shared["outcome"]) == ("oauth.consent.deny", "denied")
    assert shared["ip"] == HOME.ip


async def test_denied_attempt_page_returns_to_the_app(client: AsyncClient, world: World) -> None:
    page = await client.get("/auth/login", params={"login_challenge": "lc"})
    token = page.text.split('name="csrf_token" value="')[1].split('"')[0]
    sent = await client.post(
        "/auth/login", data={"login_challenge": "lc", "login": "alice", "csrf_token": token}
    )
    flow = StartedFlow(next(iter(world.attempts.items.values())), "")
    await answer(world, flow, consent="denied")
    response = await client.get(sent.headers["location"])
    assert response.status_code == 303
    assert "access_denied" in response.headers["location"]


async def test_dropping_the_cookie_does_not_undo_dont_allow(
    client: AsyncClient, world: World
) -> None:
    async def submit() -> Response:
        page = await client.get("/auth/login", params={"login_challenge": "lc"})
        token = page.text.split('name="csrf_token" value="')[1].split('"')[0]
        return await client.post(
            "/auth/login", data={"login_challenge": "lc", "login": "alice", "csrf_token": token}
        )

    attempt_url = (await submit()).headers["location"]
    stored = next(iter(world.attempts.items.values()))
    await answer(world, StartedFlow(stored, ""), consent="denied")
    client.cookies.clear()
    assert (await client.get(attempt_url)).status_code == 403
    again = await submit()
    assert again.status_code != 303
    assert "location" not in again.headers
    # A valid CSRF token, so the refusal comes from the lost binding and not the form.
    page = await client.get("/auth/login", params={"login_challenge": "lc"})
    token = page.text.split('name="csrf_token" value="')[1].split('"')[0]
    done = await client.post(
        f"/auth/login/attempt/{stored.id}/complete", data={"csrf_token": token}
    )
    assert done.status_code == 403
    assert "another browser" in done.text
    assert [name for name, _ in world.hydra.calls] == ["reject_login"]
    assert len(world.attempts.items) == 1


async def test_provider_scope_is_never_granted_in_chat(world: World) -> None:
    scope = "app.rooms.book"
    spec = ScopeSpec(scope, (), provider=Provider(app_id="p", name="Rooms"), titles={"en": "Book"})
    actions = AsyncMock()
    actions.actions.return_value = [spec]
    world.consent._actions = actions
    world.hydra.client = replace(world.hydra.client, scopes=frozenset({"openid", scope}))
    world.hydra.scopes = ("openid", scope)
    flow = await start(world)
    assert world.publisher.sent[0].to_payload()["consent_mode"] == "page"
    assert set(world.publisher.sent[0].to_payload()["scopes"][0]) == {"id", "title", "sensitive"}
    await answer(world, flow, consent="granted", granted_scopes=[scope])
    await signed_in(world, flow)
    assert await world.login.chat_consent("cc", flow.binding_token) is None
    with pytest.raises(AttemptStateError):
        await world.consent.accept_from_chat(
            "cc",
            user_id=STUDENT.id,
            client_id=world.hydra.client.id,
            requested=frozenset(world.hydra.scopes),
            granted=[scope],
        )
    assert granted_scopes(world) == []


async def test_rotating_ipv6_addresses_stay_one_source(world: World) -> None:
    flow = await start(world, "a", RequestContext(ip="2001:db8:0:1::1"))
    await answer(world, flow, outcome="not_me", chosen=None)
    with pytest.raises(AttemptLockedError):
        await start(world, "b", RequestContext(ip="2001:db8:0:1:ffff::9"))
    assert (await start(world, "c", RequestContext(ip="2001:db8:0:2::1"))).attempt.is_open


async def test_unfamiliar_sources_share_the_wrong_code_budget(world: World) -> None:
    world.limiter.limits = RateLimits(otp_failure_budget=2)
    world.limiter.known.add((STUDENT.id, HOME.ip))
    for n in range(2):
        await world.limiter.otp_failed(STUDENT.id, f"198.51.100.{n}")
    with pytest.raises(RateLimitedError):
        await start(world, "x", RequestContext(ip="198.51.100.50"))
    assert (await start(world, "home")).attempt.is_open


async def test_decoy_behaves_like_a_student_and_can_never_sign_in(world: World) -> None:
    flow = await world.login.submit_login("lc", "ghost", context=STRANGER, locale="")
    with pytest.raises(RateLimitedError):
        await world.login.submit_login("lc2", "ghost", context=STRANGER, locale="")
    await answer(world, flow)
    assert world.attempts.items[flow.attempt.id].is_open
    world.clock.advance(121)
    view = await world.login.status(flow.attempt.id, flow.binding_token)
    assert view.fallbacks == ("otp_telegram", "otp_email")
    code = await world.login.fallback(
        flow.attempt.id, "otp_email", flow.binding_token, context=STRANGER
    )
    tried = await world.login.submit_code(code.id, flow.binding_token, "000000")
    assert tried.is_open
    assert tried.tries_left == code.tries_left - 1
    assert world.publisher.sent == []
    assert world.audit.events == []


@pytest.mark.parametrize("fields", [{"v": 1}, {"consent": "page"}])
async def test_v1_or_page_answers_leave_consent_to_the_page(
    world: World, fields: dict[str, object]
) -> None:
    world.hydra.scopes = ("openid", "email")
    flow = await start(world)
    await answer(world, flow, **{"consent": "granted", "granted_scopes": ["email"], **fields})
    await signed_in(world, flow)
    assert await world.login.chat_consent("cc", flow.binding_token) is None


async def test_replayed_or_wrong_number_results_grant_nothing(world: World) -> None:
    world.hydra.scopes = ("openid", "email")
    flow = await start(world)
    wrong = next(n for n in flow.attempt.numbers if n != flow.attempt.number)
    await answer(world, flow, chosen=wrong, consent="granted", granted_scopes=["email"])
    await answer(world, flow, consent="granted", granted_scopes=["email"])
    stored = world.attempts.items[flow.attempt.id]
    assert stored.status is AttemptStatus.FAILED
    assert stored.consent is None
    assert stored.user_id == STUDENT.id


async def test_unknown_and_unverified_get_the_same_page(client: AsyncClient, world: World) -> None:
    pages = []
    world.users.users[STUDENT.id] = replace(STUDENT, is_verified=False)
    for name in ("alice2", "alice"):
        page = await client.get("/auth/login", params={"login_challenge": name})
        token = page.text.split('name="csrf_token" value="')[1].split('"')[0]
        sent = await client.post(
            "/auth/login", data={"login_challenge": name, "login": name, "csrf_token": token}
        )
        assert sent.status_code == 303
        attempt_page = await client.get(sent.headers["location"])
        pages.append(
            re.sub(r'class="number">\d+|[0-9a-f]{32}|challenge=\w+', "", attempt_page.text)
        )
    assert pages[0] == pages[1]
    assert world.publisher.sent == []


async def test_parallel_starts_open_one_attempt_per_challenge(world: World) -> None:
    results = await asyncio.gather(
        *(
            world.login.submit_login("lc", name, context=RequestContext(), locale="")
            for name in ("alice", "ghost1", "ghost2")
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(r, StartedFlow) for r in results) == 1
    assert sum(isinstance(r, AttemptStateError) for r in results) == 2
    assert len(world.attempts.items) == 1


async def test_approved_attempt_leaves_no_room_for_a_sibling(world: World) -> None:
    flow = await start(world)
    await answer(world, flow)
    with pytest.raises(AttemptStateError):
        await world.login.submit_login("lc", "ghost", context=STRANGER, locale="")
    await signed_in(world, flow)


async def test_denial_locks_the_challenge_before_anything_else_can_complete(
    world: World,
) -> None:
    world.hydra.skip = True
    flow = await start(world)
    stored = world.attempts.transition

    async def completion_while_denial_is_in_flight(attempt: Attempt) -> bool:
        with pytest.raises(AttemptLockedError):
            await world.login.continue_remembered("lc")
        return await stored(attempt)

    world.attempts.transition = completion_while_denial_is_in_flight
    await answer(world, flow, consent="denied")
    with pytest.raises(AttemptLockedError):
        await world.login.begin("lc")
    assert [name for name, _ in world.hydra.calls] == ["reject_login"]


async def test_a_challenge_is_accepted_once(world: World) -> None:
    world.hydra.skip = True
    await world.login.continue_remembered("lc")
    with pytest.raises(AttemptStateError):
        await world.login.continue_remembered("lc")
    assert [name for name, _ in world.hydra.calls] == ["accept_login"]


@pytest.mark.parametrize("failure", ["no_telegram", "queue", "bot"])
async def test_undeliverable_account_looks_like_an_unknown_one(
    client: AsyncClient, world: World, failure: str
) -> None:
    if failure == "no_telegram":
        world.users.users[STUDENT.id] = replace(STUDENT, telegram_id=None)
    world.publisher.fail = failure == "queue"

    async def submit(name: str) -> str:
        page = await client.get("/auth/login", params={"login_challenge": name})
        token = page.text.split('name="csrf_token" value="')[1].split('"')[0]
        sent = await client.post(
            "/auth/login", data={"login_challenge": name, "login": name, "csrf_token": token}
        )
        assert sent.status_code == 303
        return sent.headers["location"]

    async def seen(url: str) -> str:
        page = await client.get(url)
        assert page.status_code == 200
        return re.sub(r'class="number">\d+|[0-9a-f]{32,}|challenge=\w+', "", page.text)

    pages = []
    for name in ("ghost", "alice"):
        url = await submit(name)
        if failure == "bot" and name == "alice":
            flow = StartedFlow(list(world.attempts.items.values())[-1], "")
            await answer(world, flow, outcome="delivery_failed", chosen=None)
        waiting = await seen(url)
        world.clock.advance(121)
        pages.append((waiting, await seen(url)))
    assert pages[0] == pages[1]


def test_every_language_has_every_text() -> None:
    assert set(CATALOGS) == {"en", "ru", "uz", "uz_new", "tg"}
    for lang, catalog in CATALOGS.items():
        assert set(catalog) | {"brand"} == set(CATALOGS["en"]), lang
