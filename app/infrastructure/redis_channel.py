"""Redis Streams side of the bot auth channel (docs/contracts/bot-auth-channel.md)."""

import asyncio
import json
import logging
from typing import TYPE_CHECKING, cast

from redis.exceptions import RedisError, ResponseError

from app.domain import signing
from app.domain.errors import UpstreamError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from redis.asyncio import Redis

    from app.domain.methods import OutboundRequest

logger = logging.getLogger(__name__)

STREAM_MAXLEN = 10_000
# Below redis-py's 5 s socket timeout, or every idle read ends in an error and a pause.
READ_BLOCK_MS = 2_000
RETRY_DELAY_SECONDS = 1.0


class RedisRequestPublisher:
    def __init__(self, redis: Redis, secret: bytes, stream: str) -> None:
        self._redis = redis
        self._secret = secret
        self._stream = stream

    async def publish(self, request: OutboundRequest) -> None:
        signed = signing.with_signature(self._secret, request.to_payload())
        data = json.dumps(signed, ensure_ascii=False)
        try:
            await self._redis.xadd(
                self._stream, {"data": data}, maxlen=STREAM_MAXLEN, approximate=True
            )
        except RedisError as exc:
            msg = "redis unavailable"
            raise UpstreamError(msg) from exc


class ResultsConsumer:
    """Reads `21id:auth:results` through a consumer group; acks after handling."""

    def __init__(
        self,
        redis: Redis,
        *,
        stream: str,
        group: str,
        consumer: str,
        handler: Callable[[str], Awaitable[bool]],
    ) -> None:
        self._redis = redis
        self._stream = stream
        self._group = group
        self._consumer = consumer
        self._handler = handler

    async def ensure_group(self) -> None:
        try:
            await self._redis.xgroup_create(self._stream, self._group, id="$", mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def run(self) -> None:
        """Loop until cancelled. Redis/handler failures are logged and retried."""
        while True:
            try:
                await self.ensure_group()
                await self._consume_forever()
            except RedisError:
                logger.exception("results consumer: redis error")
                await asyncio.sleep(RETRY_DELAY_SECONDS)

    async def _consume_forever(self) -> None:
        # Our own unacked messages (handler failed, or we crashed) are re-read from "0" first.
        cursor = "0"
        while True:
            batches = await self._redis.xreadgroup(
                self._group,
                self._consumer,
                {self._stream: cursor},
                count=10,
                block=None if cursor == "0" else READ_BLOCK_MS,
            )
            failed = False
            seen = 0
            for _stream, messages in cast("list[tuple[str, object]]", batches or []):
                for message_id, fields in cast("list[tuple[str, dict[str, str]]]", messages):
                    seen += 1
                    failed = not await self._handle(message_id, fields) or failed
            if cursor == "0":
                # Pending list drained (or a failure: retry it) before moving on to new messages.
                cursor = "0" if failed else (">" if seen == 0 else "0")
            elif failed:
                cursor = "0"

    async def _handle(self, message_id: str, fields: dict[str, str]) -> bool:
        raw = fields.get("data", "")
        try:
            await self._handler(raw)
        except Exception:
            # Not acked: stays pending so the failure (e.g. Mongo down) is visible, not lost.
            logger.exception("results consumer: handler failed", extra={"message_id": message_id})
            await asyncio.sleep(RETRY_DELAY_SECONDS)
            return False
        await self._redis.xack(self._stream, self._group, message_id)
        return True
