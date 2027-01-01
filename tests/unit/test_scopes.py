from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from app.application.claims import AppProfile, ScopeSpec
from app.application.consent import ConsentPrompt
from app.application.portal import PortalHandoff, PortalLogin
from app.domain.errors import AttemptStateError, MethodUnavailableError
from app.infrastructure.mongo_scopes import MongoAppActions
from app.infrastructure.security_events import security_event
from tests.fakes import START, STUDENT

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Collection

    from httpx import AsyncClient

    from tests.conftest import World

BOOK = "app.rooms.book"
DRAFT = "app.rooms.cancel"


class Actions:
    async def actions(self, ids: Collection[str] | None, *, sandbox: bool) -> list[ScopeSpec]:
        known = [ScopeSpec(BOOK, titles={"en": "Book rooms"})]
        if sandbox:
            known.append(ScopeSpec(DRAFT, titles={"en": "Cancel rooms"}))
        return [spec for spec in known if ids is None or spec.name in ids]

    async def profile(self, client_id: str) -> AppProfile:
        return AppProfile()


def register(world: World, *scopes: str) -> None:
    world.hydra.client = replace(world.hydra.client, scopes=frozenset(scopes))
    world.hydra.scopes = scopes


def granted(world: World) -> list[str]:
    return world.hydra.calls[-1][1]["grant_scope"]


async def test_scope_not_registered_for_the_client_is_never_granted(world: World) -> None:
    register(world, "openid", "profile")
    world.hydra.scopes = ("openid", "profile", "phone")
    prompt = await world.consent.begin("cc")
    assert isinstance(prompt, ConsentPrompt)
    assert prompt.optional == ()
    await world.consent.accept("cc", ["phone"])
    assert granted(world) == ["openid", "profile"]
    assert "phone" not in world.hydra.calls[-1][1]["claims"]


async def test_cross_app_action_is_optional_and_drafts_stay_in_the_sandbox(world: World) -> None:
    world.consent._actions = Actions()
    register(world, "openid", BOOK, DRAFT)
    await world.consent.accept("cc", [])
    assert granted(world) == ["openid"]
    await world.consent.accept("cc", [BOOK, DRAFT])
    assert granted(world) == ["openid", BOOK]

    world.hydra.client = replace(
        world.hydra.client, metadata={"test_app_id": "a"}, subject_type="pairwise"
    )
    sandbox = AsyncMock()
    sandbox.permits.return_value = True
    world.consent._sandbox_access = sandbox
    await world.consent.accept("cc", [BOOK, DRAFT])
    assert granted(world) == ["openid", BOOK, DRAFT]


@pytest.mark.parametrize("scope", ["messages:send", "apps:manage"])
async def test_chat_never_grants_a_sensitive_scope(world: World, scope: str) -> None:
    world.consent._docs_client_id = world.hydra.client.id
    register(world, "openid", scope)
    with pytest.raises(AttemptStateError):
        await world.consent.accept_from_chat(
            "cc",
            user_id=STUDENT.id,
            client_id=world.hydra.client.id,
            requested=frozenset({"openid", scope}),
            granted=[scope],
        )
    assert world.hydra.calls == []


async def test_chat_answer_is_limited_to_the_same_request(world: World) -> None:
    register(world, "openid", "email", "phone")
    answer = partial(
        world.consent.accept_from_chat,
        "cc",
        user_id=STUDENT.id,
        client_id=world.hydra.client.id,
        requested=frozenset({"openid", "email", "phone"}),
        granted=["email", "messages:send"],
    )
    for changed in (
        partial(answer, user_id="other"),
        partial(answer, client_id="other"),
        partial(answer, requested=frozenset()),
    ):
        with pytest.raises(AttemptStateError):
            await changed()
    await answer()
    assert granted(world) == ["openid", "email"]


async def test_apps_manage_is_only_for_the_docs_client(world: World) -> None:
    register(world, "openid", "apps:manage")
    await world.consent.accept("cc", ["apps:manage"])
    assert granted(world) == ["openid"]


async def test_denial_is_audited_with_the_app(world: World) -> None:
    await world.consent.reject("cc")
    assert world.hydra.calls[-1][1]["error"] == "access_denied"
    event, fields = world.audit.events[-1]
    shared = security_event(event, START, fields)
    assert shared
    assert (shared["action"], shared["outcome"]) == ("oauth.consent.deny", "denied")
    assert shared["meta"]["client_id"] == world.hydra.client.id


