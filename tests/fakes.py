"""In-memory fakes for the ports; no network, no databases."""

import asyncio
import random
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.application.ports import ClientInfo, ConsentChallenge, LoginChallenge
from app.domain.attempt import Attempt, AttemptStatus
from app.domain.errors import (
    AttemptLockedError,
    NotFoundError,
    RateLimitedError,
    UpstreamError,
)
from app.domain.policy import RateLimits
from app.domain.user import UserView

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from app.domain.methods import OutboundRequest

START = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

CLIENT = ClientInfo(
    id="app-1",
    name="Demo app",
    redirect_uris=("https://app.example.org/cb",),
    metadata={"tier": "trusted", "device_name": "Hall display", "room": "A-101"},
)

REQUEST_URL = "https://hydra.example.org/oauth2/auth?redirect_uri=https://app.example.org/cb"
STUDENT = UserView(
    id="665f1c2ab1c2d3e4f5a6b7c8",
    login="alice",
    is_verified=True,
    telegram_id=42,
    name="Алиса",
    surname="Тестова",
    campus="Kazan",
    wave="2026_03",
    parallel="Core",
    personal_email="alice@example.org",
    phone="+70000000000",
)


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def seeded() -> random.Random:
    return random.Random(7)  # noqa: S311


class FakeUsers:
    def __init__(self, *users: UserView) -> None:
        self.users = {user.id: user for user in users}

    async def get_by_login(self, login: str) -> UserView | None:
        return next((u for u in self.users.values() if u.login == login), None)

    async def get_by_id(self, user_id: str) -> UserView | None:
        return self.users.get(user_id)


class FakeAttempts:
    def __init__(self) -> None:
        self.items: dict[str, Attempt] = {}
        self.completed: set[str] = set()

    async def add(self, attempt: Attempt) -> None:
        self.items[attempt.id] = attempt

    async def get(self, attempt_id: str) -> Attempt | None:
        await asyncio.sleep(0)  # let concurrent requests interleave between read and write
        return self.items.get(attempt_id)

    async def by_challenge(self, login_challenge: str) -> list[Attempt]:
        return [a for a in self.items.values() if a.login_challenge == login_challenge]

    async def transition(self, attempt: Attempt) -> bool:
        stored = self.items.get(attempt.id)
        if stored is None or stored.status is not AttemptStatus.PENDING:
            return False
        self.items[attempt.id] = replace(
            stored,
            status=attempt.status,
            fail_reason=attempt.fail_reason,
            delivered=attempt.delivered,
        )
        return True

    async def consume_try(self, attempt_id: str, now: datetime) -> Attempt | None:
        stored = self.items.get(attempt_id)
        if (
            stored is None
            or stored.status is not AttemptStatus.PENDING
            or stored.tries_left <= 0
            or now >= stored.expires_at
        ):
            return None
        self.items[attempt_id] = replace(stored, tries_left=stored.tries_left - 1)
        return self.items[attempt_id]

    async def reopen_completion(self, attempt_id: str) -> None:
        self.completed.discard(attempt_id)
        self.items[attempt_id] = replace(self.items[attempt_id], completed=False)

    async def has_locked(self, login_challenge: str) -> bool:
        return any(
            a.status is AttemptStatus.LOCKED and a.login_challenge == login_challenge
            for a in self.items.values()
        )

    async def mark_completed(self, attempt_id: str) -> bool:
        if attempt_id in self.completed:
            return False
        self.completed.add(attempt_id)
        self.items[attempt_id] = replace(self.items[attempt_id], completed=True)
        return True


