"""Limiter, repositories and the stream consumer against real Redis and Mongo.

Needs throwaway servers: TEST_REDIS_URL and TEST_MONGO_URL (CI starts both).
"""

import asyncio
import json
import os
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from bson import ObjectId
from pymongo.asynchronous.database import AsyncDatabase
from redis.asyncio import Redis

from app.application.hardware import Card, Factor, Passkey
from app.application.ports import DeviceRequest
from app.config import Settings
from app.domain import signing
from app.domain.attempt import Attempt, AttemptStatus, FailReason, RequestContext
from app.domain.errors import AttemptLockedError, RateLimitedError, UpstreamError
from app.domain.methods import OutboundRequest
from app.infrastructure.mongo import (
    MongoAttemptRepository,
    MongoAuditLog,
    MongoUserRepository,
    create_client,
    ensure_indexes,
)
from app.infrastructure.mongo_hardware import MongoHardwareRecords
from app.infrastructure.mongo_portal import MongoPortalRecords
from app.infrastructure.mongo_scopes import MongoAppActions
from app.infrastructure.redis_channel import RedisRequestPublisher, ResultsConsumer
from app.infrastructure.redis_device import RedisDeviceRequests
from app.infrastructure.redis_limiter import RedisAttemptLimiter
from app.main import create_app

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

REDIS_URL = os.environ.get("TEST_REDIS_URL", "")
MONGO_URL = os.environ.get("TEST_MONGO_URL", "")
type Db = AsyncDatabase[dict[str, Any]]
pytestmark = pytest.mark.skipif(
    not (REDIS_URL and MONGO_URL), reason="TEST_REDIS_URL and TEST_MONGO_URL are not set"
)

LIMITS = replace(
    Settings(environment="test").rate_limits,
    user_starts=3,
    target_starts=2,
    otp_failure_budget=2,
    not_me_cooldown_seconds=100,
    not_me_cooldown_max_seconds=300,
)


@pytest.fixture
async def redis() -> AsyncIterator[Redis]:
    client = Redis.from_url(REDIS_URL, decode_responses=True)
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


@pytest.fixture
async def db() -> AsyncIterator[Db]:
    client = create_client(MONGO_URL)
    name = f"test_{uuid.uuid4().hex[:12]}"
    yield client[name]
    await client.drop_database(name)
    await client.close()


@pytest.fixture
def limiter(redis: Redis) -> RedisAttemptLimiter:
    return RedisAttemptLimiter(redis, LIMITS)


async def test_one_open_attempt_per_user_and_source(redis: Redis) -> None:
    limiter = RedisAttemptLimiter(redis, replace(LIMITS, user_starts=10, target_starts=10))
    await limiter.begin("u", "a1", ttl=60, source="1.1.1.1")
    with pytest.raises(RateLimitedError):
        await limiter.begin("u", "a2", ttl=60, source="1.1.1.1")
    await limiter.release("u", "someone-else", source="1.1.1.1")
    with pytest.raises(RateLimitedError):
        await limiter.begin("u", "a2", ttl=60, source="1.1.1.1")
    await limiter.release("u", "a1", source="1.1.1.1")
    await limiter.begin("u", "a2", ttl=60, source="1.1.1.1")


async def test_start_budget_runs_out(limiter: RedisAttemptLimiter) -> None:
    await limiter.trust("u", "s")
    for n in range(LIMITS.user_starts):
        await limiter.begin("u", f"a{n}", ttl=60, source="s")
        await limiter.release("u", f"a{n}", source="s")
    with pytest.raises(RateLimitedError):
        await limiter.begin("u", "more", ttl=60, source="s")


async def test_unknown_sources_share_the_target_budget_but_a_known_one_does_not(
    limiter: RedisAttemptLimiter,
) -> None:
    for source in ("a", "b"):
        await limiter.begin("u", source, ttl=60, source=source)
    with pytest.raises(RateLimitedError):
        await limiter.begin("u", "c", ttl=60, source="c")
    await limiter.trust("u", "home")
    await limiter.begin("u", "home", ttl=60, source="home")


