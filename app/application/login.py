"""Login orchestration: start an attempt, poll it, fall back, complete with Hydra."""

import hashlib
import hmac
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from app.application.ports import (
    AttemptLimiter,
    HydraClient,
    LoginChallenge,
    RequestPublisher,
    client_domain,
)
from app.domain.attempt import Attempt, AttemptRepository, AttemptStatus, AuditLog, FailReason
from app.domain.errors import (
    AttemptLockedError,
    AttemptStateError,
    BindingError,
    FallbackNotAllowedError,
    MethodUnavailableError,
    NotFoundError,
    RateLimitedError,
    UpstreamError,
    UserNotVerifiedError,
)
from app.domain.methods import (
    AuthMethod,
    MethodInput,
    MethodRegistry,
    Outcome,
    StartContext,
)

if TYPE_CHECKING:
    from app.domain.policy import FlowPolicy
    from app.domain.user import UserRepository, UserView

logger = logging.getLogger(__name__)

Clock = Callable[[], datetime]


def utcnow() -> datetime:
    return datetime.now(UTC)


def hash_binding(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def check_binding(attempt: Attempt, token: str | None) -> None:
    if not token or not hmac.compare_digest(hash_binding(token), attempt.binding_hash):
        msg = "attempt belongs to another browser"
        raise BindingError(msg)


@dataclass(frozen=True, slots=True)
class LoginPrompt:
    login: LoginChallenge
    domain: str
    user: UserView | None = None


@dataclass(frozen=True, slots=True)
class SkipRedirect:
    url: str


@dataclass(frozen=True, slots=True)
class StartedFlow:
    attempt: Attempt
    binding_token: str


@dataclass(frozen=True, slots=True)
class AttemptView:
    attempt: Attempt
    fallbacks: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class BotResult:
    attempt_id: str
    outcome: Outcome
    chosen: int | None = None


class LoginService:
    def __init__(  # noqa: PLR0913
        self,
        *,
        hydra: HydraClient,
        users: UserRepository,
        attempts: AttemptRepository,
        audit: AuditLog,
        registry: MethodRegistry,
        policy: FlowPolicy,
        publisher: RequestPublisher,
        limiter: AttemptLimiter,
        remember: bool = False,
        remember_for: int = 0,
        clock: Clock = utcnow,
    ) -> None:
        self._hydra = hydra
        self._users = users
        self._attempts = attempts
        self._audit = audit
        self._registry = registry
        self._policy = policy
        self._publisher = publisher
        self._limiter = limiter
        self._remember = remember
        self._remember_for = remember_for
        self._clock = clock

    async def begin(
        self, challenge: str, *, show_account: bool = False
    ) -> LoginPrompt | SkipRedirect:
        login = await self._hydra.get_login(challenge)
        if login.skip and not show_account:
            url = await self._hydra.accept_login(
                challenge,
                subject=login.subject,
                amr=[],
                acr="",
                remember=self._remember,
                remember_for=self._remember_for,
            )
            return SkipRedirect(url)
        user = await self._users.get_by_id(login.subject) if login.skip else None
        return LoginPrompt(login, client_domain(login.request_url, login.client), user)

    async def continue_remembered(self, challenge: str) -> str:
        login = await self._hydra.get_login(challenge)
        if not login.skip:
            raise AttemptStateError
        user = await self._require_user(login.subject)
        if not user.is_verified:
            raise UserNotVerifiedError
        return await self._hydra.accept_login(
            challenge,
            subject=user.id,
            amr=[],
            acr="",
            remember=self._remember,
            remember_for=self._remember_for,
        )

    async def request_url(self, challenge: str) -> str:
        return (await self._hydra.get_login(challenge)).request_url

    async def submit_login(
        self,
        challenge: str,
        login_name: str,
        *,
        device_hint: str,
        locale: str,
        client_ip: str = "",
    ) -> StartedFlow:
        user = await self._users.get_by_login(login_name.strip().lower())
        if user is None:
            kind = "user"
            raise NotFoundError(kind, login_name)
        if not user.is_verified:
            raise UserNotVerifiedError
        binding_token = secrets.token_urlsafe(32)
        method = self._registry.get(self._policy.primary)
        attempt = await self._start(
            user,
            method,
            challenge,
            binding_hash=hash_binding(binding_token),
            device_hint=device_hint,
            locale=locale,
            client_ip=client_ip,
        )
        return StartedFlow(attempt, binding_token)

    async def fallback(
        self,
        attempt_id: str,
        method_id: str,
        binding_token: str | None,
        *,
        device_hint: str,
        client_ip: str = "",
    ) -> Attempt:
        previous = await self._owned(attempt_id, binding_token)
        if previous.status is AttemptStatus.LOCKED:
            raise AttemptLockedError
        if not self._policy.allows_fallback(previous.fail_reason):
            raise FallbackNotAllowedError
        user = await self._require_user(previous.user_id)
        allowed = self._registry.fallbacks(user, self._policy, exclude=previous.method)
        method = next((m for m in allowed if m.id == method_id), None)
        if method is None:
            raise MethodUnavailableError(method_id)
        return await self._start(
            user,
            method,
            previous.login_challenge,
            binding_hash=previous.binding_hash,
            device_hint=device_hint,
            locale=user.language or "",
            previous_id=previous.id,
            client_ip=client_ip,
        )

    async def status(self, attempt_id: str, binding_token: str | None) -> AttemptView:
        attempt = await self._owned(attempt_id, binding_token)
        fallbacks: tuple[str, ...] = ()
        if self._policy.allows_fallback(attempt.fail_reason):
            user = await self._require_user(attempt.user_id)
            existing = await self._attempts.by_challenge(attempt.login_challenge)
            used = {a.method for a in existing}
            if len(existing) < self._policy.max_attempts_per_challenge:
                fallbacks = tuple(
                    m.id
                    for m in self._registry.fallbacks(user, self._policy, exclude=attempt.method)
                    if m.id not in used
                )
        return AttemptView(attempt, fallbacks)

    async def submit_code(self, attempt_id: str, binding_token: str | None, code: str) -> Attempt:
        attempt = await self._owned(attempt_id, binding_token)
        if not attempt.is_open:
            return attempt
        await self._limiter.check_open(attempt.user_id)
        # Spend the try first, atomically: parallel guesses cannot exceed tries_left.
        spent = await self._attempts.consume_try(attempt.id, self._clock())
        if spent is None:
            return await self._current(attempt)
        updated = self._registry.get(spent.method).finish(
            spent, MethodInput(code=code), self._clock()
        )
        if updated.status is not AttemptStatus.APPROVED:
            await self._limiter.otp_failed(spent.user_id)
        if updated.status is spent.status:
            return updated
        return await self._transition(updated)

    async def apply_bot_result(self, result: BotResult) -> None:
        attempt = await self._attempts.get(result.attempt_id)
        if attempt is None:
            logger.warning("result for unknown attempt", extra={"attempt_id": result.attempt_id})
            return
        response = MethodInput(outcome=result.outcome, chosen=result.chosen)
        updated = self._registry.get(attempt.method).finish(attempt, response, self._clock())
        if updated != attempt:
            await self._transition(updated)

    async def complete(self, attempt_id: str, binding_token: str | None) -> str:
        attempt = await self._owned(attempt_id, binding_token)
        if attempt.status is not AttemptStatus.APPROVED:
            raise AttemptStateError
        if not await self._attempts.mark_completed(attempt.id):
            raise AttemptStateError
        try:
            url = await self._hydra.accept_login(
                attempt.login_challenge,
                subject=attempt.user_id,
                amr=[attempt.amr],
                acr=attempt.acr,
                remember=self._remember,
                remember_for=self._remember_for,
            )
        except BaseException:
            # Hydra failed: let the user retry instead of burning the approved attempt.
            await self._attempts.reopen_completion(attempt.id)
            raise
        await self._audit.record(
            "login.completed", attempt_id=attempt.id, user_id=attempt.user_id, method=attempt.method
        )
        return url

    async def _start(
        self,
        user: UserView,
        method: AuthMethod,
        challenge: str,
        *,
        binding_hash: str,
        device_hint: str,
        locale: str,
        previous_id: str | None = None,
        client_ip: str = "",
    ) -> Attempt:
        if await self._attempts.has_locked(challenge):
            raise AttemptLockedError
        if not method.available(user):
            raise MethodUnavailableError(method.id)
        await self._check_challenge_budget(challenge, method)
        login = await self._hydra.get_login(challenge)
        started = method.start(
            StartContext(
                user=user,
                login_challenge=challenge,
                client_name=login.client.name,
                client_domain=client_domain(login.request_url, login.client),
                device_hint=device_hint,
                locale=locale or user.language or "",
                binding_hash=binding_hash,
                now=self._clock(),
                previous_id=previous_id,
            )
        )
        attempt = started.attempt
        ttl = int((attempt.expires_at - self._clock()).total_seconds()) + 1
        await self._limiter.begin(user.id, attempt.id, ttl=ttl, client_ip=client_ip)
        # Persist first: the bot's answer may arrive before publish() returns.
        try:
            await self._attempts.add(attempt)
        except BaseException:
            await self._limiter.release(user.id, attempt.id)
            raise
        await self._audit.record(
            "attempt.started", attempt_id=attempt.id, user_id=user.id, method=method.id
        )
        try:
            await self._publisher.publish(started.request)
        except UpstreamError:
            logger.exception("could not queue auth request", extra={"attempt_id": attempt.id})
            attempt = await self._transition(attempt.fail(FailReason.DELIVERY_FAILED))
        return attempt

    async def _check_challenge_budget(self, challenge: str, method: AuthMethod) -> None:
        """One open attempt, at most one per method and a small total per login challenge."""
        existing = await self._attempts.by_challenge(challenge)
        now = self._clock()
        if any(a.is_open and now < a.expires_at for a in existing):
            raise AttemptStateError
        if any(a.method == method.id for a in existing):
            raise MethodUnavailableError(method.id)
        if len(existing) >= self._policy.max_attempts_per_challenge:
            raise RateLimitedError

    async def _owned(self, attempt_id: str, binding_token: str | None) -> Attempt:
        attempt = await self._attempts.get(attempt_id)
        if attempt is None:
            kind = "attempt"
            raise NotFoundError(kind, attempt_id)
        check_binding(attempt, binding_token)
        expired = attempt.expire_if_due(self._clock())
        if expired is not attempt:
            return await self._transition(expired)
        return attempt

    async def _current(self, attempt: Attempt) -> Attempt:
        return await self._attempts.get(attempt.id) or attempt

    async def _transition(self, updated: Attempt) -> Attempt:
        """Compare-and-set the new state; on a lost race return what the winner stored."""
        if not await self._attempts.transition(updated):
            return await self._current(updated)
        await self._audit_change(updated)
        if not updated.is_open:
            await self._limiter.release(updated.user_id, updated.id)
        if updated.status is AttemptStatus.LOCKED:
            await self._limiter.not_me(updated.user_id)
        return updated

    async def _require_user(self, user_id: str) -> UserView:
        user = await self._users.get_by_id(user_id)
        if user is None:
            kind = "user"
            raise NotFoundError(kind, user_id)
        return user

    async def _audit_change(self, attempt: Attempt) -> None:
        await self._audit.record(
            f"attempt.{attempt.status.value}",
            attempt_id=attempt.id,
            user_id=attempt.user_id,
            method=attempt.method,
            reason=attempt.fail_reason.value if attempt.fail_reason else None,
        )
