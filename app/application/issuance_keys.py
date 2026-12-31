"""Private paid-card issuance operations; secrets never enter audit records."""

import base64
import json
import secrets
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from bson import ObjectId
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.domain.errors import BindingError

if TYPE_CHECKING:
    from pymongo.asynchronous.database import AsyncDatabase

    from app.infrastructure.hardware_cards import VaultCardKeys

_MIN_BACKUP_RSA_BITS = 3072


class IssuanceKeys:
    def __init__(
        self,
        db: AsyncDatabase[dict[str, Any]],
        keys: VaultCardKeys,
        admins: frozenset[str],
    ) -> None:
        self._db = db
        self._keys = keys
        self._admins = admins

    async def _card(
        self,
        card_id: str,
        states: set[str],
        physical_states: set[str],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        card = await self._db["physical_cards"].find_one(
            {
                "_id": ObjectId(card_id),
                "status": {"$in": sorted(physical_states)},
            }
        )
        if not card or not card.get("issuance_order_id"):
            raise BindingError
        order = await self._db["web_card_orders"].find_one(
            {
                "_id": card["issuance_order_id"],
                "owner": card["subject"],
                "application_id": card_id,
                "payment_status": "paid",
                "status": {"$in": sorted(states)},
            }
        )
        if not order:
            raise BindingError
        return card, order

    async def _persist(
        self,
        card_id: str,
        card: dict[str, Any],
        order: dict[str, Any],
        key_ref: str,
    ) -> None:
        current = await self._db["web_card_orders"].find_one(
            {
                "_id": order["_id"],
                "owner": card["subject"],
                "application_id": card_id,
                "payment_status": "paid",
                "status": order["status"],
                "pending_uid": order.get("pending_uid"),
            }
        )
        if not current:
            raise BindingError
        result = await self._db["physical_cards"].update_one(
            {
                "_id": ObjectId(card_id),
                "subject": card["subject"],
                "status": card["status"],
                "issuance_order_id": order["_id"],
            },
            {"$set": {"key_ref": key_ref}},
        )
        if not result.matched_count:
            raise BindingError

    async def _audit(self, action: str, **fields: object) -> None:
        await self._db["audit"].insert_one(
            {
                "event": "issuance_keys." + action,
                "at": datetime.now(UTC),
                **fields,
            }
        )

    def _admin(self, actor: str) -> None:
        if actor not in self._admins:
            raise BindingError

    async def prepare(self, card_id: str) -> str:
        card, order = await self._card(
            card_id,
            {"paid", "bought"},
            {"submitted", "approved", "production"},
        )
        key_ref = await self._keys.prepare(card_id)
        await self._persist(card_id, card, order, key_ref)
        await self._audit("prepare", card_id=card_id)
        return key_ref

    async def bind(self, card_id: str, uid: str) -> str:
        card, order = await self._card(
            card_id,
            {"bought"},
            {"submitted", "approved", "production"},
        )
        if order.get("pending_uid") != uid:
            raise BindingError
        key_ref = await self._keys.bind(card_id, uid)
        await self._persist(card_id, card, order, key_ref)
        await self._audit("bind", card_id=card_id)
        return key_ref

    async def reveal(self, card_id: str, actor: str) -> str:
        self._admin(actor)
        states = {"paid", "bought", "printed", "delivered"}
        physical_states = {"submitted", "approved", "production", "issued", "active"}
        await self._card(card_id, states, physical_states)
        # Audit before returning key material, so an audit failure fails closed.
        await self._audit("reveal", card_id=card_id, actor=actor)
        material = await self._keys.reveal(card_id)
        await self._card(card_id, states, physical_states)
        key = material["key"]
        if not isinstance(key, str):
            raise BindingError
        return key

    async def backup(
        self,
        actor: str,
        public_key_pem: str,
        cursor: str | None,
        limit: int,
    ) -> dict[str, Any]:
        self._admin(actor)
        try:
            public_key = serialization.load_pem_public_key(public_key_pem.encode("ascii"))
        except ValueError, TypeError, UnicodeError:
            raise BindingError from None
        if (
            not isinstance(public_key, rsa.RSAPublicKey)
            or public_key.key_size < _MIN_BACKUP_RSA_BITS
        ):
            raise BindingError
        page = await self._keys.backup(cursor=cursor, limit=limit)
        key = AESGCM.generate_key(bit_length=256)
        nonce = secrets.token_bytes(12)
        ciphertext = AESGCM(key).encrypt(
            nonce,
            json.dumps(page, separators=(",", ":")).encode(),
            None,
        )
        encrypted_key = public_key.encrypt(
            key,
            padding.OAEP(
                mgf=padding.MGF1(hashes.SHA256()),
                algorithm=hashes.SHA256(),
                label=None,
            ),
        )
        cards = page["cards"]
        if not isinstance(cards, list):
            raise BindingError
        await self._audit("backup", actor=actor, count=len(cards))
        return {
            "algorithm": "RSA-OAEP-256+A256GCM",
            "encrypted_key": base64.b64encode(encrypted_key).decode("ascii"),
            "nonce": base64.b64encode(nonce).decode("ascii"),
            "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
            "cursor": page["cursor"],
        }
