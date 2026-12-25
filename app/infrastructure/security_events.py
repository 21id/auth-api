"""Map auth-api audit events onto the shared `security_events` collection."""

from typing import TYPE_CHECKING, Any
from uuid import uuid4

from bson import ObjectId

from app.logging import actor_var, client_var, request_id_var

if TYPE_CHECKING:
    from datetime import datetime

RETENTION_SECONDS = 365 * 86_400

# audit event -> (action, outcome). Events not listed here stay in `audit` only.
_EVENTS: dict[str, tuple[str, str]] = {
    "login.completed": ("auth.signin", "ok"),
    "login.portal": ("auth.signin", "ok"),
    "login.qr": ("auth.signin", "ok"),
    "login.terminal": ("auth.signin", "ok"),
    "login.denied": ("auth.signin", "denied"),
    "attempt.failed": ("auth.signin", "failed"),
    "attempt.locked": ("auth.signin", "denied"),
    "consent.granted": ("oauth.consent.grant", "ok"),
    "consent.rejected": ("oauth.consent.deny", "denied"),
    "qr.approved": ("auth.qr.approve", "ok"),
    "qr.denied": ("auth.qr.approve", "denied"),
    "device.code_confirmed": ("auth.device.confirm", "ok"),
    "hardware.passkey.register": ("auth.passkey.register", "ok"),
    "hardware.passkey.use": ("auth.passkey.use", "ok"),
    "hardware.passkey.revoke": ("auth.passkey.revoke", "ok"),
    "hardware.factors.revoke": ("auth.factors.revoke", "ok"),
    "hardware.card.use": ("auth.card.use", "ok"),
    "hardware.card.provision": ("auth.card.provision", "ok"),
}
# Done by an admin to a student: without a forwarded actor, nobody is named.
_ADMIN_EVENTS = {"hardware.factors.revoke", "hardware.card.provision"}
_METHODS = {"login.qr": "qr", "login.terminal": "terminal"}
# Only these fields may reach `meta`: never tokens, codes or contact values.
_META = ("client_id", "client_name", "scopes", "reason", "skipped", "via", "passkeys", "cards")


def _object_id(value: object) -> ObjectId | None:
    return ObjectId(value) if isinstance(value, str) and ObjectId.is_valid(value) else None


def security_event(event: str, at: datetime, fields: dict[str, object]) -> dict[str, Any] | None:
    # "Deny" in Telegram rejects the whole request, not only the sign-in.
    denied = event == "attempt.locked" and fields.get("reason") == "denied"
    mapped = _EVENTS.get("consent.rejected" if denied else event)
    if mapped is None:
        return None
    subject = _object_id(fields.get("user_id"))
    actor = _object_id(actor_var.get()) or (None if event in _ADMIN_EVENTS else subject)
    # Events recorded outside the student's own request carry the source themselves.
    ip, user_agent = (
        (fields["ip"], fields.get("user_agent")) if "ip" in fields else client_var.get()
    )
    action, outcome = mapped
    return {
        "_id": str(uuid4()),
        "at": at,
        "actor_id": actor,
        "subject_id": subject,
        "action": action,
        "outcome": outcome,
        "service": "auth",
        "method": fields.get("method") or _METHODS.get(event),
        "ip": ip,
        "user_agent": str(user_agent)[:300] if user_agent else None,
        "device_id": None,
        "request_id": request_id_var.get(),
        "meta": {key: fields[key] for key in _META if fields.get(key) is not None},
    }