async def test_not_me_locks_the_source_and_doubles_up_to_the_maximum(
    limiter: RedisAttemptLimiter, redis: Redis
) -> None:
    await limiter.trust("u", "s")
    for expected in (100, 200, 300, 300):
        await limiter.not_me("u", "s")
        assert await redis.ttl("21id:auth:lock:u:s") == expected
    assert not await redis.exists("21id:auth:known:u:s")
    with pytest.raises(AttemptLockedError):
        await limiter.check_open("u", "s")
    await limiter.check_open("u", "other")


async def test_guessing_from_rotating_addresses_cools_the_user_down(
    limiter: RedisAttemptLimiter,
) -> None:
    await limiter.otp_failed("u", "a")
    await limiter.otp_failed("u", "b")
    with pytest.raises(RateLimitedError):
        await limiter.check_open("u", "c")
    await limiter.trust("u", "home")
    await limiter.check_open("u", "home")
    # A familiar source spends only its own budget
    await limiter.otp_failed("u", "home")
    await limiter.otp_failed("u", "home")
    with pytest.raises(RateLimitedError):
        await limiter.check_open("u", "home")


async def test_source_admission_is_bounded_and_ignores_unknown_addresses(
    limiter: RedisAttemptLimiter,
) -> None:
    await limiter.admit_source("")
    await limiter.trust("u", "")
    for _ in range(LIMITS.starts_from("9.9.9.9")):
        await limiter.admit_source("9.9.9.9")
    with pytest.raises(RateLimitedError):
        await limiter.admit_source("9.9.9.9")


async def test_every_throttle_fails_closed_when_redis_is_down() -> None:
    down = Redis.from_url("redis://127.0.0.1:1", socket_connect_timeout=0.2)
    limiter = RedisAttemptLimiter(down, LIMITS)
    device = RedisDeviceRequests(down)
    calls = [
        limiter.admit_source("s"),
        limiter.begin("u", "a", ttl=1, source="s"),
        limiter.release("u", "a", source="s"),
        limiter.check_open("u", "s"),
        limiter.not_me("u", "s"),
        limiter.otp_failed("u", "s"),
        limiter.trust("u", "s"),
        device.get("CODE"),
    ]
    for call in calls:
        with pytest.raises(UpstreamError):
            await call
    await down.aclose()


async def test_device_request_is_stored_by_hash_and_expires(redis: Redis) -> None:
    store = RedisDeviceRequests(redis)
    fields = dict.fromkeys(DeviceRequest.__dataclass_fields__, "x")
    await store.put("ABCD-EFGH", DeviceRequest(**fields), ttl=60)
    assert await store.get("ABCD-EFGH") == DeviceRequest(**fields)
    assert await store.get("OTHER") is None
    [key] = await redis.keys("*")
    assert "ABCD" not in str(key)
    assert 0 < await redis.ttl(key) <= 60


async def test_failed_result_is_redelivered_until_handled(redis: Redis) -> None:
    seen: list[str] = []
    done = asyncio.Event()

    async def handle(raw: str) -> bool:
        seen.append(raw)
        if len(seen) == 1:
            msg = "mongo down"
            raise RuntimeError(msg)
        done.set()
        return True

    consumer = ResultsConsumer(redis, stream="s", group="g", consumer="c", handler=handle)
    await consumer.ensure_group()
    await consumer.ensure_group()
    await redis.xadd("s", {"data": "one"})
    task = asyncio.create_task(consumer.run())
    async with asyncio.timeout(10):
        await done.wait()
        while (await redis.xpending("s", "g"))["pending"]:  # noqa: ASYNC110
            await asyncio.sleep(0.02)
    task.cancel()
    assert seen == ["one", "one"]


async def test_published_request_is_signed_and_a_dead_redis_is_reported(redis: Redis) -> None:
    request = OutboundRequest(
        type="otp",
        attempt_id="a",
        user_id="u",
        telegram_id=1,
        login="jdoe",
        client_name="App",
        client_domain="app.example",
        device_hint="Mac",
        locale="en",
        expires_at=2_000_000_000,
    )
    secret = b"k" * 32
    await RedisRequestPublisher(redis, secret, "out").publish(request)
    entries = await redis.xrange("out")
    assert entries is not None
    [(_, fields)] = entries
    assert fields is not None
    assert json.loads(fields["data"]) == signing.with_signature(secret, request.to_payload())

    down = Redis.from_url("redis://127.0.0.1:1", socket_connect_timeout=0.2)
    with pytest.raises(UpstreamError):
        await RedisRequestPublisher(down, secret, "out").publish(request)
    await down.aclose()


