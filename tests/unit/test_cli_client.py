import re
from dataclasses import replace
from typing import TYPE_CHECKING

import httpx
from fastapi import status

from app.application.consent import ConsentPrompt
from app.application.device import DeviceService
from app.application.ports import ClientInfo, DeviceRequest
from app.main import create_app
from app.register_cli import client_definition, register

if TYPE_CHECKING:
    from httpx import AsyncClient

    from tests.conftest import World

CLI = "21id-cli"
ALLOWED = ["openid", "profile", "offline_access", "apps:manage"]


def as_client(world: World, client_id: str, *scopes: str) -> None:
    world.hydra.client = ClientInfo(id=client_id, name="21ID CLI", scopes=frozenset(scopes))
    world.hydra.scopes = scopes


async def test_cli_gets_only_its_own_scopes_even_if_registered_for_more(world: World) -> None:
    extra = ["phone", "school:read", "messages:send", "school:students:read"]
    as_client(world, CLI, *ALLOWED, *extra)
    prompt = await world.consent.begin("cc")
    assert isinstance(prompt, ConsentPrompt)
    assert [s.name for s in prompt.locked] == ["openid", "profile", "apps:manage"]
    assert [s.name for s in prompt.optional] == ["offline_access"]
    await world.consent.accept("cc", [*ALLOWED, *extra])
    call = world.hydra.calls[-1][1]
    assert call["grant_scope"] == ALLOWED
    # A code someone else sent can never be approved through a remembered consent.
    assert call["remember"] is False


async def test_cli_needs_apps_manage_but_not_ongoing_access(world: World) -> None:
    as_client(world, CLI, *ALLOWED)
    await world.consent.accept("cc", [])
    assert world.hydra.calls[-1][1]["grant_scope"] == ["openid", "profile", "apps:manage"]


async def test_cli_consent_page_lists_apps_manage_without_a_checkbox(
    client: AsyncClient, world: World
) -> None:
    as_client(world, CLI, *ALLOWED)
    page = await client.get("/auth/consent", params={"consent_challenge": "cc", "lang": "en"})
    assert "Manage your apps" in page.text
    assert "The app needs all of these. To refuse, press Cancel." in page.text
    assert 'value="apps:manage"' not in page.text
    assert 'value="offline_access"' in page.text
    assert "checked" not in page.text


# `as_client` names every client "21ID CLI": copying the name must buy nothing.
async def test_an_app_that_copies_the_cli_name_cannot_get_apps_manage(
    client: AsyncClient, world: World
) -> None:
    as_client(world, "someone-else", *ALLOWED)
    page = await client.get("/auth/consent", params={"consent_challenge": "cc", "lang": "en"})
    assert "Manage your apps" not in page.text
    await world.consent.accept("cc", ALLOWED)
    assert world.hydra.calls[-1][1]["grant_scope"] == ["openid", "profile", "offline_access"]


async def test_admin_granted_scope_is_marked_on_consent(world: World) -> None:
    as_client(world, "stats", "openid", "school:students:read")
    prompt = await world.consent.begin("cc")
    assert isinstance(prompt, ConsentPrompt)
    assert [s.name for s in prompt.optional if s.admin_granted] == ["school:students:read"]


