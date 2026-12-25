"""Shared portal verification, profile photo and sandbox allowlist records."""

from typing import TYPE_CHECKING, Any

from bson import ObjectId

from app.application.portal import PortalHandoff

if TYPE_CHECKING:
    from datetime import datetime

    from pymongo.asynchronous.database import AsyncDatabase

MAX_GENERATION_DIGITS = 19


class MongoPortalRecords:
    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._db = db

    async def bind(self, key: str, expires_at: datetime) -> None:
        await self._db.auth_portal_bindings.update_one(
            {"_id": key}, {"$set": {"expires_at": expires_at}}, upsert=True
        )

    async def bound(self, key: str, now: datetime) -> bool:
        return (
            await self._db.auth_portal_bindings.find_one({"_id": key, "expires_at": {"$gt": now}})
            is not None
        )

    async def handoff(self, key: str, now: datetime) -> PortalHandoff | None:
        doc = await self._db.web_handoffs.find_one({"_id": key, "expires_at": {"$gt": now}})
        if doc:
            return PortalHandoff(
                doc["challenge"],
                str(doc["subject"]),
                doc["method"],
                doc.get("browser", ""),
                doc.get("credential_id", ""),
                int(doc["auth_time"].timestamp()) if doc.get("auth_time") else None,
            )
        return None

    async def consume(self, key: str, now: datetime) -> bool:
        result = await self._db.web_handoffs.delete_one({"_id": key, "expires_at": {"$gt": now}})
        return result.deleted_count == 1

    async def active_face(self, subject: str, credential_id: str) -> bool:
        if (
            not ObjectId.is_valid(subject)
            or len(credential_id) > MAX_GENERATION_DIGITS
            or not credential_id.isascii()
            or not credential_id.isdecimal()
        ):
            return False
        generation = int(credential_id)
        if not 0 < generation < 2**63:
            return False
        return (
            await self._db.web_profiles.find_one(
                {
                    "_id": ObjectId(subject),
                    "face_generation": generation,
                    "face_reference": {"$exists": True},
                },
                {"_id": 1},
            )
            is not None
        )

    async def photo(self, key: str, subject: str, expires_at: datetime) -> bool:
        oid = ObjectId(subject)
        profile = await self._db.web_profiles.find_one({"_id": oid}, {"photo": 1})
        if not profile or not profile.get("photo"):
            return False
        await self._db.web_auth_photos.insert_one(
            {"_id": key, "subject": oid, "expires_at": expires_at}
        )
        return True

    async def permits(self, app_id: str, client_id: str, subject: str) -> bool:
        if not app_id or not ObjectId.is_valid(subject):
            return False
        oid = ObjectId(subject)
        app = await self._db.web_apps.find_one(
            {"_id": app_id, "test_client_id": client_id, "test_enabled": True}, {"owner": 1}
        )
        if not app:
            return False
        if app["owner"] == oid:
            return True
        invite = await self._db.web_test_invites.find_one(
            {"app_id": app_id, "subject": oid, "status": "accepted"}, {"_id": 1}
        )
        return invite is not None