def attempt(**values: Any) -> Attempt:
    now = datetime.now(UTC).replace(microsecond=0)
    fields: dict[str, Any] = {
        "id": "a1",
        "login_challenge": "lc",
        "user_id": "u",
        "method": "telegram_otp",
        "amr": "otp",
        "acr": "1",
        "created_at": now,
        "expires_at": now + timedelta(minutes=5),
        "binding_hash": "h",
        "tries_left": 1,
        "context": RequestContext(),
        "scopes": ("openid",),
    }
    return Attempt(**(fields | values))


async def test_attempt_round_trip_and_single_use_transitions(db: Db) -> None:
    await ensure_indexes(db, 3600)
    repo = MongoAttemptRepository(db)
    stored = attempt()
    await repo.add(stored)
    assert await repo.get("a1") == stored
    assert await repo.get("none") is None
    assert await repo.by_challenge("lc") == [stored]

    now = datetime.now(UTC)
    found_0 = await repo.consume_try("a1", now)
    assert found_0 is not None
    assert found_0.tries_left == 0
    assert await repo.consume_try("a1", now) is None

    failed = attempt(status=AttemptStatus.FAILED, fail_reason=next(iter(FailReason)))
    assert await repo.transition(failed)
    assert not await repo.transition(failed)
    found_1 = await repo.get("a1")
    assert found_1 is not None
    assert found_1.fail_reason == failed.fail_reason

    assert await repo.mark_completed("a1")
    assert not await repo.mark_completed("a1")
    await repo.reopen_completion("a1")
    assert await repo.mark_completed("a1")
    assert await repo.consume_consent("a1")
    assert not await repo.consume_consent("a1")
    await repo.set_redirect("a1", "/next")
    found_2 = await repo.get("a1")
    assert found_2 is not None
    assert found_2.redirect_url == "/next"


async def test_login_challenge_has_one_holder_and_can_be_sealed_or_locked(db: Db) -> None:
    repo = MongoAttemptRepository(db)
    now = datetime.now(UTC)
    later = now + timedelta(minutes=1)
    assert await repo.claim("c", "a", now=now, until=later)
    assert not await repo.claim("c", "b", now=now, until=later)
    assert await repo.claim("c", "b", now=later, until=later + timedelta(minutes=1))
    assert not await repo.seal("c", "a")
    assert await repo.seal("c", "b")
    assert not await repo.claim("c", "d", now=later, until=later)
    await repo.unseal("c")
    await repo.release("c", "b")
    assert await repo.claim("c", "d", now=now, until=later)
    assert not await repo.is_locked("c")
    await repo.lock("c")
    assert await repo.is_locked("c")
    assert not await repo.seal("c", None)
    assert await repo.seal("fresh", None)


async def test_user_view_prefers_the_web_profile(db: Db) -> None:
    users = MongoUserRepository(db)
    oid = ObjectId()
    await db["user"].insert_one(
        {"_id": oid, "nickname": "jdoe", "is_verified": True, "campus": {"short_name": "TAS"}}
    )
    await db["web_profiles"].insert_one({"_id": oid, "name": "Jane"})
    found_3 = await users.get_by_login("jdoe")
    assert found_3 is not None
    assert found_3.campus == "TAS"
    found = await users.get_by_id(str(oid))
    assert found is not None
    assert (found.login, found.name) == ("jdoe", "Jane")
    assert await users.get_by_login("nobody") is None
    assert await users.get_by_id(str(ObjectId())) is None
    assert await users.get_by_id("not-an-id") is None


async def test_audit_keeps_history(db: Db) -> None:
    await MongoAuditLog(db).record("hardware.passkey.use", user_id="u", factor_id="f")
    [row] = await MongoHardwareRecords(db).history("u")
    assert (row["event"], row["factor_id"]) == ("hardware.passkey.use", "f")


