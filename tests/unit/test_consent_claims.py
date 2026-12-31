from dataclasses import replace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest

from app.application.claims import ClaimsService
from app.application.consent import ConsentPrompt
from app.domain.errors import SandboxDeniedError
from tests.fakes import STUDENT

if TYPE_CHECKING:
    from tests.conftest import World

claims = ClaimsService()


def test_openid_has_no_claims_profile_keeps_old_names_next_to_standard_ones() -> None:
    assert claims.claims_for(STUDENT, ["openid"]) == {}
    assert claims.claims_for(STUDENT, ["openid", "profile"]) == {
        "login": "alice",
        "name": "Алиса",
        "surname": "Тестова",
        "preferred_username": "alice",
        "given_name": "Алиса",
        "family_name": "Тестова",
    }


def test_each_scope_exposes_only_its_claims() -> None:
    assert claims.claims_for(STUDENT, ["s21:campus"]) == {
        "campus": "Kazan",
        "wave": "2026_03",
        "parallel": "Core",
    }
    # Nothing proves either contact, so there is no *_verified claim.
    assert claims.claims_for(STUDENT, ["email"]) == {
        "personal_email": "alice@example.org",
        "email": "alice@example.org",
    }
    assert claims.claims_for(STUDENT, ["phone"]) == {
        "phone": "+70000000000",
        "phone_number": "+70000000000",
    }
    assert claims.claims_for(STUDENT, ["telegram"]) == {"telegram_id": 42}
    assert claims.claims_for(STUDENT, ["offline", "app:write"]) == {}


async def test_consent_accept_grants_selected_claims(world: World) -> None:
    world.hydra.scopes = ("openid", "profile", "email", "phone")
    prompt = await world.consent.begin("cc")
    assert isinstance(prompt, ConsentPrompt)
    assert [scope.name for scope in prompt.locked] == ["openid", "profile"]
    url = await world.consent.accept("cc", ["email"])
    assert url.endswith("after-consent")
    name, call = world.hydra.calls[-1]
    assert name == "accept_consent"
    assert call["grant_scope"] == ["openid", "profile", "email"]
    assert call["claims"]["personal_email"] == "alice@example.org"
    assert "phone" not in call["claims"]


async def test_consent_cancel_rejects_with_access_denied(world: World) -> None:
    url = await world.consent.reject("cc")
    name, call = world.hydra.calls[-1]
    assert name == "reject_consent"
    assert call["error"] == "access_denied"
    assert "access_denied" in url


async def test_ongoing_access_requires_requested_scope_and_student_opt_in(world: World) -> None:
    world.hydra.scopes = ("openid", "profile")
    await world.consent.accept("cc", ["offline_access"])
    assert world.hydra.calls[-1][1]["grant_scope"] == ["openid", "profile"]

    world.hydra.scopes = ("openid", "profile", "offline_access")
    await world.consent.accept("cc", [])
    one_time = world.hydra.calls[-1][1]
    assert one_time["grant_scope"] == ["openid", "profile"]

    await world.consent.accept("cc", ["offline_access"])
    ongoing = world.hydra.calls[-1][1]
    assert ongoing["grant_scope"] == ["openid", "profile", "offline_access"]


async def test_sandbox_checks_access_and_returns_only_synthetic_claims(world: World) -> None:
    world.hydra.client = replace(
        world.hydra.client,
        metadata={"test_app_id": "application"},
        subject_type="pairwise",
    )
    world.hydra.scopes = ("openid", "profile", "email", "phone", "offline_access")
    world.hydra.skip = True
    sandbox = AsyncMock()
    sandbox.permits.return_value = False
    world.consent._sandbox_access = sandbox

    with pytest.raises(SandboxDeniedError):
        await world.consent.begin("cc")
    assert world.hydra.calls == []

    sandbox.permits.return_value = True
    await world.consent.accept("cc", ["email"])
    sandbox.permits.assert_awaited_with("application", world.hydra.client.id, STUDENT.id)
    assert world.hydra.calls[-1][1]["claims"] == {
        "login": "teststudent",
        "name": "Test",
        "surname": "Student",
        "preferred_username": "teststudent",
        "given_name": "Test",
        "family_name": "Student",
        "personal_email": "student@example.invalid",
        "email": "student@example.invalid",
    }
    assert world.audit.events[-1][1]["user_id"] == STUDENT.id

    sandbox.permits.return_value = False
    with pytest.raises(SandboxDeniedError):
        await world.consent.accept("cc", [])
    assert len(world.hydra.calls) == 1


async def test_sandbox_rejects_public_subject_clients(world: World) -> None:
    world.hydra.client = replace(world.hydra.client, metadata={"test_app_id": "application"})
    sandbox = AsyncMock()
    sandbox.permits.return_value = True
    world.consent._sandbox_access = sandbox

    with pytest.raises(SandboxDeniedError):
        await world.consent.begin("cc")
    sandbox.permits.assert_not_awaited()
