"""Bind student portal verification to the browser that started OAuth sign-in."""

import secrets
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Protocol

from app.application.hardware import Factor
from app.application.login import hash_binding
from app.application.ports import proof_page
from app.domain.attempt import accepting
from app.domain.errors import (
    BindingError,
    MethodUnavailableError,
    NotFoundError,
    UserNotVerifiedError,
)

if TYPE_CHECKING:
    from app.application.hardware import HardwareRecords
    from app.application.ports import HydraClient
    from app.domain.attempt import AttemptRepository, AuditLog
    from app.domain.user import UserRepository

BINDING_LIFETIME = 900
PHOTO_LIFETIME = 300


@dataclass(frozen=True, slots=True)
class PortalHandoff:
    challenge: str
    subject: str
    method: str
    browser: str = ""
    credential_id: str = ""
    # When the portal session behind this handoff was signed in.
    auth_time: int | None = None


class PortalRecords(Protocol):
    async def bind(self, key: str, expires_at: datetime) -> None: ...
    async def bound(self, key: str, now: datetime) -> bool: ...
    async def handoff(self, key: str, now: datetime) -> PortalHandoff | None: ...
    async def consume(self, key: str, now: datetime) -> bool: ...
    async def active_face(self, subject: str, credential_id: str) -> bool: ...
    async def photo(self, key: str, subject: str, expires_at: datetime) -> bool: ...


@dataclass(frozen=True, slots=True)
class PortalLogin:
    records: PortalRecords
    hydra: HydraClient
    users: UserRepository
    audit: AuditLog
    attempts: AttemptRepository | None = None
    remember: bool = False
    remember_for: int = 0
    hardware: HardwareRecords | None = None
    face_enabled: bool = False
    # OAuth clients that act on how old a sign-in is.
    first_party: frozenset[str] = frozenset()

    async def bind(self, challenge: str, browser: str) -> None:
        await self.records.bind(
            hash_binding(browser + challenge),
            datetime.now(UTC) + timedelta(seconds=BINDING_LIFETIME),
        )

    async def complete(self, token: str, browser: str | None) -> str:
        if not browser:
            raise BindingError
        key = hash_binding(token)
        kind = "handoff"
        handoff = await self.records.handoff(key, datetime.now(UTC))
        if not handoff or handoff.method not in {"telegram", "email", "face", "passkey", "id_card"}:
            raise NotFoundError(kind, "")
        binding = hash_binding(browser + handoff.challenge)
        if not await self.records.bound(binding, datetime.now(UTC)):
            raise BindingError
        if handoff.method in {"passkey", "id_card"} and (
            not handoff.browser
            or not secrets.compare_digest(binding, handoff.browser)
            or not self.hardware
            or not await self.hardware.active(
                Factor(handoff.method, handoff.subject, handoff.credential_id)
            )
        ):
            raise BindingError
        if handoff.method == "face" and not self.face_enabled:
            await self._face_denied(handoff.subject)
            raise MethodUnavailableError(handoff.method)
        user = await self.users.get_by_id(handoff.subject)
        if (
            not user
            or not user.is_verified
            or (handoff.method == "telegram" and not user.telegram_id)
        ):
            raise UserNotVerifiedError
        if not await self.records.consume(key, datetime.now(UTC)):
            raise NotFoundError(kind, "")
        if handoff.method == "face" and not await self.records.active_face(
            handoff.subject, handoff.credential_id
        ):
            await self._face_denied(handoff.subject)
            raise BindingError
        # Before the challenge is sealed: Telegram signs in on the same request.
        if handoff.auth_time is None and (
            page := await proof_page(self.hydra, handoff.challenge, self.first_party)
        ):
            return page
        guard = accepting(self.attempts, handoff.challenge) if self.attempts else nullcontext()
        async with guard:
            url = await self.hydra.accept_login(
                handoff.challenge,
                subject=user.id,
                amr=[handoff.method],
                acr="",
                remember=self.remember,
                remember_for=self.remember_for,
                auth_time=handoff.auth_time,
            )
        await self.audit.record("login.portal", user_id=user.id, method=handoff.method)
        return url

    async def _face_denied(self, subject: str) -> None:
        await self.audit.record("login.denied", user_id=subject, method="face")

    async def photo(self, subject: str) -> str:
        token = secrets.token_urlsafe(32)
        expires_at = datetime.now(UTC) + timedelta(seconds=PHOTO_LIFETIME)
        if await self.records.photo(hash_binding(token), subject, expires_at):
            return f"/api/auth-photo/{token}"
        return ""
