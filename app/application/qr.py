"""Short-lived, single-use sign-in handoff between browser and student portal."""

import hashlib
import secrets
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol, cast

from app.application.hardware import Factor
from app.application.ports import client_domain, proof_page
from app.domain.attempt import accepting
from app.domain.errors import BindingError, UserNotVerifiedError

if TYPE_CHECKING:
    from app.application.hardware import FactorMethod, HardwareRecords
    from app.application.ports import HydraClient
    from app.domain.attempt import AttemptRepository, AuditLog, RequestContext
    from app.domain.user import UserRepository, UserView

LIFETIME = 120


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class QRRecords(Protocol):
    async def replace_one(
        self, query: dict[str, Any], record: dict[str, Any], /, *, upsert: bool
    ) -> object: ...
    async def find_one_and_delete(self, query: dict[str, Any], /) -> dict[str, Any] | None: ...
    async def find_one(self, query: dict[str, Any], /) -> dict[str, Any] | None: ...


class FaceRecords(Protocol):
    async def active_face(self, subject: str, credential_id: str) -> bool: ...


async def verify_approver(
    record: dict[str, Any],
    user: UserView,
    hardware: HardwareRecords | None,
    faces: FaceRecords | None,
) -> str | None:
    """Check that the factor of the approving session is still valid; return it.

    None is a Telegram or e-mail session. `faces` is None while Face ID sign-in is off.
    """
    method = record.get("method")
    credential = record.get("credential_id", "")
    if method in {"passkey", "id_card"}:
        if not hardware or not await hardware.active(
            Factor(cast("FactorMethod", method), user.id, credential)
        ):
            raise BindingError
    elif method == "face":
        if not faces or not await faces.active_face(user.id, credential):
            raise BindingError
    elif method is not None or user.telegram_id != record.get("telegram_id"):
        raise UserNotVerifiedError
    return method


@dataclass
class QRLogin:
    records: QRRecords
    hydra: HydraClient
    users: UserRepository
    audit: AuditLog
    hardware: HardwareRecords | None = None
    attempts: AttemptRepository | None = None
    faces: FaceRecords | None = None
    first_party: frozenset[str] = frozenset()

    async def issue(
        self, challenge: str, browser: str, context: RequestContext
    ) -> tuple[str, str] | None:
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
                # Shown on the approving phone, to spot a code relayed from somewhere else.
                **asdict(context),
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
            await self.audit.record("qr.denied", method="qr")
            return {"status": "denied"}
        user = await self.users.get_by_id(record["subject"])
        if not user or not user.is_verified:
            raise UserNotVerifiedError
        method = await verify_approver(record, user, self.hardware, self.faces)
        # An approval from a phone says nothing about when the student signed in there.
        if page := await proof_page(self.hydra, record["challenge"], self.first_party):
            return {"status": "approved", "redirect": page}
        guard = accepting(self.attempts, record["challenge"]) if self.attempts else nullcontext()
        async with guard:
            url = await self.hydra.accept_login(
                record["challenge"],
                subject=user.id,
                amr=["qr", method] if method else ["qr"],
                acr="",
                remember=False,
                remember_for=0,
                context={"credential": f"{method}:{record.get('credential_id', '')}"}
                if method
                else None,
            )
        await self.audit.record("login.qr", user_id=user.id)
        return {"status": "approved", "redirect": url}
