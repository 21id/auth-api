"""Mongo adapters. `user` belongs to the bot and is only read; we own `auth_attempt` and `audit`."""

import hashlib
import logging
from dataclasses import asdict
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import AsyncMongoClient, ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.domain.attempt import Attempt, AttemptStatus, FailReason, RequestContext
from app.domain.user import UserView
from app.infrastructure.security_events import RETENTION_SECONDS, security_event

if TYPE_CHECKING:
    from pymongo.asynchronous.database import AsyncDatabase

logger = logging.getLogger(__name__)

_USER_FIELDS = {
    "nickname": 1,
    "is_verified": 1,
    "telegram_id": 1,
    "name": 1,
    "surname": 1,
    "campus": 1,
    "wave_name": 1,
    "parallel": 1,
    "personal_email": 1,
    "phone_number": 1,
    "language": 1,
    "account_type": 1,
    "deletion_locked_at": 1,
}


def create_client(uri: str) -> AsyncMongoClient[dict[str, Any]]:
    return AsyncMongoClient(uri, tz_aware=True, serverSelectionTimeoutMS=3000)


def user_from_document(doc: dict[str, Any]) -> UserView:
    campus = doc.get("campus")
    return UserView(
        id=str(doc["_id"]),
        login=str(doc.get("nickname", "")),
        is_verified=bool(doc.get("is_verified", False)) and not doc.get("deletion_locked_at"),
        telegram_id=doc.get("telegram_id"),
        name=doc.get("name"),
        surname=doc.get("surname"),
        campus=campus.get("short_name") if isinstance(campus, dict) else None,
        wave=doc.get("wave_name"),
        parallel=doc.get("parallel"),
        personal_email=doc.get("personal_email"),
        phone=doc.get("phone_number"),
        language=doc.get("language"),
        account_type=doc.get("account_type"),
    )


class MongoLoginMemory:
    """When each remembered Hydra session was really signed in."""

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._rows = db["auth_session_time"]

    async def put(self, session: str, auth_time: int) -> None:
        key = hashlib.sha256(session.encode()).hexdigest()
        await self._rows.update_one(
            {"_id": key},
            {"$set": {"auth_time": auth_time, "at": datetime.now(UTC)}},
            upsert=True,
        )

    async def get(self, session: str) -> int | None:
        key = hashlib.sha256(session.encode()).hexdigest()
        row = await self._rows.find_one({"_id": key})
        return row["auth_time"] if row else None


class MongoUserRepository:
    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._users = db["user"]
        self._profiles = db["web_profiles"]

    async def get_by_login(self, login: str) -> UserView | None:
        doc = await self._users.find_one({"nickname": login}, _USER_FIELDS)
        return user_from_document(doc) if doc else None

    async def get_by_id(self, user_id: str) -> UserView | None:
        try:
            oid = ObjectId(user_id)
        except InvalidId:
            return None
        doc = await self._users.find_one({"_id": oid}, _USER_FIELDS)
        if not doc:
            return None
        # What the student edited in the portal wins, as in mini-apps.
        fields = ("name", "surname", "phone_number", "personal_email")
        profile = await self._profiles.find_one({"_id": oid}, list(fields))
        if profile:
            doc.update({k: profile[k] for k in fields if k in profile})
        return user_from_document(doc)


def attempt_to_document(attempt: Attempt) -> dict[str, Any]:
    doc = asdict(attempt)
    doc["_id"] = doc.pop("id")
    doc["status"] = attempt.status.value
    doc["fail_reason"] = attempt.fail_reason.value if attempt.fail_reason else None
    doc["numbers"] = list(attempt.numbers)
    doc["scopes"] = list(attempt.scopes)
    doc["granted_scopes"] = list(attempt.granted_scopes)
    return doc


def attempt_from_document(doc: dict[str, Any]) -> Attempt:
    fail_reason = doc.get("fail_reason")
    return Attempt(
        id=doc["_id"],
        login_challenge=doc["login_challenge"],
        user_id=doc["user_id"],
        method=doc["method"],
        amr=doc["amr"],
        acr=doc["acr"],
        created_at=doc["created_at"],
        expires_at=doc["expires_at"],
        binding_hash=doc["binding_hash"],
        status=AttemptStatus(doc["status"]),
        fail_reason=FailReason(fail_reason) if fail_reason else None,
        previous_id=doc.get("previous_id"),
        number=doc.get("number"),
        numbers=tuple(doc.get("numbers", ())),
        code_hash=doc.get("code_hash"),
        tries_left=doc.get("tries_left", 0),
        delivered=doc.get("delivered", False),
        completed=doc.get("completed", False),
        context=RequestContext(**doc.get("context", {})),
        client_id=doc.get("client_id", ""),
        scopes=tuple(doc.get("scopes", ())),
        consent_mode=doc.get("consent_mode", "none"),
        consent=doc.get("consent"),
        granted_scopes=tuple(doc.get("granted_scopes", ())),
        consent_used=doc.get("consent_used", False),
        decoy=doc.get("decoy", ""),
        redirect_url=doc.get("redirect_url", ""),
    )


