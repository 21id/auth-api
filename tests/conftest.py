from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.deps import Services
from app.application.claims import ClaimsService
from app.application.consent import ConsentService
from app.application.device import DeviceService
from app.application.login import LoginService
from app.application.logout import LogoutService
from app.config import Settings
from app.domain.methods import (
    EmailOtpMethod,
    MethodRegistry,
    TelegramOtpMethod,
    TelegramPushMethod,
)
from app.main import create_app
from tests.fakes import (
    STUDENT,
    Clock,
    FakeAttempts,
    FakeAudit,
    FakeHydra,
    FakeLimiter,
    FakePublisher,
    FakeUsers,
    seeded,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

KEY = b"k" * 32


@dataclass
class World:
    settings: Settings
    hydra: FakeHydra
    users: FakeUsers
    attempts: FakeAttempts
    audit: FakeAudit
    publisher: FakePublisher
    limiter: FakeLimiter
    clock: Clock
    login: LoginService
    consent: ConsentService
    services: Services


@pytest.fixture
def world() -> World:
    settings = Settings(environment="test")
    policy = settings.flow_policy
    hydra, users, attempts, audit = FakeHydra(), FakeUsers(STUDENT), FakeAttempts(), FakeAudit()
    publisher, clock = FakePublisher(), Clock()
    limiter = FakeLimiter(settings.rate_limits)
    registry = MethodRegistry(
        [
            TelegramPushMethod(policy, seeded()),
            TelegramOtpMethod(policy, KEY, seeded()),
            EmailOtpMethod(policy, KEY, seeded()),
        ]
    )
    consent = ConsentService(
        hydra=hydra,
        users=users,
        audit=audit,
        claims=ClaimsService(),
        remember=True,
        remember_for=2_592_000,
    )
    login = LoginService(
        hydra=hydra,
        users=users,
        attempts=attempts,
        audit=audit,
        registry=registry,
        policy=policy,
        publisher=publisher,
        limiter=limiter,
        consent=consent,
        clock=clock,
    )
    services = Services(
        login=login,
        consent=consent,
        device=DeviceService(hydra=hydra, audit=audit),
        logout=LogoutService(hydra=hydra),
    )
    return World(
        settings,
        hydra,
        users,
        attempts,
        audit,
        publisher,
        limiter,
        clock,
        login,
        consent,
        services,
    )


@pytest.fixture
async def client(world: World) -> AsyncIterator[AsyncClient]:
    app = create_app(world.settings)
    app.state.services = world.services
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://testserver") as http:
        yield http
