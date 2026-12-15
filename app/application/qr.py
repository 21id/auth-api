"""Short-lived, single-use sign-in handoff between browser and student portal."""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol, cast

from app.application.hardware import Factor
from app.application.ports import client_domain
from app.domain.errors import AttemptLockedError, BindingError, UserNotVerifiedError

if TYPE_CHECKING:
    from app.application.hardware import FactorMethod, HardwareRecords
    from app.application.ports import HydraClient
    from app.domain.attempt import AttemptRepository, AuditLog
    from app.domain.user import UserRepository

LIFETIME = 120


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class QRRecords(Protocol):
    async def replace_one(
        self, query: dict[str, Any], record: dict[str, Any], /, *, upsert: bool
    ) -> object: ...
    async def find_one_and_delete(self, query: dict[str, Any], /) -> dict[str, Any] | None: ...
    async def find_one(self, query: dict[str, Any], /) -> dict[str, Any] | None: ...


@dataclass
class QRLogin:
    records: QRRecords
    hydra: HydraClient
    users: UserRepository
    audit: AuditLog
    hardware: HardwareRecords | None = None
    attempts: AttemptRepository | None = None

    async def issue(self, challenge: str, browser: str) -> tuple[str, str] | None:
        login = await self.hydra.get_login(challenge)
        if login.skip or not login.client.id:
            return None
        token = secrets.token_urlsafe(32)
        poll = secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        await self.records.replace_one(
            {"_id": digest(challenge)},
            {
                "_id": digest(challenge),
                "challenge": challenge,
                "scan": digest(token),
                "browser": digest(browser + poll),
                "state": "pending",
                "expires_at": now + timedelta(seconds=LIFETIME),
                "name": login.client.name,
                "domain": client_domain(login.request_url, login.client),
                "scopes": list(login.requested_scope),
                "secure": login.client.security_reviewed,
            },
            upsert=True,
        )
        return token, poll

    async def poll(self, poll: str, browser: str) -> dict[str, str]:
        query = {"browser": digest(browser + poll), "expires_at": {"$gt": datetime.now(UTC)}}
        record = await self.records.find_one_and_delete(
            {**query, "state": {"$in": ["approved", "denied"]}}
        )
        if not record:
            return {"status": "pending" if await self.records.find_one(query) else "expired"}
        if record["state"] == "denied":
            return {"status": "denied"}
        user = await self.users.get_by_id(record["subject"])
        if not user or not user.is_verified:
            raise UserNotVerifiedError
        if self.attempts and await self.attempts.has_locked(record["challenge"]):
            raise AttemptLockedError
        method = record.get("method")
        if method in {"passkey", "id_card"}:
            if not self.hardware or not await self.hardware.active(
                Factor(cast("FactorMethod", method), user.id, record.get("credential_id", ""))
            ):
                raise BindingError
        elif method is not None or user.telegram_id != record["telegram_id"]:
            raise UserNotVerifiedError
        url = await self.hydra.accept_login(
            record["challenge"],
            subject=user.id,
            amr=["qr", method] if method else ["qr"],
            acr="",
            remember=False,
            remember_for=0,
        )
        await self.audit.record("login.qr", user_id=user.id)
        return {"status": "approved", "redirect": url}