class MongoAttemptRepository:
    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._attempts = db["auth_attempt"]
        self._challenges = db["auth_challenge"]

    async def add(self, attempt: Attempt) -> None:
        await self._attempts.insert_one(attempt_to_document(attempt))

    async def get(self, attempt_id: str) -> Attempt | None:
        doc = await self._attempts.find_one({"_id": attempt_id})
        return attempt_from_document(doc) if doc else None

    async def by_challenge(self, login_challenge: str) -> list[Attempt]:
        cursor = self._attempts.find({"login_challenge": login_challenge})
        return [attempt_from_document(doc) async for doc in cursor]

    async def transition(self, attempt: Attempt) -> bool:
        result = await self._attempts.update_one(
            {"_id": attempt.id, "status": AttemptStatus.PENDING.value},
            {
                "$set": {
                    "status": attempt.status.value,
                    "fail_reason": attempt.fail_reason.value if attempt.fail_reason else None,
                    "delivered": attempt.delivered,
                    "consent": attempt.consent,
                    "granted_scopes": list(attempt.granted_scopes),
                }
            },
        )
        return result.matched_count == 1

    async def consume_try(self, attempt_id: str, now: datetime) -> Attempt | None:
        doc = await self._attempts.find_one_and_update(
            {
                "_id": attempt_id,
                "status": AttemptStatus.PENDING.value,
                "tries_left": {"$gt": 0},
                "expires_at": {"$gt": now},
            },
            {"$inc": {"tries_left": -1}},
            return_document=ReturnDocument.AFTER,
        )
        return attempt_from_document(doc) if doc else None

    async def reopen_completion(self, attempt_id: str) -> None:
        await self._attempts.update_one({"_id": attempt_id}, {"$set": {"completed": False}})

    async def set_redirect(self, attempt_id: str, url: str) -> None:
        await self._attempts.update_one({"_id": attempt_id}, {"$set": {"redirect_url": url}})

    async def claim(
        self, login_challenge: str, attempt_id: str, *, now: datetime, until: datetime
    ) -> bool:
        return await self._upsert_challenge(
            login_challenge,
            {"$or": [{"attempt_id": None}, {"until": {"$lte": now}}]},
            {"attempt_id": attempt_id, "until": until},
        )

    async def _upsert_challenge(
        self, login_challenge: str, condition: dict[str, Any], values: dict[str, Any]
    ) -> bool:
        """Update an open challenge matching `condition`, creating it if it does not exist."""
        try:
            await self._challenges.update_one(
                {"_id": login_challenge, "locked": False, "sealed": False, **condition},
                {"$set": values, "$setOnInsert": {"created_at": datetime.now(UTC)}},
                upsert=True,
            )
        except DuplicateKeyError:  # It exists and does not match.
            return False
        return True

    async def release(self, login_challenge: str, attempt_id: str) -> None:
        await self._challenges.update_one(
            {"_id": login_challenge, "attempt_id": attempt_id}, {"$set": {"attempt_id": None}}
        )

    async def lock(self, login_challenge: str) -> None:
        await self._challenges.update_one(
            {"_id": login_challenge},
            {
                "$set": {"locked": True},
                "$setOnInsert": {"sealed": False, "created_at": datetime.now(UTC)},
            },
            upsert=True,
        )

    async def is_locked(self, login_challenge: str) -> bool:
        found = await self._challenges.find_one(
            {"_id": login_challenge, "locked": True}, {"_id": 1}
        )
        return found is not None

    async def seal(self, login_challenge: str, attempt_id: str | None) -> bool:
        if attempt_id is None:
            return await self._upsert_challenge(login_challenge, {}, {"sealed": True})
        result = await self._challenges.update_one(
            {"_id": login_challenge, "attempt_id": attempt_id, "locked": False, "sealed": False},
            {"$set": {"sealed": True}},
        )
        return result.modified_count == 1

    async def unseal(self, login_challenge: str) -> None:
        await self._challenges.update_one({"_id": login_challenge}, {"$set": {"sealed": False}})

    async def mark_completed(self, attempt_id: str) -> bool:
        result = await self._attempts.update_one(
            {"_id": attempt_id, "completed": False}, {"$set": {"completed": True}}
        )
        return result.modified_count == 1

    async def consume_consent(self, attempt_id: str) -> bool:
        result = await self._attempts.update_one(
            {"_id": attempt_id, "consent_used": False}, {"$set": {"consent_used": True}}
        )
        return result.modified_count == 1


class MongoAuditLog:
    """`audit` is this service's history; `security_events` is the trail shared with web and bot."""

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._audit = db["audit"]
        self._security = db["security_events"]

    async def record(self, event: str, **fields: object) -> None:
        at = datetime.now(UTC)
        await self._audit.insert_one({"event": event, "at": at, **fields})
        if shared := security_event(event, at, fields):
            await self._security.insert_one(shared)


async def ensure_indexes(db: AsyncDatabase[dict[str, Any]], retention_seconds: int) -> None:
    await db.auth_portal_bindings.create_index("expires_at", expireAfterSeconds=0)
    await db.auth_hardware_ceremonies.create_index("expires_at", expireAfterSeconds=0)
    await db.auth_passkeys.create_index([("subject", 1), ("revoked_at", 1), ("created_at", -1)])
    records = db["auth_qr"]
    await records.create_index("expires_at", expireAfterSeconds=0)
    await records.create_index("browser", unique=True)
    await db["auth_session_time"].create_index("at", expireAfterSeconds=31 * 86400)
    await records.create_index("scan", unique=True)
    attempts = db["auth_attempt"]
    await attempts.create_index("created_at", expireAfterSeconds=retention_seconds)
    await attempts.create_index("login_challenge")
    await db["auth_challenge"].create_index("created_at", expireAfterSeconds=retention_seconds)
    await db["security_events"].create_index("at", expireAfterSeconds=RETENTION_SECONDS)
    await db["audit"].create_index("at")
    await db["audit"].create_index([("event", 1), ("user_id", 1), ("client_id", 1), ("at", -1)])
