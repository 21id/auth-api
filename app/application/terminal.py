"""Terminal sign-in: a CLI shows a QR; a verified student approves it in the portal or bot."""

import secrets
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from app.application.qr import LIFETIME, QRRecords, digest, verify_approver
from app.domain.attempt import RequestContext
from app.domain.errors import BindingError, UserNotVerifiedError

if TYPE_CHECKING:
    from app.application.hardware import HardwareRecords
    from app.application.qr import FaceRecords
    from app.domain.attempt import AuditLog
    from app.domain.user import UserRepository, UserView

INTERVAL = 2
NAME = "21id terminal"


def _poll_digest(poll: str) -> str:
    return digest("terminal:" + poll)


@dataclass
class TerminalLogin:
    records: QRRecords
    users: UserRepository
    audit: AuditLog
    hardware: HardwareRecords | None
    public_origin: str
    faces: FaceRecords | None = None

    async def issue(self, origin: RequestContext | None = None) -> dict[str, Any]:
        scan = str(uuid.uuid4())
        poll = secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        await self.records.replace_one(
            {"_id": digest(scan)},
            {
                "_id": digest(scan),
                "purpose": "terminal",
                "scan": digest(scan),
                "browser": _poll_digest(poll),
                "state": "pending",
                "expires_at": now + timedelta(seconds=LIFETIME),
                "name": NAME,
                "domain": urlsplit(self.public_origin).hostname or "",
                "scopes": [],
                "secure": False,
                # Empty when the terminal sent none: approval screens then show it as unknown.
                **asdict(origin or RequestContext()),
            },
            upsert=True,
        )
        return {
            "qr": f"{self.public_origin.rstrip('/')}/auth/scan#{scan}",
            "poll": poll,
            "interval": INTERVAL,
            "expires_in": LIFETIME,
        }

    async def cancel(self, poll: str) -> None:
        await self.records.find_one_and_delete(
            {"browser": _poll_digest(poll), "purpose": "terminal"}
        )

    async def poll(self, poll: str) -> dict[str, str]:
        query = {
            "browser": _poll_digest(poll),
            "purpose": "terminal",
            "expires_at": {"$gt": datetime.now(UTC)},
        }
        record = await self.records.find_one_and_delete(
            {**query, "state": {"$in": ["approved", "denied"]}}
        )
        if not record:
            return {"status": "pending" if await self.records.find_one(query) else "expired"}
        if record["state"] != "approved":
            return {"status": "denied"}
        try:
            user = await self._verified(record)
        except BindingError, UserNotVerifiedError:
            return {"status": "denied"}
        await self.audit.record(
            "login.terminal",
            user_id=user.id,
            ip=record.get("ip") or None,
            user_agent=record.get("device") or None,
        )
        return {"status": "approved", "subject": user.id, "display": user.login}

    async def _verified(self, record: dict[str, Any]) -> UserView:
        user = await self.users.get_by_id(record.get("subject", ""))
        if not user or not user.is_verified:
            raise UserNotVerifiedError
        await verify_approver(record, user, self.hardware, self.faces)
        return user
