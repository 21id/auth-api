import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Protocol

from app.application.login import hash_binding
from app.domain.errors import (
    AttemptStateError,
    BindingError,
    MethodUnavailableError,
    UserNotVerifiedError,
)

if TYPE_CHECKING:
    from app.application.ports import HydraClient
    from app.domain.attempt import AuditLog
    from app.domain.user import UserRepository, UserView

PasskeyOperation = Literal["register", "login"]
FactorMethod = Literal["passkey", "id_card"]
CEREMONY_TTL = 120
PROOF_TTL = 60
READER_TTL = 30
MAX_PASSKEYS = 20


def now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class Factor:
    method: FactorMethod
    subject: str
    id: str


@dataclass(frozen=True, slots=True)
class Passkey:
    id: str
    subject: str
    public_key: bytes
    counter: int


@dataclass(frozen=True, slots=True)
class Card:
    id: str
    subject: str
    uid: str
    key_ref: str = ""


class HardwareRecords(Protocol):
    async def create(self, key: str, record: dict[str, Any]) -> None: ...
    async def get(self, key: str, **fields: object) -> dict[str, Any] | None: ...
    async def take(self, key: str, **fields: object) -> dict[str, Any] | None: ...
    async def advance(
        self, key: str, fields: dict[str, object], **expected: object
    ) -> dict[str, Any] | None: ...
    async def passkeys(self, subject: str) -> list[Passkey]: ...
    async def get_passkey(self, id_: str) -> Passkey | None: ...
    async def add_passkey(self, key: Passkey, label: str) -> bool: ...
    async def use_passkey(self, key: Passkey, counter: int) -> bool: ...
    async def revoke_passkey(self, subject: str, id_: str) -> bool: ...
    async def devices(self, subject: str) -> list[dict[str, Any]]: ...
    async def history(self, subject: str) -> list[dict[str, Any]]: ...
    async def production_card(self, card: Card) -> bool: ...
    async def set_card_key(self, card: Card, ref: str) -> bool: ...
    async def active_card(self, uid: str) -> Card | None: ...
    async def active(self, factor: Factor) -> bool: ...
    async def approve_qr(self, scan: str, factor: Factor) -> bool: ...
    async def revoke_factors(self, subject: str) -> tuple[int, int]: ...


