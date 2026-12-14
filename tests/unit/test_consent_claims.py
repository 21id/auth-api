from typing import TYPE_CHECKING

from app.application.claims import ClaimsService
from app.application.consent import ConsentPrompt
from tests.fakes import STUDENT

if TYPE_CHECKING:
    from tests.conftest import World

claims = ClaimsService()


def test_openid_has_no_claims_profile_has_names() -> None:
    assert claims.claims_for(STUDENT, ["openid"]) == {}
    assert claims.claims_for(STUDENT, ["openid", "profile"]) == {
        "login": "alice",
        "name": "Алиса",
        "surname": "Тестова",
    }


def test_each_scope_exposes_only_its_claims() -> None:
    assert claims.claims_for(STUDENT, ["s21:campus"]) == {
        "campus": "Kazan",
        "wave": "2026_03",
        "parallel": "Core",
    }
    assert claims.claims_for(STUDENT, ["email"]) == {"personal_email": "alice@example.org"}
    assert claims.claims_for(STUDENT, ["phone"]) == {"phone": "+70000000000"}
    assert claims.claims_for(STUDENT, ["telegram"]) == {"telegram_id": 42}
    assert claims.claims_for(STUDENT, ["offline", "app:write"]) == {}


def test_grantable_locks_required_and_drops_unknown() -> None:
    requested = ["openid", "profile", "email", "phone", "app:write"]
    assert claims.grantable(requested, []) == ["openid", "profile"]
    assert claims.grantable(requested, ["phone", "app:write"]) == ["openid", "profile", "phone"]


async def test_consent_accept_grants_selected_claims(world: World) -> None:
    world.hydra.scopes = ("openid", "profile", "email", "phone")
    prompt = await world.consent.begin("cc")
    assert isinstance(prompt, ConsentPrompt)
    assert prompt.locked == ("openid", "profile")
    url = await world.consent.accept("cc", ["email"])
    assert url.endswith("after-consent")
    name, call = world.hydra.calls[-1]
    assert name == "accept_consent"
    assert call["grant_scope"] == ["openid", "profile", "email"]
    assert call["claims"]["personal_email"] == "alice@example.org"
    assert "phone" not in call["claims"]
    assert call["remember"] is False


async def test_consent_cancel_rejects_with_access_denied(world: World) -> None:
    url = await world.consent.reject("cc")
    name, call = world.hydra.calls[-1]
    assert name == "reject_consent"
    assert call["error"] == "access_denied"
    assert "access_denied" in url


async def test_consent_skip_redirects_without_prompt(world: World) -> None:
    world.hydra.skip = True
    world.hydra.scopes = ("openid", "offline_access")
    result = await world.consent.begin("cc")
    assert hasattr(result, "url")
    assert world.hydra.calls[-1][0] == "accept_consent"
