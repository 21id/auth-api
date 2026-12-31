"""Staff accounts have a 21ID handle but no School 21 login or mailbox."""

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from bson import ObjectId

from app.application.claims import ClaimsService
from app.domain.attempt import RequestContext
from app.domain.methods import EmailOtpMethod, TelegramOtpMethod
from app.infrastructure.mongo import user_from_document
from tests.conftest import KEY
from tests.fakes import STUDENT

if TYPE_CHECKING:
    from tests.conftest import World

STAFF = replace(
    STUDENT, login="adm_anna", account_type="adm", campus=None, wave=None, parallel=None
)
claims = ClaimsService()


@pytest.mark.parametrize("account_type", ["adm", "sup"])
def test_profile_scope_tells_staff_apart(account_type: str) -> None:
    user = replace(STAFF, account_type=account_type)
    assert claims.claims_for(user, ["openid", "profile"])["account_type"] == account_type
    assert "account_type" not in claims.claims_for(user, ["openid", "email"])
    assert claims.claims_for(user, ["s21:campus"]) == {}


def test_students_and_sandbox_have_no_account_type() -> None:
    assert "account_type" not in claims.claims_for(STUDENT, ["profile"])
    assert "account_type" not in claims.claims_for(STAFF, ["profile"], sandbox=True)


def test_account_type_is_read_from_the_document() -> None:
    staff = {"_id": ObjectId(), "nickname": "sup_help", "account_type": "sup", "campus": None}
    found = user_from_document(staff)
    assert (found.login, found.account_type, found.campus) == ("sup_help", "sup", None)
    assert user_from_document({"_id": ObjectId(), "nickname": "jdoe"}).account_type is None


def test_email_code_is_for_students_only(world: World) -> None:
    policy = world.settings.flow_policy
    assert EmailOtpMethod(policy, KEY).available(STUDENT)
    assert not EmailOtpMethod(policy, KEY).available(STAFF)
    assert TelegramOtpMethod(policy, KEY).available(STAFF)


async def test_staff_asking_for_an_email_code_sends_nothing(world: World) -> None:
    world.users.users[STAFF.id] = STAFF
    flow = await world.login.submit_login("lc-1", "adm_anna", context=RequestContext(), locale="")
    assert [request.type for request in world.publisher.sent] == ["push_approve"]
    world.clock.advance(121)
    await world.login.status(flow.attempt.id, flow.binding_token)
    attempt = await world.login.fallback(
        flow.attempt.id, "otp_email", flow.binding_token, context=RequestContext()
    )
    # It waits like any undeliverable request, so the page does not reveal who is staff.
    assert attempt.is_open
    assert len(world.publisher.sent) == 1
