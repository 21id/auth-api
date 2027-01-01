import asyncio
import contextlib
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles
from redis.asyncio import Redis

from app.api.context import client_ip
from app.api.deps import Services
from app.api.problems import register_problem_handlers
from app.api.routers import (
    attempts,
    confirm,
    consent,
    device,
    device_authorization,
    hardware,
    health,
    issuance_keys,
    login,
    logout,
    portal,
    qr,
    scopes,
    terminal,
)
from app.api.web import BASE, render
from app.application.claims import ClaimsService
from app.application.consent import ConsentService
from app.application.device import DeviceService
from app.application.hardware import Hardware
from app.application.issuance_keys import IssuanceKeys
from app.application.login import LoginService
from app.application.logout import LogoutService
from app.application.portal import PortalLogin
from app.application.qr import QRLogin
from app.application.results import handle_result
from app.application.terminal import TerminalLogin
from app.config import Settings, get_settings
from app.domain.methods import (
    EmailOtpMethod,
    MethodRegistry,
    TelegramOtpMethod,
    TelegramPushMethod,
)
from app.domain.signing import derive_key
from app.infrastructure.geoip import GeoIP
from app.infrastructure.hardware_cards import UltralightC, VaultCardKeys
from app.infrastructure.hydra import HydraAdminClient
from app.infrastructure.mongo import (
    MongoAttemptRepository,
    MongoAuditLog,
    MongoLoginMemory,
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
from app.infrastructure.webauthn import PasskeyWebAuthn
from app.logging import client_var, configure_logging, request_id_var

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable

    from pymongo.asynchronous.database import AsyncDatabase

logger = logging.getLogger("app.access")

CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'"
)
REQUEST_ID_RE = re.compile(r"[A-Za-z0-9-]{1,64}")
OAUTH_ERROR_RE = re.compile(r"[a-z_]{1,40}")
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}


def build_services(
    settings: Settings,
    db: AsyncDatabase[dict[str, Any]],
    redis: Redis,
    http: httpx.AsyncClient,
    vault: httpx.AsyncClient | None = None,
) -> tuple[Services, PortalLogin, QRLogin, Hardware | None, bytes]:
    """Wire adapters into services; also returns what the results consumer needs."""
    secret = settings.auth_channel_secret.get_secret_value().encode()
    policy = settings.flow_policy
    session_key = settings.session_secret.get_secret_value().encode()
    hydra = HydraAdminClient(
        http,
        derive_key(session_key, b"sandbox-subject"),
        settings.portal_client_id,
        MongoLoginMemory(db),
    )
    users = MongoUserRepository(db)
    audit = MongoAuditLog(db)
    hash_key = derive_key(session_key, b"otp")
    registry = MethodRegistry(
        [
            TelegramPushMethod(policy),
            TelegramOtpMethod(policy, hash_key),
            EmailOtpMethod(policy, hash_key),
        ]
    )
    attempts_repo = MongoAttemptRepository(db)
    portal_records = MongoPortalRecords(db)
    hardware_records = MongoHardwareRecords(db)
    hardware_service = None
    if settings.hardware_portal_token:
        hardware_service = Hardware(
            hardware_records,
            users,
            audit,
            hydra,
            PasskeyWebAuthn(
                urlsplit(settings.portal_origin).hostname or "", settings.portal_origin
            ),
            VaultCardKeys(vault, settings.hardware_vault_mount) if vault else None,
            UltralightC() if settings.hardware_reader_token else None,
        )
    consent_service = ConsentService(
        hydra=hydra,
        users=users,
        audit=audit,
        claims=ClaimsService(),
        remember=settings.remember_consent_seconds > 0,
        remember_for=settings.remember_consent_seconds,
        sandbox_access=portal_records,
        actions=MongoAppActions(db),
        docs_client_id=settings.docs_client_id,
        cli_client_id=settings.cli_client_id,
        portal_client_id=settings.portal_client_id,
    )
    limiter = RedisAttemptLimiter(redis, settings.rate_limits)
    login_service = LoginService(
        hydra=hydra,
        users=users,
        attempts=attempts_repo,
        audit=audit,
        registry=registry,
        policy=policy,
        publisher=RedisRequestPublisher(redis, secret, settings.requests_stream),
        limiter=limiter,
        remember=settings.remember_login,
        remember_for=settings.remember_login_seconds,
        consent=consent_service,
    )
    services = Services(
        login=login_service,
        consent=consent_service,
        device=DeviceService(
            hydra=hydra, audit=audit, requests=RedisDeviceRequests(redis), limiter=limiter
        ),
        logout=LogoutService(hydra=hydra),
    )
    first_party = frozenset({settings.docs_client_id, settings.cli_client_id})
    portal_login = PortalLogin(
        portal_records,
        hydra,
        users,
        audit,
        attempts_repo,
        remember=settings.remember_login,
        remember_for=settings.remember_login_seconds,
        hardware=hardware_records if hardware_service else None,
        face_enabled=settings.face_signin_enabled,
        first_party=first_party,
    )
    qr_login = QRLogin(
        db["auth_qr"],
        hydra,
        users,
        audit,
        portal_login.hardware,
        attempts_repo,
        portal_records if settings.face_signin_enabled else None,
        first_party,
    )
    return services, portal_login, qr_login, hardware_service, secret


