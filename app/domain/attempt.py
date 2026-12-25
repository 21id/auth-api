from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

from app.domain.errors import AttemptLockedError, AttemptStateError

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from datetime import datetime


class AttemptStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    FAILED = "failed"
    LOCKED = "locked"
    EXPIRED = "expired"


class FailReason(StrEnum):
    WRONG_NUMBER = "wrong_number"
    NOT_ME = "not_me"
    TIMEOUT = "timeout"
    TOO_MANY_TRIES = "too_many_tries"
    # "Don't allow" in Telegram.
    DENIED = "denied"


@dataclass(frozen=True, slots=True)
class RequestContext:
    """Where a sign-in was asked from, shown to the student before they approve it."""

    ip: str = ""
    device: str = ""
    city: str | None = None
    country: str | None = None


@dataclass(frozen=True, slots=True)
class Attempt:
    """One authentication attempt with one method for one Hydra login challenge."""

    id: str
    login_challenge: str
    user_id: str
    method: str
    amr: str
    acr: str
    created_at: datetime
    expires_at: datetime
    binding_hash: str
    status: AttemptStatus = AttemptStatus.PENDING
    fail_reason: FailReason | None = None
    previous_id: str | None = None
    number: int | None = None
    numbers: tuple[int, ...] = field(default=())
    code_hash: str | None = None
    tries_left: int = 0
    delivered: bool = False
    completed: bool = False
    context: RequestContext = RequestContext()
    client_id: str = ""
    scopes: tuple[str, ...] = ()
    # "chat": the bot may collect consent with the number; "page": only the consent page can.
    consent_mode: str = "none"
    # The student's answer in Telegram ("granted", "denied", "page"), if any.
    consent: str | None = None
    granted_scopes: tuple[str, ...] = ()
    consent_used: bool = False
    # Nickname of a stand-in attempt for an unknown or unverified one: never sent or approved.
    decoy: str = ""
    # Where Hydra sends the browser after the login request was rejected.
    redirect_url: str = ""

    @property
    def is_open(self) -> bool:
        return self.status is AttemptStatus.PENDING

    def expire_if_due(self, now: datetime) -> Attempt:
        if self.is_open and now >= self.expires_at:
            return replace(self, status=AttemptStatus.EXPIRED, fail_reason=FailReason.TIMEOUT)
        return self

    def fail(self, reason: FailReason) -> Attempt:
        return replace(self, status=AttemptStatus.FAILED, fail_reason=reason)

    def lock(self) -> Attempt:
        return replace(self, status=AttemptStatus.LOCKED, fail_reason=FailReason.NOT_ME)

    def deny(self) -> Attempt:
        """End the whole login request: nothing may approve this challenge any more."""
        return replace(
            self, status=AttemptStatus.LOCKED, fail_reason=FailReason.DENIED, consent="denied"
        )

    def approve(self) -> Attempt:
        return replace(self, status=AttemptStatus.APPROVED, fail_reason=None)


class AttemptRepository(Protocol):
    async def add(self, attempt: Attempt) -> None: ...

    async def get(self, attempt_id: str) -> Attempt | None: ...

    async def by_challenge(self, login_challenge: str) -> list[Attempt]: ...

    async def transition(self, attempt: Attempt) -> bool:
        """Compare-and-set: store status, outcome and chat consent only if still pending.

        False means another writer got there first; re-read instead of overwriting.
        """
        ...

    async def consume_try(self, attempt_id: str, now: datetime) -> Attempt | None:
        """Atomically spend one OTP try of a pending, unexpired attempt; return it after."""
        ...

    async def reopen_completion(self, attempt_id: str) -> None:
        """Undo mark_completed after Hydra failed to accept the login."""
        ...

    async def set_redirect(self, attempt_id: str, url: str) -> None: ...

    async def claim(
        self, login_challenge: str, attempt_id: str, *, now: datetime, until: datetime
    ) -> bool:
        """Atomically take the challenge's only attempt slot.

        False while another attempt holds it (pending or approved and unexpired), and for good
        once the challenge is locked or sealed.
        """
        ...

    async def release(self, login_challenge: str, attempt_id: str) -> None:
        """Free the slot of a failed or expired attempt."""
        ...

    async def lock(self, login_challenge: str) -> None:
        """Record "not me" or "Don't allow": nothing may sign in for this challenge any more."""
        ...

    async def is_locked(self, login_challenge: str) -> bool: ...

    async def seal(self, login_challenge: str, attempt_id: str | None) -> bool:
        """Atomically reserve the one Hydra login accept; False if locked or already reserved.

        With an attempt id, that attempt must also still hold the slot.
        """
        ...

    async def unseal(self, login_challenge: str) -> None:
        """Undo seal after Hydra failed to accept the login."""
        ...

    async def mark_completed(self, attempt_id: str) -> bool:
        """Atomically set completed; False if it was already completed."""
        ...

    async def consume_consent(self, attempt_id: str) -> bool:
        """Atomically spend the chat consent answer; False if it was already used."""
        ...


class AuditLog(Protocol):
    async def record(self, event: str, **fields: object) -> None:
        """Append an audit entry; never include secrets or codes."""
        ...


@asynccontextmanager
async def accepting(
    attempts: AttemptRepository, login_challenge: str, attempt_id: str | None = None
) -> AsyncGenerator[None]:
    """Serialize a Hydra login accept against a denial of the same challenge.

    Hydra itself still accepts a login it was told to reject, so this is the only guard.
    """
    if not await attempts.seal(login_challenge, attempt_id):
        if await attempts.is_locked(login_challenge):
            raise AttemptLockedError
        raise AttemptStateError
    try:
        yield
    except BaseException:
        await attempts.unseal(login_challenge)
        raise
