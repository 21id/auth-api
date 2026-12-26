import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from redis.asyncio import Redis

from app.application.results import MAX_AGE_SECONDS, handle_result, parse_result
from app.domain import signing
from app.domain.attempt import RequestContext
from app.domain.errors import InvalidSignatureError
from app.infrastructure.redis_channel import READ_BLOCK_MS

if TYPE_CHECKING:
    from tests.conftest import World

SECRET = b"s" * 32
NOW = datetime(2026, 1, 1, tzinfo=UTC)


def message(**over: object) -> dict[str, object]:
    base: dict[str, object] = {
        "v": 1,
        "attempt_id": "a1",
        "outcome": "chosen",
        "chosen": 42,
        "at": int(NOW.timestamp()),
    }
    return signing.with_signature(SECRET, {**base, **over})


def test_canonical_is_sorted_compact_and_excludes_sig() -> None:
    assert signing.canonical({"b": 1, "a": "x", "sig": "zz"}) == b'{"a":"x","b":1}'


def test_non_ascii_is_not_escaped() -> None:
    assert signing.canonical({"name": "Алиса"}) == '{"name":"Алиса"}'.encode()


def test_known_vector() -> None:
    # HMAC-SHA256("secret", '{"a":1}') computed independently
    import hashlib  # noqa: PLC0415
    import hmac  # noqa: PLC0415

    expected = hmac.new(b"secret", b'{"a":1}', hashlib.sha256).hexdigest()
    assert signing.sign(b"secret", {"a": 1}) == expected


def test_verify_roundtrip_and_tamper() -> None:
    signed = signing.with_signature(SECRET, {"login": "алиса", "n": 1})
    signing.verify(SECRET, signed)
    signed["n"] = 2
    with pytest.raises(InvalidSignatureError):
        signing.verify(SECRET, signed)
    with pytest.raises(InvalidSignatureError):
        signing.verify(b"o" * 32, signing.with_signature(SECRET, {"n": 1}))
    with pytest.raises(InvalidSignatureError):
        signing.verify(SECRET, {"n": 1})


def test_parse_valid() -> None:
    result = parse_result(SECRET, json.dumps(message()), lambda: NOW)
    assert (result.attempt_id, result.outcome, result.chosen) == ("a1", "chosen", 42)


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        json.dumps({**message(), "sig": "0" * 64}),
        json.dumps(message(outcome="hack")),
        json.dumps(message(v=3)),
        json.dumps(message(chosen="42")),
        json.dumps(message(at=int(NOW.timestamp()) - MAX_AGE_SECONDS - 1)),
    ],
)
def test_parse_rejects(raw: str) -> None:
    with pytest.raises(InvalidSignatureError):
        parse_result(SECRET, raw, lambda: NOW)


async def test_handle_result_drops_bad_and_applies_good(world: World) -> None:
    assert await handle_result(world.login, SECRET, "garbage") is False
    flow = await world.login.submit_login("c", "alice", context=RequestContext(), locale="")
    raw = json.dumps(
        signing.with_signature(
            SECRET,
            {
                "v": 1,
                "attempt_id": flow.attempt.id,
                "outcome": "not_me",
                "chosen": None,
                "at": int(datetime.now(UTC).timestamp()),
            },
        )
    )
    assert await handle_result(world.login, SECRET, raw) is True
    assert world.attempts.items[flow.attempt.id].status.value == "locked"


async def test_idle_result_read_ends_before_the_client_gives_up() -> None:
    """A read that outlives the socket timeout fails every five seconds and pauses the consumer."""
    connection = Redis.from_url("redis://localhost").connection_pool.make_connection()
    assert connection.socket_timeout > READ_BLOCK_MS / 1000