def test_registration_updates_an_existing_client() -> None:
    seen: list[tuple[str, str]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        return httpx.Response(409 if request.method == "POST" else 200)

    with httpx.Client(base_url="http://hydra", transport=httpx.MockTransport(handle)) as hydra:
        register(hydra, client_definition(CLI))
    assert seen == [("POST", "/admin/clients"), ("PUT", "/admin/clients/21id-cli")]


class Requests:
    def __init__(self) -> None:
        self.rows: dict[str, DeviceRequest] = {}

    async def put(self, user_code: str, request: DeviceRequest, ttl: int) -> None:
        assert ttl == 120
        self.rows[user_code] = request

    async def get(self, user_code: str) -> DeviceRequest | None:
        return self.rows.get(user_code)


async def test_device_page_shows_who_asked_for_the_code(world: World) -> None:
    app = create_app(world.settings)
    app.state.services = replace(
        world.services,
        device=DeviceService(hydra=world.hydra, audit=world.audit, requests=Requests()),
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as client:
        assert (await client.post("/oauth2/device/auth")).status_code == status.HTTP_404_NOT_FOUND
        app.state.hydra_public = httpx.AsyncClient(
            base_url="http://hydra",
            transport=httpx.MockTransport(
                lambda _: httpx.Response(200, json={"user_code": "ABCDEFGH", "expires_in": 120})
            ),
        )
        response = await client.post("/oauth2/device/auth", data={"client_id": CLI})
        assert response.json()["user_code"] == "ABCDEFGH"

        page = await client.get("/auth/device?device_challenge=d&user_code=ABCDEFGH&lang=en")
        assert "Connect 21ID CLI" in page.text
        assert "127.0.0.1" in page.text
        assert "someone else sent you" in page.text
        unknown = await client.get("/auth/device?device_challenge=d&user_code=ZZZZZZZZ&lang=en")
        assert "Connect 21ID CLI" not in unknown.text
        assert "someone else sent you" in unknown.text


def relay(world: World, requests: Requests) -> tuple[httpx.AsyncClient, list[bytes]]:
    app = create_app(world.settings)
    app.state.services = replace(
        world.services,
        device=DeviceService(
            hydra=world.hydra, audit=world.audit, requests=requests, limiter=world.limiter
        ),
    )
    forwarded: list[bytes] = []

    def hydra(request: httpx.Request) -> httpx.Response:
        forwarded.append(request.content)
        return httpx.Response(200, json={"user_code": "ABCDEFGH", "expires_in": 120})

    app.state.hydra_public = httpx.AsyncClient(
        base_url="http://hydra", transport=httpx.MockTransport(hydra)
    )
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="https://testserver"), forwarded


async def test_typed_code_needs_a_second_confirmation_showing_the_origin(world: World) -> None:
    client, _ = relay(world, Requests())
    async with client:
        await client.post("/oauth2/device/auth", data={"client_id": CLI})
        page = await client.get("/auth/device?device_challenge=d&lang=en")
        token = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
        assert token
        form = {"csrf_token": token[1], "device_challenge": "d", "user_code": "ABCDEFGH"}
        first = await client.post("/auth/device", data=form)
        assert first.status_code == status.HTTP_200_OK
        assert "Connect 21ID CLI" in first.text
        assert "127.0.0.1" in first.text
        assert world.hydra.calls == []
        second = await client.post("/auth/device", data={**form, "shown_code": "ABCDEFGH"})
        assert second.status_code == status.HTTP_303_SEE_OTHER
        assert world.hydra.calls == [("accept_device", {"user_code": "ABCDEFGH"})]


async def test_relay_refuses_large_bodies_two_clients_and_floods(world: World) -> None:
    client, forwarded = relay(world, Requests())
    async with client:
        url = "/oauth2/device/auth"
        large = await client.post(url, content=b"a" * 8193)
        assert large.status_code == status.HTTP_413_CONTENT_TOO_LARGE
        two = await client.post(url, data={"client_id": CLI}, auth=("other", "secret"))
        assert two.status_code == status.HTTP_400_BAD_REQUEST
        repeated = await client.post(url, data={"client_id": [CLI, "other"]})
        assert repeated.status_code == status.HTTP_400_BAD_REQUEST
        assert forwarded == []
        world.limiter.counts.clear()
        for _ in range(world.limiter.limits.ip_starts):
            assert (await client.post(url, data={"client_id": CLI})).status_code == 200
        flood = await client.post(url, data={"client_id": CLI})
        assert flood.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert len(forwarded) == world.limiter.limits.ip_starts