def _start_results_consumer(
    settings: Settings, redis: Redis, services: Services, secret: bytes
) -> asyncio.Task[None]:
    consumer = ResultsConsumer(
        redis,
        stream=settings.results_stream,
        group=settings.results_group,
        consumer=settings.results_consumer,
        handler=lambda raw: handle_result(services.login, secret, raw),
    )
    return asyncio.create_task(consumer.run(), name="auth-results-consumer")


async def _stop_results_consumer(task: asyncio.Task[None]) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


def _build_issuance_keys(
    settings: Settings, db: AsyncDatabase[dict[str, Any]], vault: httpx.AsyncClient
) -> IssuanceKeys | None:
    """Return the issuance key service when its portal token is configured."""
    if not settings.issuance_portal_token.get_secret_value():
        return None
    return IssuanceKeys(
        db,
        VaultCardKeys(vault, settings.hardware_vault_mount),
        frozenset(settings.issuance_admin_ids.replace(",", " ").split()),
    )


def create_app(settings: Settings | None = None) -> FastAPI:  # noqa: PLR0915
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        mongo = create_client(settings.mongo_uri)
        redis = Redis.from_url(settings.redis_url, decode_responses=True)
        db = mongo[settings.mongo_db_name]
        async with (
            httpx.AsyncClient(
                base_url=settings.hydra_admin_url, timeout=settings.hydra_timeout_seconds
            ) as http,
            httpx.AsyncClient(
                base_url=settings.hardware_vault_url,
                headers={"X-Vault-Token": settings.hardware_vault_token.get_secret_value()},
                trust_env=False,
            ) as vault,
        ):
            await ensure_indexes(db, settings.attempt_retention_seconds)
            services, portal_login, qr_login, hardware_service, secret = build_services(
                settings, db, redis, http, vault if settings.hardware_vault_url else None
            )
            app.state.portal_login = portal_login
            app.state.qr = qr_login
            app.state.terminals = db["terminals"]
            app.state.terminal = TerminalLogin(
                db["auth_qr"],
                qr_login.users,
                qr_login.audit,
                qr_login.hardware,
                settings.terminal_public_origin,
                qr_login.faces,
            )
            app.state.hardware = hardware_service
            app.state.issuance_keys = _build_issuance_keys(settings, db, vault)
            app.state.services = services
            app.state.hydra_public = (
                httpx.AsyncClient(
                    base_url=settings.hydra_internal_public_url,
                    timeout=settings.hydra_timeout_seconds,
                )
                if settings.hydra_internal_public_url
                else None
            )
            app.state.mongo = mongo
            app.state.redis = redis
            task = _start_results_consumer(settings, redis, services, secret)
            try:
                yield
            finally:
                await _stop_results_consumer(task)
                if app.state.hydra_public:
                    await app.state.hydra_public.aclose()
                await redis.aclose()
                await mongo.close()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
        docs_url="/docs" if settings.docs_visible else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.docs_visible else None,
    )
    app.state.settings = settings
    app.state.geoip = GeoIP(settings.geoip_database_path)

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        supplied = request.headers.get("X-Request-ID", "")
        request_id = supplied if REQUEST_ID_RE.fullmatch(supplied) else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        client_token = client_var.set(
            (client_ip(request) or None, request.headers.get("user-agent"))
        )
        started = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            request_id_var.reset(token)
            client_var.reset(client_token)
        response.headers["X-Request-ID"] = request_id
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        # Static files have no versioned names: revalidate, so a release never mixes old
        # styles with new pages.
        static = request.url.path.startswith("/auth/static/")
        response.headers.setdefault("Cache-Control", "no-cache" if static else "no-store")
        if settings.cookie_secure:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=63072000; includeSubDomains"
            )
        logger.info(
            "request",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            },
        )
        return response

    @app.get("/auth", include_in_schema=False)
    async def auth_home(request: Request) -> Response:
        return render(request, "auth_home.html")

    @app.get("/auth/error", include_in_schema=False)
    async def oauth_error(request: Request, error: str = "") -> Response:
        """Hydra's `urls.error`. The description is caller-influenced text, so it is not shown."""
        code = error if OAUTH_ERROR_RE.fullmatch(error) else ""
        return render(request, "error.html", status_code=400, message_key="error_oauth", code=code)

    register_problem_handlers(app)
    app.mount("/auth/static", StaticFiles(directory=BASE / "static"), name="static")
    app.include_router(health.router)
    for router in (
        attempts.router,
        login.router,
        qr.router,
        terminal.router,
        hardware.router,
        issuance_keys.router,
        confirm.router,
        portal.router,
        scopes.router,
        consent.router,
        device.router,
        logout.router,
    ):
        app.include_router(router, prefix="/auth")
    app.include_router(device_authorization.router)
    return app


app = create_app()
