"""In-memory fakes for the ports; no network, no databases."""

import asyncio
import random
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.application.ports import ClientInfo, ConsentChallenge, LoginChallenge, PastConsent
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
    scopes=frozenset(
        {"openid", "profile", "s21:campus", "email", "phone", "telegram", "offline_access"}
    ),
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
        self.slots: dict[str, tuple[str, datetime]] = {}
        self.locked: set[str] = set()
        self.sealed: set[str] = set()

    async def add(self, attempt: Attempt) -> None:
        self.items[attempt.id] = attempt

    async def get(self, attempt_id: str) -> Attempt | None:
        await asyncio.sleep(0)  # let concurrent requests interleave between read and write
        return self.items.get(attempt_id)

    async def by_challenge(self, login_challenge: str) -> list[Attempt]:
        await asyncio.sleep(0)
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
            consent=attempt.consent,
            granted_scopes=attempt.granted_scopes,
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

    async def claim(
        self, login_challenge: str, attempt_id: str, *, now: datetime, until: datetime
    ) -> bool:
        holder = self.slots.get(login_challenge)
        if login_challenge in self.locked | self.sealed or (holder and now < holder[1]):
            return False
        self.slots[login_challenge] = (attempt_id, until)
        return True

    async def release(self, login_challenge: str, attempt_id: str) -> None:
        if self.slots.get(login_challenge, ("",))[0] == attempt_id:
            del self.slots[login_challenge]

    async def lock(self, login_challenge: str) -> None:
        self.locked.add(login_challenge)

    async def is_locked(self, login_challenge: str) -> bool:
        return login_challenge in self.locked

    async def seal(self, login_challenge: str, attempt_id: str | None) -> bool:
        if login_challenge in self.locked | self.sealed:
            return False
        if attempt_id is not None and self.slots.get(login_challenge, ("",))[0] != attempt_id:
            return False
        self.sealed.add(login_challenge)
        return True

    async def unseal(self, login_challenge: str) -> None:
        self.sealed.discard(login_challenge)

    async def set_redirect(self, attempt_id: str, url: str) -> None:
        self.items[attempt_id] = replace(self.items[attempt_id], redirect_url=url)

    async def consume_consent(self, attempt_id: str) -> bool:
        if self.items[attempt_id].consent_used:
            return False
        self.items[attempt_id] = replace(self.items[attempt_id], consent_used=True)
        return True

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
        self.open: dict[tuple[str, str], str] = {}
        self.locked: set[tuple[str, str]] = set()
        self.cooling: set[tuple[str, str | None]] = set()
        self.known: set[tuple[str, str]] = set()
        self.counts: dict[str, int] = {}

    def _hit(self, key: str) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def admit_source(self, source: str) -> None:
        if source and self._hit(f"ip:{source}") > self.limits.starts_from(source):
            raise RateLimitedError

    async def check_open(self, user_id: str, source: str) -> None:
        if (user_id, source) in self.locked:
            raise AttemptLockedError
        if (user_id, source) in self.cooling or (
            (user_id, None) in self.cooling and (user_id, source) not in self.known
        ):
            raise RateLimitedError

    async def begin(self, user_id: str, attempt_id: str, *, ttl: int, source: str) -> None:
        await self.check_open(user_id, source)
        key = (user_id, source)
        if (
            self._hit(f"starts:{user_id}:{source}") > self.limits.user_starts
            or key in self.open
            or (
                key not in self.known and self._hit(f"target:{user_id}") > self.limits.target_starts
            )
        ):
            raise RateLimitedError
        self.open[key] = attempt_id

    async def release(self, user_id: str, attempt_id: str, *, source: str) -> None:
        if self.open.get((user_id, source)) == attempt_id:
            del self.open[user_id, source]

    async def not_me(self, user_id: str, source: str) -> None:
        self.locked.add((user_id, source))
        self.known.discard((user_id, source))

    async def otp_failed(self, user_id: str, source: str) -> None:
        # None is the budget shared by unfamiliar sources; "" is a real (unknown) source.
        keys = [source] if (user_id, source) in self.known else [source, None]
        for key in keys:
            if self._hit(f"otpfail:{user_id}:{key}") >= self.limits.otp_failure_budget:
                self.cooling.add((user_id, key))

    async def trust(self, user_id: str, source: str) -> None:
        if source:
            self.known.add((user_id, source))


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
        self.auth_time: int | None = None
        self.client = client
        self.scopes = tuple(scopes)
        self.skip = False
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.gone = False
        self.fail_accept = False
        self.wrong_code = False
        self.request_url = REQUEST_URL
        # What Hydra stores; the portal deletes it to revoke an app.
        self.remembered: list[PastConsent] = []
        self.login_session = "sid"

    def _check(self) -> None:
        if self.gone:
            kind = "challenge"
            raise NotFoundError(kind, "x")

    async def get_login(self, challenge: str) -> LoginChallenge:
        self._check()
        return LoginChallenge(
            challenge=challenge,
            client=self.client,
            request_url=self.request_url,
            requested_scope=self.scopes,
            skip=self.skip,
            subject=STUDENT.id if self.skip else "",
        )

    async def remembered_auth_time(self, session: str) -> int | None:
        return self.auth_time if session else None

    async def accept_login(self, challenge: str, **kwargs: Any) -> str:
        if self.fail_accept:
            msg = "hydra"
            raise UpstreamError(msg)
        self.calls.append(("accept_login", {"challenge": challenge, **kwargs}))
        return "https://hydra.example.org/after-login"

    async def reject_login(self, challenge: str, *, error: str, description: str) -> str:
        self.calls.append(("reject_login", {"challenge": challenge, "error": error}))
        return "https://app.example.org/cb?error=access_denied"

    async def get_consent(self, challenge: str) -> ConsentChallenge:
        self._check()
        return ConsentChallenge(
            challenge=challenge,
            subject=STUDENT.id,
            client=self.client,
            request_url=self.request_url,
            requested_scope=self.scopes,
            skip=self.skip,
            auth_time=self.auth_time,
            login_session=self.login_session,
            attempt_id=next(
                (
                    call["context"]["attempt_id"]
                    for name, call in reversed(self.calls)
                    if name == "accept_login" and call.get("context")
                ),
                "",
            ),
        )

    async def accept_consent(
        self,
        challenge: str,
        *,
        grant_scope: Sequence[str],
        id_token_claims: Mapping[str, Any],
        remember: bool,
        remember_for: int,
        access_token_claims: Mapping[str, Any] | None = None,
    ) -> str:
        self.calls.append(
            (
                "accept_consent",
                {
                    "grant_scope": list(grant_scope),
                    "claims": dict(id_token_claims),
                    "remember": remember,
                    "remember_for": remember_for,
                    "access_token": access_token_claims,
                },
            )
        )
        if remember:
            now = datetime.now(UTC)
            self.remembered.insert(
                0,
                PastConsent(
                    frozenset(self.scopes),
                    frozenset(grant_scope),
                    now,
                    now + timedelta(seconds=remember_for),
                ),
            )
        return "https://hydra.example.org/after-consent"

    async def end_logins(self, subject: str) -> None:
        if self.fail_accept:
            msg = "hydra"
            raise UpstreamError(msg)
        self.calls.append(("end_logins", {"subject": subject}))

    async def past_consents(self, subject: str, client_id: str) -> list[PastConsent]:
        assert (subject, client_id) == (STUDENT.id, self.client.id)
        return list(self.remembered)

    async def reject_consent(self, challenge: str, *, error: str, description: str) -> str:
        self.calls.append(("reject_consent", {"error": error, "description": description}))
        return "https://app.example.org/cb?error=access_denied"

    async def accept_device(self, device_challenge: str, *, user_code: str) -> str:
        if self.wrong_code:
            kind = "challenge"
            raise NotFoundError(kind, device_challenge)
        self.calls.append(("accept_device", {"user_code": user_code}))
        return "https://hydra.example.org/device-next"

    async def accept_logout(self, challenge: str) -> str:
        self.calls.append(("accept_logout", {}))
        return "https://hydra.example.org/after-logout"
