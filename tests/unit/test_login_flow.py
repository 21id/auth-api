import asyncio
from dataclasses import replace

import pytest

from app.application.login import BotResult, StartedFlow
from app.domain.attempt import Attempt, AttemptStatus, FailReason, RequestContext
from app.domain.errors import (
    AttemptLockedError,
    AttemptStateError,
    BindingError,
    FallbackNotAllowedError,
    MethodUnavailableError,
    RateLimitedError,
    UpstreamError,
)
from app.domain.policy import RateLimits
from tests.conftest import KEY, World
from tests.fakes import STUDENT

CHALLENGE = "lc-1"


async def start(world: World) -> StartedFlow:
    return await world.login.submit_login(
        CHALLENGE, "Alice", context=RequestContext(device="Chrome"), locale=""
    )


async def test_start_publishes_push_with_three_numbers(world: World) -> None:
    flow = await start(world)
    request = world.publisher.sent[0]
    assert request.type == "push_approve"
    assert flow.attempt.number in request.numbers
    assert len(set(request.numbers)) == 3
    assert request.client_domain == "app.example.org"
    assert flow.attempt.status is AttemptStatus.PENDING


async def test_unknown_and_unverified_users(world: World) -> None:
    ghost = await world.login.submit_login(CHALLENGE, "nobody", context=RequestContext(), locale="")
    world.users.users[STUDENT.id] = replace(STUDENT, is_verified=False)
    unverified = await world.login.submit_login(
        "lc-2", "alice", context=RequestContext(), locale=""
    )
    assert ghost.attempt.is_open
    assert unverified.attempt.is_open
    assert world.publisher.sent == []


async def test_right_number_approves_and_completes_once(world: World) -> None:
    flow = await start(world)
    attempt = flow.attempt
    await world.login.apply_bot_result(BotResult(attempt.id, "chosen", attempt.number))
    assert (await world.login.status(attempt.id, flow.binding_token)).attempt.status is (
        AttemptStatus.APPROVED
    )
    url = await world.login.complete(attempt.id, flow.binding_token)
    assert url == "https://hydra.example.org/after-login"
    _, call = world.hydra.calls[-1]
    assert call["subject"] == STUDENT.id
    assert call["amr"] == ["tg_push"]
    with pytest.raises(AttemptStateError):
        await world.login.complete(attempt.id, flow.binding_token)


async def test_wrong_number_fails_and_offers_fallbacks(world: World) -> None:
    flow = await start(world)
    wrong = next(n for n in flow.attempt.numbers if n != flow.attempt.number)
    await world.login.apply_bot_result(BotResult(flow.attempt.id, "chosen", wrong))
    view = await world.login.status(flow.attempt.id, flow.binding_token)
    assert view.attempt.fail_reason is FailReason.WRONG_NUMBER
    assert view.fallbacks == ("otp_telegram", "otp_email")


async def test_not_me_locks_the_challenge_and_forbids_fallback(world: World) -> None:
    flow = await start(world)
    await world.login.apply_bot_result(BotResult(flow.attempt.id, "not_me", None))
    view = await world.login.status(flow.attempt.id, flow.binding_token)
    assert view.attempt.status is AttemptStatus.LOCKED
    assert view.fallbacks == ()
    with pytest.raises(AttemptLockedError):
        await world.login.fallback(
            flow.attempt.id, "otp_email", flow.binding_token, context=RequestContext()
        )
    with pytest.raises(AttemptLockedError):
        await start(world)


async def test_timeout_allows_fallback_and_excludes_previous_method(world: World) -> None:
    flow = await start(world)
    world.clock.advance(121)
    view = await world.login.status(flow.attempt.id, flow.binding_token)
    assert view.attempt.fail_reason is FailReason.TIMEOUT
    second = await world.login.fallback(
        flow.attempt.id, "otp_telegram", flow.binding_token, context=RequestContext()
    )
    assert second.previous_id == flow.attempt.id
    assert second.method == "otp_telegram"
    assert world.publisher.sent[-1].channel == "telegram"
    world.clock.advance(301)
    view = await world.login.status(second.id, flow.binding_token)
    assert view.fallbacks == ("otp_email",)


async def test_fallback_not_allowed_while_pending_or_unknown_method(world: World) -> None:
    flow = await start(world)
    with pytest.raises(FallbackNotAllowedError):
        await world.login.fallback(
            flow.attempt.id, "otp_email", flow.binding_token, context=RequestContext()
        )
    world.clock.advance(121)
    with pytest.raises(MethodUnavailableError):
        await world.login.fallback(
            flow.attempt.id, "face", flow.binding_token, context=RequestContext()
        )


async def test_other_browser_is_rejected(world: World) -> None:
    flow = await start(world)
    with pytest.raises(BindingError):
        await world.login.status(flow.attempt.id, "stolen")
    with pytest.raises(BindingError):
        await world.login.status(flow.attempt.id, None)