class WebAuthn(Protocol):
    def options(
        self, operation: PasskeyOperation, subject: str | None, keys: list[Passkey], name: str
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """`name` labels a new passkey in the device's list of accounts."""
        ...

    def register(
        self, state: dict[str, Any], subject: str, credential: dict[str, Any]
    ) -> Passkey: ...
    def credential_id(self, credential: dict[str, Any]) -> str: ...
    def authenticate(
        self, state: dict[str, Any], key: Passkey, credential: dict[str, Any]
    ) -> int: ...


class CardKeys(Protocol):
    async def create(self, card: Card) -> str: ...
    async def get(self, card: Card) -> bytes: ...


class CardAuthentication(Protocol):
    def challenge(self, key: bytes, challenge: str) -> tuple[str, bytes, bytes]: ...
    def verify(self, key: bytes, random: bytes, iv: bytes, response: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class Hardware:
    records: HardwareRecords
    users: UserRepository
    audit: AuditLog
    hydra: HydraClient
    webauthn: WebAuthn
    card_keys: CardKeys | None = None
    card_auth: CardAuthentication | None = None

    async def verified(self, subject: str) -> UserView:
        user = await self.users.get_by_id(subject)
        if not user or not user.is_verified:
            raise UserNotVerifiedError
        return user

    async def issue(self, lifetime: int, **record: object) -> str:
        token = secrets.token_urlsafe(32)
        await self.records.create(
            hash_binding(token), {**record, "expires_at": now() + timedelta(seconds=lifetime)}
        )
        return token

    async def options(
        self, operation: PasskeyOperation, subject: str | None, binding: str
    ) -> dict[str, Any]:
        if operation == "register" and not subject:
            raise BindingError
        name = (await self.verified(subject)).login if subject else ""
        keys = await self.records.passkeys(subject) if subject else []
        if operation == "register" and len(keys) >= MAX_PASSKEYS:
            raise AttemptStateError
        if operation == "login" and subject and not keys:
            raise MethodUnavailableError
        options, state = self.webauthn.options(operation, subject, keys, name)
        token = await self.issue(
            CEREMONY_TTL,
            kind=operation,
            subject=subject,
            binding=hash_binding(binding),
            state=state,
        )
        return {"ceremony": token, **options}

    async def passkey_finish(
        self,
        operation: PasskeyOperation,
        ceremony: str,
        binding: str,
        credential: dict[str, Any],
        *,
        subject: str | None = None,
        label: str = "",
    ) -> dict[str, str]:
        expected: dict[str, object] = {"kind": operation, "binding": hash_binding(binding)}
        if operation == "register":
            if not subject or not label:
                raise BindingError
            expected["subject"] = subject
        record = await self.records.take(hash_binding(ceremony), **expected)
        if not record or (subject is not None and record["subject"] != subject):
            raise BindingError
        if operation == "register" and subject:
            await self.verified(subject)
            key = self.webauthn.register(record["state"], subject, credential)
            if not await self.records.add_passkey(key, label):
                raise AttemptStateError
            await self.audit.record("hardware.passkey.register", user_id=subject, factor_id=key.id)
            return {"subject": subject, "id": key.id}
        key = await self.records.get_passkey(self.webauthn.credential_id(credential))
        if not key or (record["subject"] is not None and record["subject"] != key.subject):
            raise BindingError
        await self.verified(key.subject)
        counter = self.webauthn.authenticate(record["state"], key, credential)
        if not await self.records.use_passkey(key, counter):
            raise BindingError
        await self.audit.record("hardware.passkey.use", user_id=key.subject, factor_id=key.id)
        return await self.proof(Factor("passkey", key.subject, key.id), binding)

    async def proof(self, factor: Factor, binding: str) -> dict[str, str]:
        if not await self.records.active(factor):
            raise BindingError
        token = await self.issue(
            PROOF_TTL,
            kind="proof",
            binding=hash_binding(binding),
            method=factor.method,
            subject=factor.subject,
            factor_id=factor.id,
        )
        return {"subject": factor.subject, "id": factor.id, "proof": token}

    async def consume(self, token: str, binding: str) -> Factor:
        record = await self.records.take(
            hash_binding(token), kind="proof", binding=hash_binding(binding)
        )
        if not record:
            raise BindingError
        factor = Factor(record["method"], record["subject"], record["factor_id"])
        await self.verified(factor.subject)
        if not await self.records.active(factor):
            raise BindingError
        if factor.method == "id_card":
            await self.audit.record(
                "hardware.card.use", user_id=factor.subject, factor_id=factor.id
            )
        return factor

    async def devices(self, subject: str) -> dict[str, list[dict[str, Any]]]:
        await self.verified(subject)
        return {
            "devices": await self.records.devices(subject),
            "history": await self.records.history(subject),
        }

    async def revoke(self, subject: str, id_: str) -> None:
        await self.verified(subject)
        # First, so that a failure can be retried: apps opened with the passkey end with it.
        await self.hydra.end_logins(subject)
        if not await self.records.revoke_passkey(subject, id_):
            raise AttemptStateError
        await self.audit.record("hardware.passkey.revoke", user_id=subject, factor_id=id_)

    async def approve_qr(self, scan: str, binding: str, proof: str) -> None:
        factor = await self.consume(proof, binding)
        if not await self.records.approve_qr(hash_binding(scan), factor):
            raise AttemptStateError
        await self.audit.record("qr.approved", user_id=factor.subject, method=factor.method)

    async def revoke_all(self, subject: str) -> dict[str, int]:
        """Account recovery: works for unverified students too, and may be repeated."""
        await self.hydra.end_logins(subject)
        passkeys, cards = await self.records.revoke_factors(subject)
        await self.audit.record(
            "hardware.factors.revoke", user_id=subject, passkeys=passkeys, cards=cards
        )
        return {"passkeys": passkeys, "cards": cards}

    async def provision(self, card: Card) -> None:
        if self.card_keys is None:
            raise MethodUnavailableError
        await self.verified(card.subject)
        if not await self.records.production_card(card):
            raise AttemptStateError
        key_ref = await self.card_keys.create(card)
        if not await self.records.set_card_key(card, key_ref):
            raise AttemptStateError
        await self.audit.record("hardware.card.provision", user_id=card.subject, factor_id=card.id)

    async def card_options(self, subject: str | None, binding: str) -> dict[str, str | int]:
        if self.card_keys is None or self.card_auth is None:
            raise MethodUnavailableError
        if subject:
            await self.verified(subject)
        token = await self.issue(
            CEREMONY_TTL,
            kind="card",
            state="pending",
            subject=subject,
            binding=hash_binding(binding),
        )
        return {"ceremony": token, "expires_in": CEREMONY_TTL}

    async def card_start(self, ceremony: str, uid: str, challenge: str) -> dict[str, str]:
        if self.card_keys is None or self.card_auth is None:
            raise MethodUnavailableError
        key = hash_binding(ceremony)
        record = await self.records.get(key, kind="card", state="pending")
        if not record:
            raise BindingError
        card = await self.records.active_card(uid)
        if not card or (record["subject"] and record["subject"] != card.subject):
            raise BindingError
        await self.verified(card.subject)
        expires = min(record["expires_at"], now() + timedelta(seconds=READER_TTL))
        if not await self.records.advance(
            key, {"state": "reading", "expires_at": expires}, kind="card", state="pending"
        ):
            raise BindingError
        command, random, iv = self.card_auth.challenge(await self.card_keys.get(card), challenge)
        exchange = await self.issue(
            READER_TTL,
            kind="reader",
            card_id=card.id,
            subject=card.subject,
            uid=uid,
            ceremony=key,
            random=random,
            iv=iv,
        )
        return {"command": command, "exchange": exchange}

    async def card_finish(self, exchange: str, response: str) -> None:
        if self.card_keys is None or self.card_auth is None:
            raise MethodUnavailableError
        record = await self.records.take(hash_binding(exchange), kind="reader")
        if not record:
            raise BindingError
        card = await self.records.active_card(record["uid"])
        if not card or (card.id, card.subject) != (record["card_id"], record["subject"]):
            raise BindingError
        if not self.card_auth.verify(
            await self.card_keys.get(card), record["random"], record["iv"], response
        ):
            raise BindingError
        if not await self.records.advance(
            record["ceremony"],
            {"state": "approved", "subject": card.subject, "card_id": card.id},
            kind="card",
            state="reading",
        ):
            raise BindingError

    async def card_poll(self, ceremony: str, binding: str) -> dict[str, str]:
        expected = {"kind": "card", "binding": hash_binding(binding)}
        key = hash_binding(ceremony)
        record = await self.records.take(key, state="approved", **expected)
        if record:
            await self.verified(record["subject"])
            factor = Factor("id_card", record["subject"], record["card_id"])
            return {"status": "approved", **await self.proof(factor, binding)}
        return {"status": "pending" if await self.records.get(key, **expected) else "expired"}

    async def cancel_card(self, ceremony: str, binding: str) -> None:
        await self.records.take(hash_binding(ceremony), kind="card", binding=hash_binding(binding))