async def test_ceremony_is_taken_once_and_not_after_expiry(db: Db) -> None:
    records = MongoHardwareRecords(db)
    soon = datetime.now(UTC) + timedelta(minutes=1)
    await records.create("k", {"expires_at": soon, "subject": "u", "step": 1})
    await records.create("old", {"expires_at": soon - timedelta(hours=1)})
    assert await records.get("old") is None
    assert await records.get("k", subject="other") is None
    found_4 = await records.advance("k", {"step": 2}, step=1)
    assert found_4 is not None
    assert found_4["step"] == 2
    assert await records.advance("k", {"step": 3}, step=1) is None
    found_5 = await records.take("k")
    assert found_5 is not None
    assert found_5["step"] == 2
    assert await records.take("k") is None


async def test_passkey_counter_and_revocation(db: Db) -> None:
    records = MongoHardwareRecords(db)
    key = Passkey("p", str(ObjectId()), b"pk", 1)
    assert await records.add_passkey(key, "phone")
    assert not await records.add_passkey(key, "phone")
    assert await records.passkeys(key.subject) == [key]
    factor = Factor(id="p", subject=key.subject, method="passkey")
    assert await records.active(factor)
    assert await records.use_passkey(key, 2)
    assert not await records.use_passkey(key, 3), "a stale counter must not be accepted"
    assert not await records.revoke_passkey("someone", "p")
    assert await records.revoke_passkey(key.subject, "p")
    assert await records.get_passkey("p") is None
    assert not await records.active(factor)
    assert [d["id"] for d in await records.devices(key.subject)] == ["p"]


async def test_card_gets_one_key_and_loses_it_on_revocation(db: Db) -> None:
    records = MongoHardwareRecords(db)
    card_id, subject = ObjectId(), ObjectId()
    await db.physical_cards.insert_one(
        {
            "_id": card_id,
            "subject": subject,
            "uid": "04AA",
            "card_type": "21ID Original",
            "technology": "MIFARE Ultralight C",
            "status": "production",
        }
    )
    card = Card(str(card_id), str(subject), "04AA", "")
    assert await records.production_card(card)
    assert await records.set_card_key(card, "ref1")
    assert not await records.set_card_key(card, "ref2")
    assert await records.active_card("04AA") is None
    await db.physical_cards.update_one({}, {"$set": {"status": "active"}})
    found_6 = await records.active_card("04AA")
    assert found_6 is not None
    assert found_6.key_ref == "ref1"
    factor = Factor(id=str(card_id), subject=str(subject), method="id_card")
    assert await records.active(factor)
    assert not await records.active(Factor(id="x", subject="y", method="id_card"))
    assert await records.revoke_factors(str(subject)) == (0, 1)
    assert await records.revoke_factors("not-an-id") == (0, 0)
    assert not await records.active(factor)


async def test_qr_is_approved_only_while_pending(db: Db) -> None:
    records = MongoHardwareRecords(db)
    await db.auth_qr.insert_one(
        {"scan": "s", "state": "pending", "expires_at": datetime.now(UTC) + timedelta(minutes=1)}
    )
    factor = Factor(id="p", subject="u", method="passkey")
    assert await records.approve_qr("s", factor)
    assert not await records.approve_qr("s", factor)


async def test_portal_handoff_is_consumed_once(db: Db) -> None:
    records = MongoPortalRecords(db)
    now = datetime.now(UTC)
    later = now + timedelta(minutes=1)
    await records.bind("b", later)
    assert await records.bound("b", now)
    assert not await records.bound("b", later)
    await db.web_handoffs.insert_one(
        {"_id": "h", "challenge": "c", "subject": ObjectId(), "method": "m", "expires_at": later}
    )
    found_7 = await records.handoff("h", now)
    assert found_7 is not None
    assert found_7.challenge == "c"
    assert await records.consume("h", now)
    assert not await records.consume("h", now)
    assert await records.handoff("h", now) is None


