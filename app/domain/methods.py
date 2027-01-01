"""Authentication methods. Adding one = implement `AuthMethod` and register it (see AGENTS.md)."""

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Protocol

from app.domain.attempt import Attempt, FailReason, RequestContext
from app.domain.errors import MethodUnavailableError

if TYPE_CHECKING:
    import random
    from collections.abc import Iterable

    from app.domain.policy import FlowPolicy
    from app.domain.user import UserView

# v2 adds request context and chat consent to push_approve; OTP messages are unchanged.
PUSH_VERSION = 2
OTP_VERSION = 1
RESULT_VERSIONS = (1, 2)
CONSENT_ANSWERS = ("granted", "denied", "page")
Outcome = Literal["chosen", "not_me", "delivered", "delivery_failed"]
OUTCOMES: tuple[str, ...] = ("chosen", "not_me", "delivered", "delivery_failed")
PUSH_NUMBER_RANGE = range(10, 100)
OTP_DIGITS = 6


@dataclass(frozen=True, slots=True)
class StartContext:
    user: UserView
    login_challenge: str
    client_name: str
    client_domain: str
    context: RequestContext
    locale: str
    binding_hash: str
    now: datetime
    previous_id: str | None = None
    client_id: str = ""
    client_reviewed: bool = False
    requested_scopes: tuple[str, ...] = ()
    # Catalog entries ({id, title, sensitive}) for the requested scopes, in the student's language.
    scope_details: tuple[dict[str, Any], ...] = ()

    @property
    def consent_mode(self) -> str:
        if not self.scope_details:
            return "none"
        # Another app's actions need the page, which names that app and leaves them unchecked.
        needs_page = any(s["sensitive"] or s.get("provider") for s in self.scope_details)
        return "page" if needs_page else "chat"


@dataclass(frozen=True, slots=True)
class OutboundRequest:
    """A message for the bot (contract stream `21id:auth:requests`), before signing."""

    type: Literal["push_approve", "otp"]
    attempt_id: str
    user_id: str
    telegram_id: int | None
    login: str
    client_name: str
    client_domain: str
    device_hint: str
    locale: str
    expires_at: int
    numbers: tuple[int, ...] = ()
    channel: Literal["telegram", "email"] | None = None
    code: str | None = None
    context: RequestContext = field(default_factory=RequestContext)
    client_reviewed: bool = False
    scopes: tuple[dict[str, Any], ...] = ()
    consent_mode: str = "none"
    # Set for a confirmation in the portal or CLI: the bot asks to approve this action.
    action: str = ""

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "v": PUSH_VERSION if self.type == "push_approve" else OTP_VERSION,
            "type": self.type,
            "attempt_id": self.attempt_id,
            "user_id": self.user_id,
            "telegram_id": self.telegram_id,
            "login": self.login,
            "client_name": self.client_name,
            "client_domain": self.client_domain,
            "device_hint": self.device_hint[:80],
            "locale": self.locale,
            "expires_at": self.expires_at,
        }
        if self.type == "push_approve":
            payload.update(
                numbers=list(self.numbers),
                ip=self.context.ip,
                city=self.context.city,
                country=self.context.country,
                device=self.context.device[:80],
                app={
                    "name": self.client_name,
                    "domain": self.client_domain,
                    "reviewed": self.client_reviewed,
                },
                scopes=[{k: s[k] for k in ("id", "title", "sensitive")} for s in self.scopes],
                consent_mode=self.consent_mode,
                # Hydra creates the consent challenge only after the browser finishes login.
                consent_url=None,
            )
        else:
            payload["channel"] = self.channel
            payload["code"] = self.code
        if self.action:
            payload["action"] = self.action
        return payload


@dataclass(frozen=True, slots=True)
class Started:
    attempt: Attempt
    request: OutboundRequest


@dataclass(frozen=True, slots=True)
class MethodInput:
    """Something that happened to an attempt: a bot result and/or a user-typed code."""

    outcome: Outcome | None = None
    chosen: int | None = None
    code: str | None = None
    consent: str | None = None
    granted_scopes: tuple[str, ...] = ()


class _Described(Protocol):
    id: str
    amr: str
    acr: str


class AuthMethod(Protocol):
    id: str
    amr: str
    acr: str

    def available(self, user: UserView) -> bool:
        """Whether the request can reach this student; never visible to the browser."""
        ...

    def start(self, ctx: StartContext) -> Started: ...

    def finish(self, attempt: Attempt, response: MethodInput, now: datetime) -> Attempt: ...


def hash_code(key: bytes, attempt_id: str, code: str) -> str:
    return hmac.new(key, f"{attempt_id}:{code}".encode(), hashlib.sha256).hexdigest()


def _new_attempt(method: _Described, ctx: StartContext, ttl: int, **extra: Any) -> Attempt:  # noqa: ANN401
    return Attempt(
        id=uuid.uuid4().hex,
        login_challenge=ctx.login_challenge,
        user_id=ctx.user.id,
        method=method.id,
        amr=method.amr,
        acr=method.acr,
        created_at=ctx.now,
        expires_at=ctx.now + timedelta(seconds=ttl),
        binding_hash=ctx.binding_hash,
        previous_id=ctx.previous_id,
        context=ctx.context,
        client_id=ctx.client_id,
        **extra,
    )


