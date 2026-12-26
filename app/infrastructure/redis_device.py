"""Short-lived record of who asked for each device code, keyed by a hash of the code."""

import hashlib
import json
from dataclasses import asdict
from typing import TYPE_CHECKING

from redis.exceptions import RedisError

from app.application.ports import DeviceRequest
from app.domain.errors import UpstreamError

if TYPE_CHECKING:
    from redis.asyncio import Redis


class RedisDeviceRequests:
    def __init__(self, redis: Redis, prefix: str = "21id:auth:device:") -> None:
        self._redis = redis
        self._prefix = prefix

    def _key(self, user_code: str) -> str:
        return self._prefix + hashlib.sha256(user_code.encode()).hexdigest()

    async def put(self, user_code: str, request: DeviceRequest, ttl: int) -> None:
        try:
            await self._redis.set(self._key(user_code), json.dumps(asdict(request)), ex=ttl)
        except RedisError as exc:
            msg = "redis unavailable"
            raise UpstreamError(msg) from exc

    async def get(self, user_code: str) -> DeviceRequest | None:
        try:
            raw = await self._redis.get(self._key(user_code))
        except RedisError as exc:
            msg = "redis unavailable"
            raise UpstreamError(msg) from exc
        return DeviceRequest(**json.loads(raw)) if raw else None
