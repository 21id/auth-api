"""Approving one action in Telegram, for a student who is already signed in."""

from typing import TYPE_CHECKING

import pytest

from app.application.login import BotResult
from app.domain.attempt import AttemptStatus, RequestContext
from app.domain.errors import AttemptStateError, NotFoundError
from tests.fakes import STUDENT

if TYPE_CHECKING:
    from app.domain.attempt import Attempt
    from tests.conftest import World

HOME = RequestContext(ip="203.0.113.7", device="Chrome on macOS", city="Tashkent")


async def ask(world: World, action: str = "data_export") -> Attempt:
    return await world.login.start_confirmation(
        STUDENT.id, action=action, method_id="tg_push", context=HOME, locale="en"
    )


async def tap(world: World, attempt: Attempt, number: int | None = None) -> None:
    await world.login.apply_bot_result(
        BotResult(attempt.id, "chosen", chosen=attempt.number if number is None else number)
    )


async def test_the_message_names_the_action_and_is_used_once(world: World) -> None:
    attempt = await ask(world)
    sent = world.publisher.sent[-1]
    assert sent.to_payload()["action"] == "data_export"
    assert (sent.context.city, sent.context.device) == ("Tashkent", "Chrome on macOS")
    await tap(world, attempt)
    await world.login.consume_confirmation(attempt.id, STUDENT.id, "data_export")
    with pytest.raises(AttemptStateError):
        await world.login.consume_confirmation(attempt.id, STUDENT.id, "data_export")


async def test_a_wrong_number_confirms_nothing(world: World) -> None:
    attempt = await ask(world)
    await tap(world, attempt, next(n for n in attempt.numbers if n != attempt.number))
    found = await world.login.confirmation(attempt.id, STUDENT.id, "data_export")
    assert found.status is AttemptStatus.FAILED
    with pytest.raises(AttemptStateError):
        await world.login.consume_confirmation(attempt.id, STUDENT.id, "data_export")


async def test_a_withdrawn_request_frees_the_next_one_and_confirms_nothing(world: World) -> None:
    first = await ask(world)
    await world.login.cancel_confirmation(first.id, STUDENT.id, "data_export")
    second = await ask(world, "keys")
    assert second.is_open
    await tap(world, first)
    with pytest.raises(AttemptStateError):
        await world.login.consume_confirmation(first.id, STUDENT.id, "data_export")


@pytest.mark.parametrize("approved_first", [False, True])
async def test_an_expired_approval_is_refused(world: World, *, approved_first: bool) -> None:
    attempt = await ask(world)
    if approved_first:
        await tap(world, attempt)
    world.clock.advance(600)
    if not approved_first:
        await tap(world, attempt)
    with pytest.raises(AttemptStateError):
        await world.login.consume_confirmation(attempt.id, STUDENT.id, "data_export")


@pytest.mark.parametrize(
    ("user", "action"), [("0" * 24, "data_export"), (STUDENT.id, "account_deletion")]
)
async def test_another_student_or_action_finds_nothing(
    world: World, user: str, action: str
) -> None:
    attempt = await ask(world)
    await tap(world, attempt)
    with pytest.raises(NotFoundError):
        await world.login.consume_confirmation(attempt.id, user, action)
