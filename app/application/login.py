"""Login orchestration: start an attempt, poll it, fall back, complete with Hydra."""

import hashlib
import hmac
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol

from app.application.ports import (
    AttemptLimiter,
    HydraClient,
    LoginChallenge,
    RequestPublisher,
    client_domain,
    silent_allowed,
)
from app.domain.attempt import (
    Attempt,
    AttemptRepository,
    AttemptStatus,
    AuditLog,
    FailReason,
    RequestContext,
    accepting,
)
from app.domain.errors import (
    AttemptLockedError,
    AttemptStateError,
    BindingError,
    FallbackNotAllowedError,
    LoginRestartRequiredError,
    MethodUnavailableError,
    NotFoundError,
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
from app.domain.policy import source_of
from app.domain.user import UserView

if TYPE_CHECKING:
    from collections.abc import Iterable

    from app.domain.policy import FlowPolicy
    from app.domain.user import UserRepository

logger = logging.getLogger(__name__)

Clock = Callable[[], datetime]

# A Telegram consent answer applies only while the browser's attempt cookie is alive.
CONSENT_WINDOW = timedelta(seconds=900)


class ChatConsent(Protocol):
    """What LoginService needs from the consent service to ask for consent in Telegram."""

    async def describe(
        self, scopes: Iterable[str], lang: str, *, sandbox: bool = False
    ) -> list[dict[str, Any]]: ...

    async def accept_from_chat(
        self,
        consent_challenge: str,
        *,
        user_id: str,
        client_id: str,
        requested: frozenset[str],
        granted: list[str],
        device_hint: str = "",
    ) -> str: ...

    def is_first_party(self, client_id: str) -> bool: ...


def utcnow() -> datetime:
    return datetime.now(UTC)


# Attempts that confirm an action instead of answering a Hydra login request.
CONFIRM_PREFIX = "confirm:"


def hash_binding(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def check_binding(attempt: Attempt, token: str | None) -> None:
    if not token or not hmac.compare_digest(hash_binding(token), attempt.binding_hash):
        msg = "attempt belongs to another browser"
        raise BindingError(msg)


def decoy_user(login: str) -> UserView:
    """Build a stand-in with stable limits: unknown nicknames behave like registered ones."""
    key = hashlib.sha256(f"decoy:{login}".encode()).hexdigest()[:24]
    return UserView(id=key, login=login, is_verified=False, telegram_id=0)


def _methods_of_flow(attempts: list[Attempt], attempt_id: str) -> set[str]:
    """Return the methods used since this flow began: one nickname form and its fallbacks."""
    previous = {a.id: a.previous_id for a in attempts}

    def root(key: str) -> str:
        while parent := previous.get(key):
            key = parent
        return key

    start = root(attempt_id)
    return {a.method for a in attempts if root(a.id) == start}


def _origin(context: RequestContext) -> dict[str, str | None]:
    """Audit source of an attempt: bot results arrive with no browser request to read it from."""
    return {"ip": context.ip or None, "user_agent": context.device or None}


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
    consent: str | None = None
    granted_scopes: tuple[str, ...] = ()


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
        consent: ChatConsent | None = None,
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
        self._consent = consent
        self._clock = clock

    async def begin(self, challenge: str) -> LoginPrompt | SkipRedirect:
        login = await self._hydra.get_login(challenge)
        user = await self._users.get_by_id(login.subject) if login.skip else None
        if user and user.is_verified and silent_allowed(login.request_url):
            return SkipRedirect(await self._accept_remembered(challenge, user))
        # The docs and CLI refuse a sign-in of unknown age, so "continue" is offered to them
        # only when it is known when the student really signed in; else they sign in again.
        if user and await self._unknown_age(login):
            user = None
        return LoginPrompt(login, client_domain(login.request_url, login.client), user)

    async def continue_remembered(self, challenge: str) -> str:
        login = await self._hydra.get_login(challenge)
        if not login.skip:
            raise AttemptStateError
        user = await self._require_user(login.subject)
        if not user.is_verified:
            raise UserNotVerifiedError
        if await self._unknown_age(login):
            raise AttemptStateError
        return await self._accept_remembered(challenge, user)

    async def _unknown_age(self, login: LoginChallenge) -> bool:
        return bool(
            self._consent
            and self._consent.is_first_party(login.client.id)
            and await self._hydra.remembered_auth_time(login.session) is None
        )

    async def _accept_remembered(self, challenge: str, user: UserView) -> str:
        async with accepting(self._attempts, challenge):
            return await self._hydra.accept_login(
                challenge,
                subject=user.id,
                amr=[],
                acr="",
                remember=self._remember,
                remember_for=self._remember_for,
            )

    async def cancel(self, challenge: str) -> str:
        """End the login request; the app gets `access_denied`, as after a refused consent."""
        if await self._attempts.is_locked(challenge):
            return await self._reject(challenge, "The sign-in was stopped.")
        # Sealed for good: an approval that arrives later completes nothing.
        async with accepting(self._attempts, challenge):
            return await self._reject(challenge, "The student cancelled the sign-in.")

    async def cancel_attempt(self, attempt_id: str, binding_token: str | None) -> str:
        attempt = await self._withdraw(await self._owned(attempt_id, binding_token))
        return await self.cancel(attempt.login_challenge)

    async def leave(self, attempt_id: str, binding_token: str | None) -> str:
        """Withdraw an attempt; return its challenge, on which another one may start."""
        attempt = await self._withdraw(await self._owned(attempt_id, binding_token))
        if attempt.status is AttemptStatus.LOCKED:
            raise AttemptLockedError
        return attempt.login_challenge

    async def has_attempts_left(self, challenge: str) -> bool:
        existing = await self._attempts.by_challenge(challenge)
        return len(existing) < self._policy.max_attempts_per_challenge

    async def _replace_open(self, challenge: str, binding_token: str) -> None:
        """Withdraw what this browser left open: the student went back and starts again."""
        for attempt in await self._attempts.by_challenge(challenge):
            if attempt.is_open and hmac.compare_digest(
                attempt.binding_hash, hash_binding(binding_token)
            ):
                await self._withdraw(attempt)

    async def _withdraw(self, attempt: Attempt) -> Attempt:
        """Expire a pending attempt now, so it does not block the student's next one."""
        if not attempt.is_open:
            return attempt
        return await self._transition(attempt.expire_if_due(attempt.expires_at))

    async def _reject(self, challenge: str, description: str) -> str:
        return await self._hydra.reject_login(
            challenge, error="access_denied", description=description
        )

    async def request_url(self, challenge: str) -> str:
        return (await self._hydra.get_login(challenge)).request_url

    async def submit_login(
        self,
        challenge: str,
        login_name: str,
        *,
        context: RequestContext,
        locale: str,
        binding_token: str | None = None,
    ) -> StartedFlow:
        """`binding_token` is the browser's previous one: only it may replace its attempt."""
        await self._limiter.admit_source(source_of(context.ip))
        if binding_token:
            await self._replace_open(challenge, binding_token)
        name = login_name.strip().lower()
        user = await self._users.get_by_login(name)
        # Unknown and unverified look the same: a nickname must not reveal registration.
        if user is None or not user.is_verified:
            user = decoy_user(name)
        new_token = secrets.token_urlsafe(32)
        method = self._registry.get(self._policy.primary)
        attempt = await self._start(
            user,
            method,
            challenge,
            binding_hash=hash_binding(new_token),
            context=context,
            locale=locale,
        )
        return StartedFlow(attempt, new_token)

    async def fallback(
        self,
        attempt_id: str,
        method_id: str,
        binding_token: str | None,
        *,
        context: RequestContext,
    ) -> Attempt:
        previous = await self._owned(attempt_id, binding_token)
        if previous.status is AttemptStatus.LOCKED:
            raise AttemptLockedError
        if not self._policy.allows_fallback(previous.fail_reason):
            raise FallbackNotAllowedError
        user = await self._user_of(previous)
        allowed = self._registry.fallbacks(self._policy, exclude=previous.method)
        method = next((m for m in allowed if m.id == method_id), None)
        if method is None:
            raise MethodUnavailableError(method_id)
        await self._limiter.admit_source(source_of(context.ip))
        return await self._start(
            user,
            method,
            previous.login_challenge,
            binding_hash=previous.binding_hash,
            context=context,
            locale=user.language or "",
            previous_id=previous.id,
        )

    async def status(self, attempt_id: str, binding_token: str | None) -> AttemptView:
        attempt = await self._owned(attempt_id, binding_token)
        fallbacks: tuple[str, ...] = ()
        if self._policy.allows_fallback(attempt.fail_reason):
            existing = await self._attempts.by_challenge(attempt.login_challenge)
            used = _methods_of_flow(existing, attempt.id)
            if len(existing) < self._policy.max_attempts_per_challenge:
                fallbacks = tuple(
                    m.id
                    for m in self._registry.fallbacks(self._policy, exclude=attempt.method)
                    if m.id not in used
                )
        return AttemptView(attempt, fallbacks)

    async def submit_code(self, attempt_id: str, binding_token: str | None, code: str) -> Attempt:
        return await self._try_code(await self._owned(attempt_id, binding_token), code)

    async def _try_code(self, attempt: Attempt, code: str) -> Attempt:
        if not attempt.is_open:
            return attempt
        source = source_of(attempt.context.ip)
        await self._limiter.check_open(attempt.user_id, source)
        # Spend the try first, atomically: parallel guesses cannot exceed tries_left.
        spent = await self._attempts.consume_try(attempt.id, self._clock())
        if spent is None:
            return await self._current(attempt)
        updated = self._registry.get(spent.method).finish(
            spent, MethodInput(code=code), self._clock()
        )
        if updated.status is not AttemptStatus.APPROVED:
            await self._limiter.otp_failed(spent.user_id, source)
        if updated.status is spent.status:
            return updated
        return await self._transition(updated)

    async def start_confirmation(
        self,
        user_id: str,
        *,
        action: str,
        method_id: str,
        context: RequestContext,
        locale: str,
    ) -> Attempt:
        """Ask a signed-in student to approve ``action`` in Telegram.

        No Hydra login stands behind it: the portal or CLI that asked is the only one
        that may use the answer, once.
        """
        user = await self._require_user(user_id)
        method = self._registry.get(method_id)
        if not user.is_verified or not method.available(user):
            raise MethodUnavailableError(method_id)
        await self._limiter.admit_source(source_of(context.ip))
        started = method.start(
            StartContext(
                user=user,
                login_challenge=CONFIRM_PREFIX + secrets.token_hex(16),
                client_name=action,
                client_domain="",
                context=context,
                locale=locale or user.language or "",
                binding_hash="",
                now=self._clock(),
                client_id=action,
            )
        )
        attempt = started.attempt
        await self._reserve(attempt, method, source_of(context.ip))
        await self._audit.record(
            "confirm.started",
            attempt_id=attempt.id,
            user_id=user.id,
            method=method.id,
            client_id=action,
            **_origin(context),
        )
        try:
            await self._publisher.publish(replace(started.request, action=action))
        except UpstreamError:
            logger.exception("could not queue confirmation", extra={"attempt_id": attempt.id})
            await self._audit_delivery_failure(attempt)
            raise
        return attempt

    async def confirmation(self, attempt_id: str, user_id: str, action: str) -> Attempt:
        """Find the confirmation of exactly this student and action; others do not exist."""
        attempt = await self._attempts.get(attempt_id)
        if (
            attempt is None
            or not attempt.login_challenge.startswith(CONFIRM_PREFIX)
            or attempt.user_id != user_id
            or attempt.client_id != action
        ):
            kind = "attempt"
            raise NotFoundError(kind, attempt_id)
        expired = attempt.expire_if_due(self._clock())
        return await self._transition(expired) if expired is not attempt else attempt

    async def confirmation_code(
        self, attempt_id: str, user_id: str, action: str, code: str
    ) -> Attempt:
        return await self._try_code(await self.confirmation(attempt_id, user_id, action), code)

    async def cancel_confirmation(self, attempt_id: str, user_id: str, action: str) -> None:
        """Withdraw one the student left: it must not block the next one they ask for."""
        await self._withdraw(await self.confirmation(attempt_id, user_id, action))

    async def consume_confirmation(self, attempt_id: str, user_id: str, action: str) -> Attempt:
        """Spend an approval. A second use, or one that expired unused, is refused."""
        attempt = await self.confirmation(attempt_id, user_id, action)
        if (
            attempt.status is not AttemptStatus.APPROVED
            or self._clock() >= attempt.expires_at
            or not await self._attempts.mark_completed(attempt.id)
        ):
            raise AttemptStateError
        await self._audit.record(
            "confirm.used",
            attempt_id=attempt.id,
            user_id=user_id,
            method=attempt.method,
            client_id=action,
            **_origin(attempt.context),
        )
        return attempt

    async def apply_bot_result(self, result: BotResult) -> None:
        attempt = await self._attempts.get(result.attempt_id)
        if attempt is None or attempt.decoy:
            logger.warning("result for unknown attempt", extra={"attempt_id": result.attempt_id})
            return
        response = MethodInput(
            outcome=result.outcome,
            chosen=result.chosen,
            consent=result.consent,
            granted_scopes=result.granted_scopes,
        )
        if result.outcome == "delivery_failed":
            await self._audit_delivery_failure(attempt)
        updated = self._registry.get(attempt.method).finish(attempt, response, self._clock())
        if updated.status is AttemptStatus.LOCKED:
            # Before the attempt: from here on no sibling can complete the challenge.
            await self._attempts.lock(attempt.login_challenge)
        if updated != attempt:
            attempt = await self._transition(updated)
        # Also on redelivery, in case Hydra was unreachable the first time.
        if attempt.fail_reason is FailReason.DENIED and not attempt.redirect_url:
            await self._reject_login(attempt)

    async def _reject_login(self, attempt: Attempt) -> None:
        try:
            url = await self._reject(attempt.login_challenge, "The student denied the request.")
        except NotFoundError:
            return  # The login request has expired: nothing left to reject.
        await self._attempts.set_redirect(attempt.id, url)

    async def complete(self, attempt_id: str, binding_token: str | None) -> str:
        attempt = await self._owned(attempt_id, binding_token)
        if attempt.status is not AttemptStatus.APPROVED:
            raise AttemptStateError
        async with accepting(self._attempts, attempt.login_challenge, attempt.id):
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
                    context={"attempt_id": attempt.id},
                )
            except BaseException:
                # Hydra failed: let the user retry instead of burning the approved attempt.
                await self._attempts.reopen_completion(attempt.id)
                raise
        await self._audit.record(
            "login.completed",
            attempt_id=attempt.id,
            user_id=attempt.user_id,
            method=attempt.method,
            client_id=attempt.client_id,
            **_origin(attempt.context),
        )
        await self._limiter.trust(attempt.user_id, source_of(attempt.context.ip))
        return url

    async def chat_consent(
        self, consent_challenge: str, binding_token: str | None, *, device_hint: str = ""
    ) -> str | None:
        """Apply what the student allowed in Telegram while signing in from this browser.

        None means there is nothing to apply and the consent page must be shown.
        A denial never gets here: it rejects the login itself.
        """
        if self._consent is None or not binding_token:
            return None
        consent = await self._hydra.get_consent(consent_challenge)
        attempt = await self._attempts.get(consent.attempt_id) if consent.attempt_id else None
        if (
            attempt is None
            or not attempt.completed
            or attempt.status is not AttemptStatus.APPROVED
            or attempt.consent != "granted"
            or not hmac.compare_digest(attempt.binding_hash, hash_binding(binding_token))
            or self._clock() - attempt.created_at > CONSENT_WINDOW
            or attempt.user_id != consent.subject
            or attempt.client_id != consent.client.id
            or set(attempt.scopes) != set(consent.requested_scope)
            or not await self._attempts.consume_consent(attempt.id)
        ):
            return None
        try:
            return await self._consent.accept_from_chat(
                consent_challenge,
                user_id=attempt.user_id,
                client_id=attempt.client_id,
                requested=frozenset(attempt.scopes),
                granted=list(attempt.granted_scopes),
                device_hint=device_hint,
            )
        except AttemptStateError:
            # E.g. a scope became sensitive meanwhile: fall back to the full consent page.
            return None

    async def _start(
        self,
        user: UserView,
        method: AuthMethod,
        challenge: str,
        *,
        binding_hash: str,
        context: RequestContext,
        locale: str,
        previous_id: str | None = None,
    ) -> Attempt:
        if await self._attempts.is_locked(challenge):
            raise AttemptLockedError
        login = await self._hydra.get_login(challenge)
        lang = locale or user.language or ""
        details: list[dict[str, Any]] = []
        reviewed = login.client.security_reviewed
        if self._consent is not None:
            reviewed = reviewed or self._consent.is_first_party(login.client.id)
            details = await self._consent.describe(
                login.requested_scope, lang or "en", sandbox=login.client.is_sandbox
            )
        started = method.start(
            StartContext(
                user=user,
                login_challenge=challenge,
                client_name=login.client.name,
                client_domain=client_domain(login.request_url, login.client),
                context=context,
                locale=lang,
                binding_hash=binding_hash,
                now=self._clock(),
                previous_id=previous_id,
                client_id=login.client.id,
                client_reviewed=reviewed,
                requested_scopes=login.requested_scope,
                scope_details=tuple(s for s in details if s["id"] != "openid"),
            )
        )
        attempt = started.attempt
        decoy = not user.is_verified
        if decoy:
            # An empty hash matches no code, and no bot ever learns the attempt id.
            attempt = replace(
                attempt, decoy=user.login, code_hash="" if attempt.code_hash else None
            )
        await self._reserve(attempt, method, source_of(context.ip))
        if decoy:
            return attempt
        await self._audit.record(
            "attempt.started",
            attempt_id=attempt.id,
            user_id=user.id,
            method=method.id,
            client_id=login.client.id,
            **_origin(context),
        )
        # An undeliverable request stays pending and times out, exactly like a decoy.
        if method.available(user):
            try:
                await self._publisher.publish(started.request)
            except UpstreamError:
                logger.exception("could not queue auth request", extra={"attempt_id": attempt.id})
                await self._audit_delivery_failure(attempt)
        return attempt

    async def _reserve(self, attempt: Attempt, method: AuthMethod, source: str) -> None:
        """Take the challenge slot and the limiter budget, then store the attempt."""
        challenge = attempt.login_challenge
        now = self._clock()
        if not await self._attempts.claim(challenge, attempt.id, now=now, until=attempt.expires_at):
            if await self._attempts.is_locked(challenge):
                raise AttemptLockedError
            raise AttemptStateError
        try:
            # Holding the slot, so no parallel start can change what is counted here.
            await self._check_challenge_budget(challenge, method, attempt.previous_id)
            ttl = int((attempt.expires_at - now).total_seconds()) + 1
            await self._limiter.begin(attempt.user_id, attempt.id, ttl=ttl, source=source)
            # Persist first: the bot's answer may arrive before publish() returns.
            try:
                await self._attempts.add(attempt)
            except BaseException:
                await self._limiter.release(attempt.user_id, attempt.id, source=source)
                raise
        except BaseException:
            await self._attempts.release(challenge, attempt.id)
            raise

    async def _check_challenge_budget(
        self, challenge: str, method: AuthMethod, previous_id: str | None
    ) -> None:
        """At most one attempt per method and flow, and a small total per login challenge."""
        existing = await self._attempts.by_challenge(challenge)
        if previous_id and method.id in _methods_of_flow(existing, previous_id):
            raise MethodUnavailableError(method.id)
        if len(existing) >= self._policy.max_attempts_per_challenge:
            raise LoginRestartRequiredError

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
        if not updated.decoy:
            await self._audit_change(updated)
        source = source_of(updated.context.ip)
        if not updated.is_open:
            await self._limiter.release(updated.user_id, updated.id, source=source)
        if updated.status in {AttemptStatus.FAILED, AttemptStatus.EXPIRED}:
            await self._attempts.release(updated.login_challenge, updated.id)
        if updated.fail_reason is FailReason.NOT_ME:
            await self._limiter.not_me(updated.user_id, source)
        return updated

    async def _user_of(self, attempt: Attempt) -> UserView:
        if attempt.decoy:
            return decoy_user(attempt.decoy)
        return await self._require_user(attempt.user_id)

    async def _require_user(self, user_id: str) -> UserView:
        user = await self._users.get_by_id(user_id)
        if user is None:
            kind = "user"
            raise NotFoundError(kind, user_id)
        return user

    async def _audit_delivery_failure(self, attempt: Attempt) -> None:
        await self._audit.record(
            "attempt.delivery_failed",
            attempt_id=attempt.id,
            user_id=attempt.user_id,
            method=attempt.method,
            client_id=attempt.client_id,
            **_origin(attempt.context),
        )

    async def _audit_change(self, attempt: Attempt) -> None:
        await self._audit.record(
            f"attempt.{attempt.status.value}",
            attempt_id=attempt.id,
            user_id=attempt.user_id,
            method=attempt.method,
            client_id=attempt.client_id,
            reason=attempt.fail_reason.value if attempt.fail_reason else None,
            **_origin(attempt.context),
        )