async def test_delivery_failure_to_queue_stays_pending_and_is_audited(world: World) -> None:
    world.publisher.fail = True
    flow = await start(world)
    stored = world.attempts.items[flow.attempt.id]
    assert stored.status is AttemptStatus.PENDING
    assert stored.fail_reason is None
    assert world.audit.names() == ["attempt.started", "attempt.delivery_failed"]


async def _otp(world: World) -> tuple[Attempt, str]:
    flow = await start(world)
    world.clock.advance(121)
    await world.login.status(flow.attempt.id, flow.binding_token)
    attempt = await world.login.fallback(
        flow.attempt.id, "otp_telegram", flow.binding_token, context=RequestContext()
    )
    return attempt, flow.binding_token


async def test_otp_correct_code_approves(world: World) -> None:
    attempt, token = await _otp(world)
    code = world.publisher.sent[-1].code
    done = await world.login.submit_code(attempt.id, token, f" {code} ")
    assert done.status is AttemptStatus.APPROVED
    assert done.amr == "otp_tg"


async def test_otp_code_is_not_stored_in_clear(world: World) -> None:
    attempt, _ = await _otp(world)
    code = world.publisher.sent[-1].code
    assert code is not None
    assert code not in repr(world.attempts.items[attempt.id])


async def test_otp_five_wrong_tries_then_too_many(world: World) -> None:
    attempt, token = await _otp(world)
    real = world.publisher.sent[-1].code
    wrong = "000000" if real != "000000" else "111111"
    for left in (4, 3, 2, 1):
        current = await world.login.submit_code(attempt.id, token, wrong)
        assert current.is_open
        assert current.tries_left == left
    final = await world.login.submit_code(attempt.id, token, wrong)
    assert final.fail_reason is FailReason.TOO_MANY_TRIES
    again = await world.login.submit_code(attempt.id, token, real or "")
    assert again.status is AttemptStatus.FAILED


async def test_otp_expires(world: World) -> None:
    attempt, token = await _otp(world)
    world.clock.advance(301)
    done = await world.login.submit_code(attempt.id, token, world.publisher.sent[-1].code or "")
    assert done.fail_reason is FailReason.TIMEOUT


async def test_bot_delivery_failed_for_otp(world: World) -> None:
    attempt, _ = await _otp(world)
    await world.login.apply_bot_result(BotResult(attempt.id, "delivery_failed", None))
    assert world.attempts.items[attempt.id].status is AttemptStatus.PENDING
    assert world.audit.names()[-1] == "attempt.delivery_failed"


async def test_otp_delivered_marks_flag(world: World) -> None:
    attempt, _ = await _otp(world)
    await world.login.apply_bot_result(BotResult(attempt.id, "delivered", None))
    assert world.attempts.items[attempt.id].delivered


async def test_late_result_does_not_resurrect_failed_attempt(world: World) -> None:
    flow = await start(world)
    await world.login.apply_bot_result(
        BotResult(
            flow.attempt.id,
            "chosen",
            next(n for n in flow.attempt.numbers if n != flow.attempt.number),
        )
    )
    await world.login.apply_bot_result(BotResult(flow.attempt.id, "chosen", flow.attempt.number))
    assert world.attempts.items[flow.attempt.id].status is AttemptStatus.FAILED


def test_hash_key_constant() -> None:
    assert len(KEY) >= 32


async def _fail_primary(world: World, flow: StartedFlow) -> None:
    world.clock.advance(121)
    await world.login.status(flow.attempt.id, flow.binding_token)


async def test_concurrent_wrong_codes_never_exceed_tries(world: World) -> None:
    attempt, token = await _otp(world)
    real = world.publisher.sent[-1].code or ""
    wrong = "000000" if real != "000000" else "111111"
    guesses = [wrong] * 19 + [real]
    await asyncio.gather(
        *(world.login.submit_code(attempt.id, token, g) for g in guesses),
        return_exceptions=True,
    )
    stored = world.attempts.items[attempt.id]
    assert stored.tries_left == 0
    assert stored.status is AttemptStatus.FAILED
    assert stored.fail_reason is FailReason.TOO_MANY_TRIES


async def test_stale_transition_cannot_overwrite_terminal_state(world: World) -> None:
    flow = await start(world)
    stale = flow.attempt
    await world.login.apply_bot_result(BotResult(stale.id, "chosen", stale.number))
    assert not await world.attempts.transition(stale.fail(FailReason.TIMEOUT))
    assert world.attempts.items[stale.id].status is AttemptStatus.APPROVED