async def test_face_credential_and_photo_need_the_stored_profile(db: Db) -> None:
    records = MongoPortalRecords(db)
    oid = ObjectId()
    later = datetime.now(UTC) + timedelta(minutes=1)
    assert not await records.photo("k", str(oid), later)
    await db.web_profiles.insert_one(
        {"_id": oid, "photo": b"p", "face_generation": 3, "face_reference": "r"}
    )
    assert await records.photo("k", str(oid), later)
    assert await records.active_face(str(oid), "3")
    for bad in ("2", "0", "x", str(2**63), "9" * 20):
        assert not await records.active_face(str(oid), bad)
    assert not await records.active_face("bad", "3")


async def test_sandbox_access_is_for_owner_and_accepted_testers(db: Db) -> None:
    records = MongoPortalRecords(db)
    owner, tester = ObjectId(), ObjectId()
    await db.web_apps.insert_one(
        {"_id": "app", "test_client_id": "t", "test_enabled": True, "owner": owner}
    )
    assert await records.permits("app", "t", str(owner))
    assert not await records.permits("app", "t", str(tester))
    await db.web_test_invites.insert_one({"app_id": "app", "subject": tester, "status": "accepted"})
    assert await records.permits("app", "t", str(tester))
    assert not await records.permits("app", "other", str(owner))
    assert not await records.permits("", "t", str(owner))


async def test_only_approved_actions_of_approved_apps_leave_the_sandbox(db: Db) -> None:
    actions = MongoAppActions(db)
    await db.web_apps.insert_one(
        {
            "_id": "one",
            "name": "One",
            "status": "approved",
            "test_client_id": "t",
            "privacy_url": "http://insecure",
            "tos_url": "https://ok",
        }
    )
    await db.web_apps.insert_one({"_id": "two", "name": "Two", "status": "draft"})
    await db.app_actions.insert_many(
        [
            {"_id": "app.one.read", "app_id": "one", "status": "approved", "name": "Read"},
            {"_id": "app.two.read", "app_id": "two", "status": "approved"},
            {"_id": "app.one.draft", "app_id": "one", "status": "draft"},
            {"_id": "openid", "app_id": "one", "status": "approved"},
        ]
    )
    assert [s.name for s in await actions.actions(None, sandbox=False)] == ["app.one.read"]
    assert len(await actions.actions(None, sandbox=True)) == 3
    assert await actions.actions(["app.none.x"], sandbox=False) == []
    profile = await actions.profile("t")
    assert (profile.privacy_url, profile.tos_url) == ("", "https://ok")
    assert (await actions.profile("missing")).tos_url == ""
    assert profile.icon is False
    await db.web_apps.update_one({"_id": "one"}, {"$set": {"icon": "profiles/icons/a.jpg"}})
    assert (await actions.profile("one")).icon is True
    mini = {
        "scopes": ["openid", "contacts:read", "email"],
        "optional_scopes": ["email"],
    }
    await db.web_apps.update_one({"_id": "one"}, {"$set": {"mini": mini}})
    assert (await actions.profile("t")).required == {"openid", "contacts:read"}


async def test_application_starts_and_stops_on_real_storage() -> None:
    name = f"test_{uuid.uuid4().hex[:12]}"
    app = create_app(
        Settings(
            environment="test",
            mongo_uri=MONGO_URL,
            mongo_db_name=name,
            redis_url=REDIS_URL,
            hydra_admin_url="http://127.0.0.1:1",
            hardware_portal_token="p" * 32,
        )
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as http:
            assert (await http.get("/health/ready")).status_code == 200
        indexes = await app.state.mongo[name]["auth_attempt"].index_information()
        assert any("expireAfterSeconds" in i for i in indexes.values())
        await app.state.mongo.drop_database(name)


async def test_account_locked_for_deletion_is_not_verified(db: Db) -> None:
    users = MongoUserRepository(db)
    oid = ObjectId()
    await db["user"].insert_one(
        {
            "_id": oid,
            "nickname": "leaving",
            "is_verified": True,
            "deletion_locked_at": datetime.now(UTC),
        }
    )
    for found in (await users.get_by_login("leaving"), await users.get_by_id(str(oid))):
        assert found is not None
        assert not found.is_verified
