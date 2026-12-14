"""Redis-backed throttles: per-user open slot, start budget, not-me lock, OTP failure budget."""

from typing import TYPE_CHECKING, cast

from redis.exceptions import RedisError

from app.domain.errors import AttemptLockedError, RateLimitedError, UpstreamError

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from redis.asyncio import Redis

    from app.domain.policy import RateLimits

# Delete the slot only if it still belongs to this attempt.
_RELEASE = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end return 0"
)


class RedisAttemptLimiter:
    def __init__(self, redis: Redis, limits: RateLimits, prefix: str = "21id:auth:") -> None:
        self._redis = redis
        self._limits = limits
        self._p = prefix

    async def _incr(self, key: str, window: int) -> int:
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, window, nx=True)
            count, _ = await pipe.execute()
        return int(count)

    async def begin(self, user_id: str, attempt_id: str, *, ttl: int, client_ip: str) -> None:
        limits = self._limits
        try:
            await self.check_open(user_id)
            if (
                client_ip
                and await self._incr(f"{self._p}ip:{client_ip}", limits.ip_window_seconds)
                > limits.ip_starts
            ):
                raise RateLimitedError
            if (
                await self._incr(f"{self._p}starts:{user_id}", limits.user_window_seconds)
                > limits.user_starts
            ):
                raise RateLimitedError
            if not await self._redis.set(f"{self._p}open:{user_id}", attempt_id, nx=True, ex=ttl):
                raise RateLimitedError
        except RedisError as exc:
            msg = "redis unavailable"
            raise UpstreamError(msg) from exc

    async def release(self, user_id: str, attempt_id: str) -> None:
        try:
            await cast(
                "Awaitable[int]",
                self._redis.eval(_RELEASE, 1, f"{self._p}open:{user_id}", attempt_id),
            )
        except RedisError as exc:
            msg = "redis unavailable"
            raise UpstreamError(msg) from exc

    async def check_open(self, user_id: str) -> None:
        try:
            if await self._redis.exists(f"{self._p}lock:{user_id}"):
                raise AttemptLockedError
            if await self._redis.exists(f"{self._p}cool:{user_id}"):
                raise RateLimitedError
        except RedisError as exc:
            msg = "redis unavailable"
            raise UpstreamError(msg) from exc

    async def not_me(self, user_id: str) -> None:
        limits = self._limits
        count = await self._incr(f"{self._p}notme:{user_id}", 86_400)
        cooldown = min(
            limits.not_me_cooldown_seconds * 2 ** min(count - 1, 20),
            limits.not_me_cooldown_max_seconds,
        )
        await self._redis.set(f"{self._p}lock:{user_id}", "1", ex=cooldown)

    async def otp_failed(self, user_id: str) -> None:
        limits = self._limits
        count = await self._incr(f"{self._p}otpfail:{user_id}", limits.otp_failure_window_seconds)
        if count >= limits.otp_failure_budget:
            await self._redis.set(
                f"{self._p}cool:{user_id}", "1", ex=limits.otp_failure_window_seconds
            )