class TelegramPushMethod:
    """Push to the bot; the user taps the number shown on the web page (number matching)."""

    id = "tg_push"
    amr = "tg_push"
    acr = "21id:medium"

    def __init__(self, policy: FlowPolicy, rng: random.Random | None = None) -> None:
        self._policy = policy
        self._rng = rng or secrets.SystemRandom()

    def available(self, user: UserView) -> bool:
        return user.telegram_id is not None

    def start(self, ctx: StartContext) -> Started:
        numbers = tuple(self._rng.sample(PUSH_NUMBER_RANGE, 3))
        attempt = _new_attempt(
            self,
            ctx,
            self._policy.push_ttl_seconds,
            number=self._rng.choice(numbers),
            numbers=numbers,
            scopes=ctx.requested_scopes,
            consent_mode=ctx.consent_mode,
        )
        request = OutboundRequest(
            type="push_approve",
            attempt_id=attempt.id,
            user_id=ctx.user.id,
            telegram_id=ctx.user.telegram_id,
            login=ctx.user.login,
            client_name=ctx.client_name,
            client_domain=ctx.client_domain,
            device_hint=ctx.context.device,
            locale=ctx.locale,
            expires_at=int(attempt.expires_at.timestamp()),
            numbers=numbers,
            context=ctx.context,
            client_reviewed=ctx.client_reviewed,
            scopes=ctx.scope_details,
            consent_mode=attempt.consent_mode,
        )
        return Started(attempt, request)

    def finish(self, attempt: Attempt, response: MethodInput, now: datetime) -> Attempt:
        attempt = attempt.expire_if_due(now)
        if not attempt.is_open:
            return attempt
        match response.outcome:
            case "chosen":
                return self._chosen(attempt, response)
            case "not_me":
                return attempt.lock()
            case _:
                return attempt

    def _chosen(self, attempt: Attempt, response: MethodInput) -> Attempt:
        if response.consent == "denied":
            return attempt.deny()
        if response.chosen != attempt.number:
            return attempt.fail(FailReason.WRONG_NUMBER)
        return self._with_consent(attempt.approve(), response)

    @staticmethod
    def _with_consent(attempt: Attempt, response: MethodInput) -> Attempt:
        """Keep a Telegram answer only if this attempt offered it, within the requested set."""
        if attempt.consent_mode != "chat" or response.consent is None:
            return attempt
        granted = (
            tuple(s for s in attempt.scopes if s in response.granted_scopes)
            if response.consent == "granted"
            else ()
        )
        return replace(attempt, consent=response.consent, granted_scopes=granted)


class _OtpMethod:
    id: str
    amr: str
    acr = "21id:low"
    channel: Literal["telegram", "email"]

    def __init__(
        self, policy: FlowPolicy, hash_key: bytes, rng: random.Random | None = None
    ) -> None:
        self._policy = policy
        self._key = hash_key
        self._rng = rng or secrets.SystemRandom()

    def start(self, ctx: StartContext) -> Started:
        code = f"{self._rng.randrange(10**OTP_DIGITS):0{OTP_DIGITS}d}"
        attempt = _new_attempt(
            self, ctx, self._policy.otp_ttl_seconds, tries_left=self._policy.otp_max_tries
        )
        attempt = replace(attempt, code_hash=hash_code(self._key, attempt.id, code))
        request = OutboundRequest(
            type="otp",
            attempt_id=attempt.id,
            user_id=ctx.user.id,
            telegram_id=ctx.user.telegram_id,
            login=ctx.user.login,
            client_name=ctx.client_name,
            client_domain=ctx.client_domain,
            device_hint=ctx.context.device,
            locale=ctx.locale,
            expires_at=int(attempt.expires_at.timestamp()),
            channel=self.channel,
            code=code,
        )
        return Started(attempt, request)

    def finish(self, attempt: Attempt, response: MethodInput, now: datetime) -> Attempt:
        attempt = attempt.expire_if_due(now)
        if not attempt.is_open:
            return attempt
        if response.outcome == "delivered":
            return replace(attempt, delivered=True)
        if response.code is None or attempt.code_hash is None:
            return attempt
        return self._check_code(attempt, attempt.code_hash, response.code)

    def _check_code(self, attempt: Attempt, code_hash: str, code: str) -> Attempt:
        expected = hash_code(self._key, attempt.id, code.strip())
        if hmac.compare_digest(expected, code_hash):
            return attempt.approve()
        # The try was already spent atomically by the repository.
        if attempt.tries_left <= 0:
            return attempt.fail(FailReason.TOO_MANY_TRIES)
        return attempt


class TelegramOtpMethod(_OtpMethod):
    id = "otp_telegram"
    amr = "otp_tg"
    channel = "telegram"

    def available(self, user: UserView) -> bool:
        return user.telegram_id is not None


class EmailOtpMethod(_OtpMethod):
    id = "otp_email"
    amr = "otp_email"
    channel = "email"

    def available(self, user: UserView) -> bool:
        # Staff handles have no School 21 mailbox.
        return bool(user.login) and user.account_type is None


class MethodRegistry:
    def __init__(self, methods: Iterable[AuthMethod]) -> None:
        self._methods = {method.id: method for method in methods}

    def get(self, method_id: str) -> AuthMethod:
        try:
            return self._methods[method_id]
        except KeyError:
            msg = f"unknown auth method {method_id}"
            raise MethodUnavailableError(msg) from None

    def fallbacks(self, policy: FlowPolicy, *, exclude: str) -> list[AuthMethod]:
        return [
            self._methods[method_id]
            for method_id in policy.fallbacks
            if method_id != exclude and method_id in self._methods
        ]