def test_security_event_meta_drops_unlisted_fields() -> None:
    shared = security_event("consent.granted", START, {"user_id": STUDENT.id, "code": "123456"})
    assert shared
    assert shared["meta"] == {}
    assert str(shared["subject_id"]) == STUDENT.id
    assert security_event("attempt.started", START, {}) is None


async def test_disabled_face_sign_in_is_refused_before_the_handoff_is_used(world: World) -> None:
    records = AsyncMock()
    records.handoff.return_value = PortalHandoff("lc", STUDENT.id, "face", credential_id="2")
    records.bound.return_value = True
    service = PortalLogin(records, world.hydra, world.users, world.audit)
    with pytest.raises(MethodUnavailableError):
        await service.complete("token", "browser")
    records.consume.assert_not_awaited()
    assert world.hydra.calls == []
    assert world.audit.events[-1][0] == "login.denied"


async def test_catalog_has_five_languages_and_is_readable_cross_origin(
    client: AsyncClient,
) -> None:
    response = await client.get("/auth/scopes")
    assert response.headers["access-control-allow-origin"] == "*"
    scopes = {scope["id"]: scope for scope in response.json()}
    assert set(scopes["openid"]["titles"]) == {"en", "ru", "uz", "uz_new", "tg"}
    assert scopes["openid"]["locked"]
    assert not scopes["email"]["locked"]
    assert scopes["messages:send"]["sensitive"]
    assert scopes["email"]["provider"] is None


class Rows:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.queries: list[dict[str, Any]] = []

    def find(self, query: dict[str, Any], *_: object) -> Rows:
        self.queries.append(query)
        return self

    def sort(self, *_: object) -> Rows:
        return self

    async def __aiter__(self) -> AsyncIterator[dict[str, Any]]:
        for row in self.rows:
            yield row


@pytest.mark.parametrize("sandbox", [False, True])
async def test_only_approved_actions_reach_production(*, sandbox: bool) -> None:
    actions = Rows([{"_id": "email", "app_id": "p"}, {"_id": BOOK, "app_id": "p"}])
    apps = Rows([{"_id": "p", "name": "Rooms"}])
    found = await MongoAppActions({"app_actions": actions, "web_apps": apps}).actions(  # ty: ignore[invalid-argument-type]
        None, sandbox=sandbox
    )
    # A document can never redefine a built-in scope.
    assert [spec.name for spec in found] == [BOOK]
    expected = {"$in": ["draft", "pending", "approved"]} if sandbox else "approved"
    assert actions.queries[0]["status"] == expected
    assert ("status" in apps.queries[0]) is not sandbox


async def test_only_the_docs_client_token_carries_the_sign_in_time(world: World) -> None:
    register(world, "openid")
    world.hydra.auth_time = 1_700_000_000
    await world.consent.accept("cc", [])
    assert world.hydra.calls[-1][1]["access_token"] is None
    world.consent._docs_client_id = world.hydra.client.id
    await world.consent.accept("cc", [])
    token = world.hydra.calls[-1][1]["access_token"]
    assert token["auth_time"] == 1_700_000_000
    assert len(token["grant"]) == 32
    world.hydra.auth_time = None
    await world.consent.accept("cc", [])
    assert world.hydra.calls[-1][1]["access_token"] is None


@pytest.mark.parametrize(
    "path", ["/auth/consent?consent_challenge=cc", "/auth/login?login_challenge=c"]
)
@pytest.mark.parametrize("icon", [False, True])
async def test_icon_is_requested_only_for_an_app_that_has_one(
    client: AsyncClient, world: World, path: str, *, icon: bool
) -> None:
    app_id = "0f8fad5b-d9cb-469f-a165-70867728950e"
    world.hydra.client = replace(world.hydra.client, id=app_id)
    actions = Actions()
    actions.profile = AsyncMock(return_value=AppProfile(icon=icon))
    world.consent._actions = actions
    page = await client.get(path)
    assert page.status_code == 200
    assert (f"/api/icons/{app_id}" in page.text) is icon
