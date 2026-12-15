import re
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from app.main import CSP

if TYPE_CHECKING:
    from httpx import AsyncClient

    from tests.conftest import World


def csrf_of(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([0-9a-f]+)"', html)
    assert match
    return match.group(1)


async def test_health_and_security_headers(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.headers["content-security-policy"] == CSP
    assert "frame-ancestors 'none'" in CSP
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["cache-control"] == "no-store"


async def test_login_page_renders_form_with_csrf(client: AsyncClient) -> None:
    response = await client.get("/auth/login", params={"login_challenge": "lc"})
    assert response.status_code == 200
    assert "Demo app" in response.text
    assert csrf_of(response.text)
    assert "csrf" in response.cookies
    assert 'data-qr-login data-challenge="lc"' in response.text
    assert f'data-csrf="{csrf_of(response.text)}"' in response.text


async def test_login_hides_qr_without_a_client_id(client: AsyncClient, world: World) -> None:
    world.hydra.client = replace(world.hydra.client, id="")
    response = await client.get("/auth/login", params={"login_challenge": "lc"})
    assert response.status_code == 200
    assert "data-qr-login" not in response.text


async def test_login_post_without_csrf_is_forbidden(client: AsyncClient) -> None:
    response = await client.post("/auth/login", data={"login_challenge": "lc", "login": "alice"})
    assert response.status_code in {403, 422}


async def test_full_push_login_via_http(client: AsyncClient, world: World) -> None:
    page = await client.get("/auth/login", params={"login_challenge": "lc"})
    response = await client.post(
        "/auth/login",
        data={"login_challenge": "lc", "login": "alice", "csrf_token": csrf_of(page.text)},
    )
    assert response.status_code == 303
    attempt_url = response.headers["location"]
    attempt = await client.get(attempt_url)
    assert attempt.status_code == 200
    sent = world.publisher.sent[0]
    stored = next(iter(world.attempts.items.values()))
    assert f">{stored.number}<" in attempt.text
    assert stored.number in sent.numbers

    state = await client.get(f"/auth/v1/attempts/{stored.id}")
    assert state.status_code == 200
    assert state.json()["status"] == "pending"
    assert "number" not in state.json()


async def test_attempt_api_requires_binding_cookie(client: AsyncClient, world: World) -> None:
    flow = await world.login.submit_login("lc", "alice", device_hint="", locale="")
    assert (await client.get(f"/auth/v1/attempts/{flow.attempt.id}")).status_code == 403
    missing = await client.get("/auth/v1/attempts/unknown")
    assert missing.status_code in {403, 404}


async def test_unknown_user_shows_error_page(client: AsyncClient) -> None:
    page = await client.get("/auth/login", params={"login_challenge": "lc"})
    response = await client.post(
        "/auth/login",
        data={"login_challenge": "lc", "login": "ghost", "csrf_token": csrf_of(page.text)},
    )
    assert response.status_code == 200
    assert "21ID bot" in response.text


async def test_consent_cancel_redirects_with_access_denied(
    client: AsyncClient, world: World
) -> None:
    page = await client.get("/auth/consent", params={"consent_challenge": "cc"})
    assert page.status_code == 200
    response = await client.post(
        "/auth/consent",
        data={
            "consent_challenge": "cc",
            "action": "cancel",
            "csrf_token": csrf_of(page.text),
        },
    )
    assert response.status_code == 303
    assert "access_denied" in response.headers["location"]


async def test_embed_assets_are_served_at_public_auth_path(client: AsyncClient) -> None:
    script = await client.get("/auth/static/button.js")
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
    issuer = re.search(r'const issuer = local [^;]+ : "([^"]+)";', script.text)
    assert issuer
    assert issuer.group(1) == "https://auth.21id.uz"
    stylesheet = await client.get("/auth/static/button.css")
    assert stylesheet.status_code == 200
    assert stylesheet.headers["content-type"].startswith("text/css")


async def test_consent_explains_grant_duration(client: AsyncClient, world: World) -> None:
    world.hydra.scopes = ("openid", "profile")
    once = await client.get("/auth/consent", params={"consent_challenge": "cc"})
    assert "Access is limited to this sign-in." in once.text
    assert 'value="offline_access"' not in once.text

    world.hydra.scopes = ("openid", "profile", "offline_access")
    ongoing = await client.get("/auth/consent", params={"consent_challenge": "cc"})
    assert 'name="scope" value="offline_access">' in ongoing.text
    assert "Allow ongoing access" in ongoing.text


@pytest.mark.parametrize(
    ("metadata", "secure"),
    [
        ({}, False),
        ({"tier": "trusted"}, False),
        ({"tier": "first-party", "security_reviewed": False}, False),
        ({"security_reviewed": "true"}, False),
        ({"security_reviewed": 1}, False),
        ({"security_reviewed": True}, True),
    ],
)
async def test_consent_badge_requires_explicit_security_review(
    client: AsyncClient, world: World, metadata: dict[str, object], *, secure: bool
) -> None:
    world.hydra.client = replace(world.hydra.client, metadata=metadata)
    response = await client.get("/auth/consent", params={"consent_challenge": "cc"})
    assert response.status_code == 200
    assert ("Secure application" in response.text) is secure
    assert ("Unverified application" in response.text) is not secure


async def test_auth_home_guides_visitors_without_challenge(client: AsyncClient) -> None:
    home = await client.get("/auth")
    assert home.status_code == 200
    assert "https://21id.github.io/auth-api/" in home.text


async def test_consent_audits_coarse_device(client: AsyncClient, world: World) -> None:
    page = await client.get("/auth/consent", params={"consent_challenge": "cc"})
    result = await client.post(
        "/auth/consent",
        data={
            "consent_challenge": "cc",
            "action": "accept",
            "csrf_token": csrf_of(page.text),
        },
        headers={"User-Agent": "Mozilla/5.0 (Linux; Android 15) Chrome/131.0"},
    )
    assert result.status_code == 303
    event, fields = world.audit.events[-1]
    assert event == "consent.granted"
    assert fields["device_hint"] == "Chrome on Android"
    assert fields["client_id"] == world.hydra.client.id


async def test_catalog_returns_localized_required_and_optional_scopes(client: AsyncClient) -> None:
    response = await client.get("/auth/scopes", params={"lang": "ru"})
    assert response.status_code == 200
    scopes = {scope["id"]: scope for scope in response.json()}
    assert scopes["openid"] == {"id": "openid", "label": "Вход через 21ID", "required": True}
    assert not scopes["email"]["required"]


async def test_change_account_restarts_the_hydra_request(client: AsyncClient, world: World) -> None:
    world.settings.hydra_public_url = "https://hydra.example.org"
    world.hydra.skip = True
    start = await client.get("/auth/login?login_challenge=lc")
    assert "Change account" in start.text
    assert "alice" in start.text
    assert "Алиса Тестова" in start.text
    assert world.hydra.calls == []
    result = await client.post(
        "/auth/login/switch", data={"login_challenge": "lc", "csrf_token": csrf_of(start.text)}
    )
    assert result.status_code == 303
    location = result.headers["location"]
    assert location.startswith("https://hydra.example.org/oauth2/auth?")
    assert location.endswith("&prompt=login")
    world.settings.hydra_public_url = "https://other.test"
    rejected = await client.post(
        "/auth/login/switch", data={"login_challenge": "lc", "csrf_token": csrf_of(start.text)}
    )
    assert rejected.status_code == 502
