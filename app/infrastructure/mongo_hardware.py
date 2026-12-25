from typing import TYPE_CHECKING, Any

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.application.hardware import MAX_PASSKEYS, Card, Passkey, now

if TYPE_CHECKING:
    from pymongo.asynchronous.database import AsyncDatabase

    from app.application.hardware import Factor

_CARD = {"card_type": "21ID Original", "technology": "MIFARE Ultralight C"}
_ACTIVE = {**_CARD, "status": "active", "key_ref": {"$type": "string", "$ne": ""}}
_PASSKEY = {"revoked_at": None}


def _passkey(row: dict[str, Any]) -> Passkey:
    return Passkey(row["_id"], row["subject"], row["public_key"], row["counter"])


class MongoHardwareRecords:
    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._ceremonies = db.auth_hardware_ceremonies
        self._passkeys = db.auth_passkeys
        self._cards = db.physical_cards
        self._qr = db.auth_qr
        self._audit = db.audit

    async def create(self, key: str, record: dict[str, Any]) -> None:
        await self._ceremonies.insert_one({"_id": key, **record})

    @staticmethod
    def _query(key: str, fields: dict[str, object]) -> dict[str, object]:
        return {"_id": key, "expires_at": {"$gt": now()}, **fields}

    async def get(self, key: str, **fields: object) -> dict[str, Any] | None:
        return await self._ceremonies.find_one(self._query(key, fields))

    async def take(self, key: str, **fields: object) -> dict[str, Any] | None:
        return await self._ceremonies.find_one_and_delete(self._query(key, fields))

    async def advance(
        self, key: str, fields: dict[str, object], **expected: object
    ) -> dict[str, Any] | None:
        return await self._ceremonies.find_one_and_update(
            self._query(key, expected), {"$set": fields}, return_document=ReturnDocument.AFTER
        )

    async def passkeys(self, subject: str) -> list[Passkey]:
        cursor = self._passkeys.find({**_PASSKEY, "subject": subject}).limit(MAX_PASSKEYS)
        return [_passkey(row) async for row in cursor]

    async def get_passkey(self, id_: str) -> Passkey | None:
        row = await self._passkeys.find_one({"_id": id_, **_PASSKEY})
        return _passkey(row) if row else None

    async def add_passkey(self, key: Passkey, label: str) -> bool:
        try:
            await self._passkeys.insert_one(
                {
                    "_id": key.id,
                    "subject": key.subject,
                    "public_key": key.public_key,
                    "counter": key.counter,
                    "label": label,
                    "created_at": now(),
                    "last_used_at": None,
                    "revoked_at": None,
                }
            )
        except DuplicateKeyError:
            return False
        return True

    async def use_passkey(self, key: Passkey, counter: int) -> bool:
        result = await self._passkeys.update_one(
            {"_id": key.id, "subject": key.subject, "counter": key.counter, **_PASSKEY},
            {"$set": {"counter": counter, "last_used_at": now()}},
        )
        return result.matched_count == 1

    async def revoke_passkey(self, subject: str, id_: str) -> bool:
        result = await self._passkeys.update_one(
            {"_id": id_, "subject": subject, **_PASSKEY}, {"$set": {"revoked_at": now()}}
        )
        return result.modified_count == 1

    async def revoke_factors(self, subject: str) -> tuple[int, int]:
        passkeys = await self._passkeys.update_many(
            {"subject": subject, **_PASSKEY}, {"$set": {"revoked_at": now()}}
        )
        if not ObjectId.is_valid(subject):
            return passkeys.modified_count, 0
        # Without a key reference a card can no longer sign in; its issuance history stays.
        cards = await self._cards.update_many(
            {**_ACTIVE, "subject": ObjectId(subject)}, {"$set": {"key_ref": ""}}
        )
        return passkeys.modified_count, cards.modified_count

    async def devices(self, subject: str) -> list[dict[str, Any]]:
        cursor = (
            self._passkeys.find(
                {"subject": subject},
                {"label": 1, "created_at": 1, "last_used_at": 1, "revoked_at": 1},
            )
            .sort([("revoked_at", 1), ("created_at", -1)])
            .limit(50)
        )
        return [{"id": row.pop("_id"), **row} async for row in cursor]

    async def history(self, subject: str) -> list[dict[str, Any]]:
        cursor = (
            self._audit.find(
                {
                    "user_id": subject,
                    "event": {
                        "$in": [
                            "hardware.passkey.register",
                            "hardware.passkey.revoke",
                            "hardware.passkey.use",
                        ]
                    },
                },
                {"_id": 0, "event": 1, "at": 1, "factor_id": 1},
            )
            .sort("at", -1)
            .limit(50)
        )
        return [row async for row in cursor]

    @staticmethod
    def _production(card: Card) -> dict[str, Any]:
        return {
            **_CARD,
            "_id": ObjectId(card.id),
            "subject": ObjectId(card.subject),
            "uid": card.uid,
            "status": "production",
        }

    async def production_card(self, card: Card) -> bool:
        return await self._cards.find_one(self._production(card), {"_id": 1}) is not None

    async def set_card_key(self, card: Card, ref: str) -> bool:
        result = await self._cards.update_one(
            {**self._production(card), "key_ref": {"$in": ["", None, ref]}},
            {"$set": {"key_ref": ref}},
        )
        return result.matched_count == 1

    async def active_card(self, uid: str) -> Card | None:
        row = await self._cards.find_one({**_ACTIVE, "uid": uid})
        if not row:
            return None
        return Card(str(row["_id"]), str(row["subject"]), row["uid"], row["key_ref"])

    async def active(self, factor: Factor) -> bool:
        if factor.method == "passkey":
            return (
                await self._passkeys.find_one(
                    {"_id": factor.id, "subject": factor.subject, **_PASSKEY}, {"_id": 1}
                )
                is not None
            )
        if (
            factor.method == "id_card"
            and ObjectId.is_valid(factor.id)
            and ObjectId.is_valid(factor.subject)
        ):
            return (
                await self._cards.find_one(
                    {**_ACTIVE, "_id": ObjectId(factor.id), "subject": ObjectId(factor.subject)},
                    {"_id": 1},
                )
                is not None
            )
        return False

    async def approve_qr(self, scan: str, factor: Factor) -> bool:
        result = await self._qr.update_one(
            {"scan": scan, "state": "pending", "expires_at": {"$gt": now()}},
            {
                "$set": {
                    "state": "approved",
                    "subject": factor.subject,
                    "method": factor.method,
                    "credential_id": factor.id,
                }
            },
        )
        return result.modified_count == 1