class FakeLimiter:
    """Same rules as RedisAttemptLimiter, without TTLs (tests never wait out a window)."""

    def __init__(self, limits: RateLimits | None = None) -> None:
        self.limits = limits or RateLimits()
        self.open: dict[str, str] = {}
        self.locked: set[str] = set()
        self.cooling: set[str] = set()
        self.counts: dict[str, int] = {}

    def _hit(self, key: str) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def check_open(self, user_id: str) -> None:
        if user_id in self.locked:
            raise AttemptLockedError
        if user_id in self.cooling:
            raise RateLimitedError

    async def begin(self, user_id: str, attempt_id: str, *, ttl: int, client_ip: str) -> None:
        await self.check_open(user_id)
        if client_ip and self._hit(f"ip:{client_ip}") > self.limits.ip_starts:
            raise RateLimitedError
        if self._hit(f"starts:{user_id}") > self.limits.user_starts:
            raise RateLimitedError
        if user_id in self.open:
            raise RateLimitedError
        self.open[user_id] = attempt_id

    async def release(self, user_id: str, attempt_id: str) -> None:
        if self.open.get(user_id) == attempt_id:
            del self.open[user_id]

    async def not_me(self, user_id: str) -> None:
        self.locked.add(user_id)

    async def otp_failed(self, user_id: str) -> None:
        if self._hit(f"otpfail:{user_id}") >= self.limits.otp_failure_budget:
            self.cooling.add(user_id)


class FakeAudit:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []

    async def record(self, event: str, **fields: object) -> None:
        self.events.append((event, fields))

    def names(self) -> list[str]:
        return [name for name, _ in self.events]


class FakePublisher:
    def __init__(self) -> None:
        self.sent: list[OutboundRequest] = []
        self.fail = False

    async def publish(self, request: OutboundRequest) -> None:
        if self.fail:
            msg = "redis down"
            raise UpstreamError(msg)
        self.sent.append(request)


class FakeHydra:
    def __init__(self, *, client: ClientInfo = CLIENT, scopes: Sequence[str] = ("openid",)) -> None:
        self.client = client
        self.scopes = tuple(scopes)
        self.skip = False
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.gone = False
        self.fail_accept = False

    def _check(self) -> None:
        if self.gone:
            kind = "challenge"
            raise NotFoundError(kind, "x")

    async def get_login(self, challenge: str) -> LoginChallenge:
        self._check()
        return LoginChallenge(
            challenge=challenge,
            client=self.client,
            request_url=REQUEST_URL,
            requested_scope=self.scopes,
            skip=self.skip,
            subject=STUDENT.id if self.skip else "",
        )

    async def accept_login(self, challenge: str, **kwargs: Any) -> str:
        if self.fail_accept:
            msg = "hydra"
            raise UpstreamError(msg)
        self.calls.append(("accept_login", {"challenge": challenge, **kwargs}))
        return "https://hydra.example.org/after-login"

    async def get_consent(self, challenge: str) -> ConsentChallenge:
        self._check()
        return ConsentChallenge(
            challenge=challenge,
            subject=STUDENT.id,
            client=self.client,
            request_url=REQUEST_URL,
            requested_scope=self.scopes,
            skip=self.skip,
        )

    async def accept_consent(
        self,
        challenge: str,
        *,
        grant_scope: Sequence[str],
        id_token_claims: Mapping[str, Any],
        remember: bool,
        remember_for: int,
    ) -> str:
        self.calls.append(
            (
                "accept_consent",
                {
                    "grant_scope": list(grant_scope),
                    "claims": dict(id_token_claims),
                    "remember": remember,
                    "remember_for": remember_for,
                },
            )
        )
        return "https://hydra.example.org/after-consent"

    async def reject_consent(self, challenge: str, *, error: str, description: str) -> str:
        self.calls.append(("reject_consent", {"error": error, "description": description}))
        return "https://app.example.org/cb?error=access_denied"

    async def accept_device(self, device_challenge: str, *, user_code: str) -> str:
        self.calls.append(("accept_device", {"user_code": user_code}))
        return "https://hydra.example.org/device-next"

    async def accept_logout(self, challenge: str) -> str:
        self.calls.append(("accept_logout", {}))
        return "https://hydra.example.org/after-logout"