async def test_fallback_after_too_many_tries_is_refused(world: World) -> None:
    attempt, token = await _otp(world)
    wrong = "000000" if world.publisher.sent[-1].code != "000000" else "111111"
    for _ in range(5):
        await world.login.submit_code(attempt.id, token, wrong)
    view = await world.login.status(attempt.id, token)
    assert view.fallbacks == ()
    with pytest.raises(FallbackNotAllowedError):
        await world.login.fallback(attempt.id, "otp_email", token, context=RequestContext())


async def test_repeated_fallback_from_same_attempt_is_refused(world: World) -> None:
    flow = await start(world)
    await _fail_primary(world, flow)
    await world.login.fallback(
        flow.attempt.id, "otp_telegram", flow.binding_token, context=RequestContext()
    )
    with pytest.raises((AttemptStateError, MethodUnavailableError)):
        await world.login.fallback(
            flow.attempt.id, "otp_telegram", flow.binding_token, context=RequestContext()
        )
    assert len(await world.attempts.by_challenge(CHALLENGE)) == 2


async def test_fallback_cap_per_challenge(world: World) -> None:
    flow = await start(world)
    await _fail_primary(world, flow)
    tg = await world.login.fallback(
        flow.attempt.id, "otp_telegram", flow.binding_token, context=RequestContext()
    )
    world.clock.advance(301)
    await world.login.status(tg.id, flow.binding_token)
    mail = await world.login.fallback(
        tg.id, "otp_email", flow.binding_token, context=RequestContext()
    )
    world.clock.advance(301)
    await world.login.status(mail.id, flow.binding_token)
    assert len(await world.attempts.by_challenge(CHALLENGE)) == 3
    for method in ("otp_telegram", "otp_email"):
        with pytest.raises((RateLimitedError, MethodUnavailableError)):
            await world.login.fallback(
                mail.id, method, flow.binding_token, context=RequestContext()
            )
    assert len(await world.attempts.by_challenge(CHALLENGE)) == 3


async def test_second_primary_while_pending_is_refused(world: World) -> None:
    await start(world)
    with pytest.raises((AttemptStateError, MethodUnavailableError)):
        await start(world)


async def test_not_me_blocks_the_source_on_other_challenges(world: World) -> None:
    flow = await start(world)
    await world.login.apply_bot_result(BotResult(flow.attempt.id, "not_me", None))
    with pytest.raises(AttemptLockedError):
        await world.login.submit_login("lc-other", "Alice", context=RequestContext(), locale="")


async def test_one_open_attempt_per_user_across_challenges(world: World) -> None:
    await start(world)
    with pytest.raises(RateLimitedError):
        await world.login.submit_login("lc-other", "Alice", context=RequestContext(), locale="")


async def test_user_start_limit(world: World) -> None:
    world.limiter.limits = RateLimits(user_starts=2)
    for n in range(2):
        flow = await world.login.submit_login(
            f"lc-{n}", "Alice", context=RequestContext(), locale=""
        )
        await world.login.apply_bot_result(
            BotResult(
                flow.attempt.id,
                "chosen",
                next(n for n in flow.attempt.numbers if n != flow.attempt.number),
            )
        )
    with pytest.raises(RateLimitedError):
        await world.login.submit_login("lc-x", "Alice", context=RequestContext(), locale="")


async def test_ip_start_limit(world: World) -> None:
    world.limiter.limits = RateLimits(ip_starts=1, user_starts=99)
    flow = await world.login.submit_login(
        "lc-a", "Alice", context=RequestContext(ip="1.2.3.4"), locale=""
    )
    await world.login.apply_bot_result(
        BotResult(
            flow.attempt.id,
            "chosen",
            next(n for n in flow.attempt.numbers if n != flow.attempt.number),
        )
    )
    with pytest.raises(RateLimitedError):
        await world.login.submit_login(
            "lc-b", "Alice", context=RequestContext(ip="1.2.3.4"), locale=""
        )


async def test_failed_code_budget_triggers_cooldown(world: World) -> None:
    world.limiter.limits = RateLimits(otp_failure_budget=2)
    attempt, token = await _otp(world)
    wrong = "000000" if world.publisher.sent[-1].code != "000000" else "111111"
    await world.login.submit_code(attempt.id, token, wrong)
    await world.login.submit_code(attempt.id, token, wrong)
    with pytest.raises(RateLimitedError):
        await world.login.submit_code(attempt.id, token, world.publisher.sent[-1].code or "")


async def test_complete_survives_hydra_failure(world: World) -> None:
    flow = await start(world)
    await world.login.apply_bot_result(BotResult(flow.attempt.id, "chosen", flow.attempt.number))
    world.hydra.fail_accept = True
    with pytest.raises(UpstreamError):
        await world.login.complete(flow.attempt.id, flow.binding_token)
    world.hydra.fail_accept = False
    url = await world.login.complete(flow.attempt.id, flow.binding_token)
    assert url.startswith("https://")
