"""Redis-backed throttles: open slot, start budgets, not-me block, OTP failure budget."""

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

    async def admit_source(self, source: str) -> None:
        limits = self._limits
        if not source:
            return
        try:
            count = await self._incr(f"{self._p}ip:{source}", limits.ip_window_seconds)
        except RedisError as exc:
            msg = "redis unavailable"
            raise UpstreamError(msg) from exc
        if count > limits.starts_from(source):
            raise RateLimitedError

    async def begin(self, user_id: str, attempt_id: str, *, ttl: int, source: str) -> None:
        limits = self._limits
        pair = f"{user_id}:{source}"
        try:
            await self.check_open(user_id, source)
            if (
                await self._incr(f"{self._p}starts:{pair}", limits.user_window_seconds)
                > limits.user_starts
                or await self._redis.exists(f"{self._p}open:{pair}")
                or (
                    not await self._redis.exists(f"{self._p}known:{pair}")
                    and await self._incr(f"{self._p}target:{user_id}", limits.user_window_seconds)
                    > limits.target_starts
                )
                or not await self._redis.set(f"{self._p}open:{pair}", attempt_id, nx=True, ex=ttl)
            ):
                raise RateLimitedError
        except RedisError as exc:
            msg = "redis unavailable"
            raise UpstreamError(msg) from exc

    async def release(self, user_id: str, attempt_id: str, *, source: str) -> None:
        try:
            await cast(
                "Awaitable[int]",
                self._redis.eval(_RELEASE, 1, f"{self._p}open:{user_id}:{source}", attempt_id),
            )
        except RedisError as exc:
            msg = "redis unavailable"
            raise UpstreamError(msg) from exc

    async def check_open(self, user_id: str, source: str) -> None:
        try:
            if await self._redis.exists(f"{self._p}lock:{user_id}:{source}"):
                raise AttemptLockedError
            if await self._redis.exists(f"{self._p}cool:{user_id}:{source}") or (
                await self._redis.exists(f"{self._p}cool:{user_id}")
                and not await self._redis.exists(f"{self._p}known:{user_id}:{source}")
            ):
                raise RateLimitedError
        except RedisError as exc:
            msg = "redis unavailable"
            raise UpstreamError(msg) from exc

    async def not_me(self, user_id: str, source: str) -> None:
        limits = self._limits
        pair = f"{user_id}:{source}"
        try:
            count = await self._incr(f"{self._p}notme:{pair}", 86_400)
            cooldown = min(
                limits.not_me_cooldown_seconds * 2 ** min(count - 1, 20),
                limits.not_me_cooldown_max_seconds,
            )
            await self._redis.set(f"{self._p}lock:{pair}", "1", ex=cooldown)
            await self._redis.delete(f"{self._p}known:{pair}")
        except RedisError as exc:
            msg = "redis unavailable"
            raise UpstreamError(msg) from exc

    async def otp_failed(self, user_id: str, source: str) -> None:
        limits = self._limits
        pair = f"{user_id}:{source}"
        try:
            keys = [pair]
            # Unfamiliar sources share a budget, so rotating addresses buys no extra guesses.
            if not await self._redis.exists(f"{self._p}known:{pair}"):
                keys.append(user_id)
            for key in keys:
                window = limits.otp_failure_window_seconds
                if await self._incr(f"{self._p}otpfail:{key}", window) >= limits.otp_failure_budget:
                    await self._redis.set(f"{self._p}cool:{key}", "1", ex=window)
        except RedisError as exc:
            msg = "redis unavailable"
            raise UpstreamError(msg) from exc

    async def trust(self, user_id: str, source: str) -> None:
        if not source:
            return
        try:
            await self._redis.set(
                f"{self._p}known:{user_id}:{source}", "1", ex=self._limits.known_source_seconds
            )
        except RedisError as exc:
            msg = "redis unavailable"
            raise UpstreamError(msg) from exc
