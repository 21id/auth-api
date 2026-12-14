import re
from typing import TYPE_CHECKING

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
