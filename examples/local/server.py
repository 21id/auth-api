"""Loopback demo. Real Hydra and production consent. Synthetic identity in memory."""  # noqa: INP001

import base64
import hashlib
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from io import BytesIO
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from typing import TYPE_CHECKING, Annotated, Any, Self, cast
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import mongomock
import uvicorn
from bson import ObjectId
from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from jinja2 import ChoiceLoader, FileSystemLoader
from PIL import Image, ImageDraw
from pydantic import SecretStr
from starlette.middleware.trustedhost import TrustedHostMiddleware
from web21 import sessions
from web21.cards import configure, indexes, issue
from web21.main import app as portal

from app.api.problems import register_problem_handlers
from app.api.routers import consent, hardware, qr, scopes
from app.api.routers import portal as portal_routes
from app.api.web import BASE, client_icon, render, require_csrf, templates
from app.application.claims import ClaimsService
from app.application.consent import ConsentService
from app.application.hardware import Hardware
from app.application.portal import PortalLogin
from app.application.ports import client_domain
from app.application.qr import QRLogin
from app.config import Settings
from app.domain.signing import derive_key
from app.infrastructure.geoip import GeoIP
from app.infrastructure.hardware_cards import UltralightC, VaultCardKeys
from app.infrastructure.hydra import HydraAdminClient
from app.infrastructure.mongo import user_from_document
from app.infrastructure.mongo_hardware import MongoHardwareRecords
from app.infrastructure.mongo_portal import MongoPortalRecords
from app.infrastructure.webauthn import PasskeyWebAuthn

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from pymongo.asynchronous.database import AsyncDatabase
    from starlette.types import ASGIApp, Receive, Scope, Send

    from app.application.qr import QRRecords
    from app.domain.user import UserView

ROOT = Path(__file__).resolve().parents[3]
DIST = ROOT / "web-app/frontend/dist"
ADMIN = "http://127.0.0.1:4445"
ISSUER = "http://127.0.0.1:4444"
ORIGIN = "http://localhost:8765"
INTERNAL = "http://127.0.0.1:8765"
CLIENT = "00000000-0000-4000-8000-000000000021"
SCOPES = ["openid", "profile", "s21:campus", "email"]
SITE = "http://127.0.0.1:9999"
settings = Settings(
    _env_file=Path(__file__).parent / ".vault-local/auth.env",
    environment="test",
    session_secret=secrets.token_hex(32),
    hydra_public_url=ISSUER,
    portal_origin=ORIGIN,
)
if not settings.hardware_portal_token:
    settings = settings.model_copy(
        update={"hardware_portal_token": SecretStr(secrets.token_urlsafe(48))}
    )
db = mongomock.MongoClient(tz_aware=True).demo


class DemoSession:
    """Serialize demo issuance; mongomock does not implement transactions."""

    lock = Lock()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        pass

    def with_transaction(self, callback: Callable[[None], Any]) -> Any:  # noqa: ANN401
        with self.lock:
            return callback(None)


db.client.start_session = DemoSession  # type: ignore[method-assign]
indexes(db)
uid = ObjectId("665f1c2ab1c2d3e4f5a6b7c8")
student = {
    "_id": uid,
    "nickname": "alex",
    "name": "Alex",
    "surname": "Sample",
    "campus": {"short_name": "Tashkent"},
    "wave_name": "24_03_TAS",
    "personal_email": "alex@example.org",
    "is_verified": True,
    "telegram_id": 42,
}
db.user.insert_one(student)
configure(db, "Tashkent", "TAS", "24_03_TAS", 3)
issue(db, student, None)
sessions.COOKIE = "demo_session"  # ty: ignore[invalid-assignment]  # Loopback HTTP uses a demo cookie.
portal.state.db = db
portal.state.hydra = httpx.Client(base_url=ADMIN)
portal.state.synthetic_demo = True
portal.state.otp_secret = secrets.token_bytes(32)


class MemoryPhotos:
    def __init__(self) -> None:
        self.photos: dict[str, bytes] = {}

    def put_object(self, *, Key: str, Body: bytes, **_options: str) -> None:  # noqa: N803 - S3 keywords
        self.photos[Key] = Body

    def get_object(self, *, Key: str, **_options: str) -> dict[str, BytesIO]:  # noqa: N803
        return {"Body": BytesIO(self.photos[Key])}

    def delete_object(self, **kwargs: str) -> None:
        self.photos.pop(kwargs["Key"], None)

    def generate_presigned_url(
        self,
        _method: str,
        *,
        Params: dict[str, str],  # noqa: N803 - S3 keyword
        **_options: int,
    ) -> str:
        data = self.photos[Params["Key"]]
        return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")


portal.state.s3 = MemoryPhotos()
portal.state.settings = SimpleNamespace(
    bot_username="demo",
    s3_bucket="memory",
    auth_internal=INTERNAL,
    global_admin_ids=str(uid),
    hardware_portal_token=settings.hardware_portal_token.get_secret_value(),
)
atlas_icon = Image.new("RGB", (160, 160), "#0c8ce9")
ImageDraw.Draw(atlas_icon).line(
    [(28, 128), (80, 27), (132, 128), (80, 106), (28, 128), (80, 27), (80, 106)],
    fill="white",
    width=9,
    joint="curve",
)
icon_bytes = BytesIO()
atlas_icon.save(icon_bytes, format="JPEG")
portal.state.s3.put_object(Key="atlas.jpg", Body=icon_bytes.getvalue())
db.web_apps.insert_one(
    {
        "_id": CLIENT,
        "owner": uid,
        "name": "Campus Atlas",
        "description": "Local OAuth demonstration",
        "icon": "atlas.jpg",
        "scopes": SCOPES,
        "domain": urlsplit(SITE).hostname,
        "url": SITE + "/",
        "redirect_uri": SITE + "/",
        "status": "approved",
        "client_id": CLIENT,
    }
)
hydra = HydraAdminClient(
    httpx.AsyncClient(base_url=ADMIN),
    derive_key(settings.session_secret.get_secret_value().encode(), b"sandbox-subject"),
)


class Users:
    async def get_by_id(self, user_id: str) -> UserView | None:
        if not ObjectId.is_valid(user_id):
            return None
        subject = ObjectId(user_id)
        row = db.user.find_one({"_id": subject})
        if not row:
            return None
        return user_from_document({**row, **(db.web_profiles.find_one({"_id": subject}) or {})})

    async def get_by_login(self, login: str) -> UserView | None:
        row = db.user.find_one({"nickname": login}, {"_id": 1})
        return await self.get_by_id(str(row["_id"])) if row else None


class Audit:
    async def record(self, event: str, **fields: object) -> None:
        db.audit.insert_one({"at": datetime.now(UTC), "event": event, **fields})


class Records:
    def __init__(self, collection: str) -> None:
        self._collection = db[collection]

    def __getattr__(self, name: str) -> Callable[..., Awaitable[object]]:
        async def operation(*args: object, **kwargs: object) -> object:
            return getattr(self._collection, name)(*args, **kwargs)

        return operation

    def find(self, *args: object, **kwargs: object) -> Cursor:
        return Cursor(self._collection.find(*args, **kwargs))


class Cursor:
    def __init__(self, cursor: Any) -> None:  # noqa: ANN401 - mongomock cursor
        self._cursor = cursor

    def sort(self, field: str | list[tuple[str, int]], direction: int | None = None) -> Self:
        if direction is None:
            self._cursor.sort(field)
        else:
            self._cursor.sort(field, direction)
        return self

    def limit(self, limit: int) -> Self:
        self._cursor.limit(limit)
        return self

    async def __aiter__(self) -> AsyncIterator[dict[str, Any]]:
        for row in self._cursor:
            yield row


class MemoryDatabase:
    def __getattr__(self, name: str) -> Records:
        return Records(name)


class PortalRoutes:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        handler = (
            portal if scope["type"] == "http" and scope["path"].startswith("/api/") else self.app
        )
        await handler(scope, receive, send)


app = FastAPI(docs_url=None, openapi_url=None)
app.add_middleware(PortalRoutes)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
app.state.synthetic_demo = True
app.state.db = db
app.state.settings = settings
app.state.geoip = GeoIP()
# Only the demo adapts the synchronous in-memory collection to the async interface.
async_db = cast("AsyncDatabase[dict[str, Any]]", MemoryDatabase())
portal_records = MongoPortalRecords(async_db)
hardware_records = MongoHardwareRecords(async_db)
vault = (
    httpx.AsyncClient(
        base_url=settings.hardware_vault_url,
        headers={"X-Vault-Token": settings.hardware_vault_token.get_secret_value()},
        trust_env=False,
    )
    if settings.hardware_vault_url
    else None
)
app.state.hardware = Hardware(
    hardware_records,
    Users(),
    Audit(),
    PasskeyWebAuthn(urlsplit(ORIGIN).hostname or "", ORIGIN),
    VaultCardKeys(vault, settings.hardware_vault_mount) if vault else None,
    UltralightC() if settings.hardware_reader_token else None,
)
app.state.portal_login = PortalLogin(
    portal_records, hydra, Users(), Audit(), hardware=hardware_records
)
app.state.qr = QRLogin(
    cast("QRRecords", Records("auth_qr")), hydra, Users(), Audit(), hardware_records
)


async def no_chat_consent(*_args: object, **_kwargs: object) -> None:
    """Skip chat consent: the demo has no bot, so it is always asked on the page."""


app.state.services = SimpleNamespace(
    login=SimpleNamespace(chat_consent=no_chat_consent),
    consent=ConsentService(
        hydra=hydra,
        users=Users(),
        audit=Audit(),
        claims=ClaimsService(),
        remember=False,
        remember_for=0,
        sandbox_access=portal_records,
    ),
)
register_problem_handlers(app)
app.include_router(qr.router, prefix="/auth")
app.include_router(hardware.router, prefix="/auth")
app.include_router(portal_routes.router, prefix="/auth")
app.include_router(scopes.router, prefix="/auth")
app.include_router(consent.router, prefix="/auth")
app.mount("/auth/static", StaticFiles(directory=BASE / "static"))
app.mount("/assets", StaticFiles(directory=DIST / "assets"))

templates.env.loader = ChoiceLoader(
    [FileSystemLoader(BASE / "templates"), FileSystemLoader(Path(__file__).parent)]
)


@app.get("/auth/login")
async def login(request: Request, login_challenge: str) -> Response:
    entry = await hydra.get_login(login_challenge)
    response = render(
        request,
        "demo_login.html",
        challenge=entry.challenge,
        client_id=entry.client.id,
        client_name=entry.client.name,
        domain=client_domain(entry.request_url, entry.client),
        icon=client_icon(entry.client.id),
        portal_links=portal_routes.signin_links(
            entry.challenge,
            entry.request_url,
            passkey=True,
            id_card=bool(settings.hardware_reader_token),
        ),
    )
    await portal_routes.bind_portal(request, response, login_challenge)
    return response


@app.post("/auth/login", dependencies=[Depends(require_csrf)])
async def accept(login_challenge: Annotated[str, Form()]) -> RedirectResponse:
    url = await hydra.accept_login(
        login_challenge, subject=str(uid), amr=["demo"], acr="", remember=False, remember_for=0
    )
    return RedirectResponse(url, 303)


@app.get("/{path:path}")
async def page(request: Request, path: str) -> FileResponse:
    file = path if path in {"21.svg", "card-front.svg", "card-back.svg"} else "index.html"
    response = FileResponse(DIST / file)
    if file == "index.html" and path != "signin" and not sessions.session(request):
        secret = secrets.token_urlsafe(32)
        db.web_devices.insert_one(
            {
                "_id": str(uuid4()),
                "members": {str(uid): 42},
                "main": str(uid),
                "secret": hashlib.sha256(secret.encode()).hexdigest(),
                "label": "Demo browser",
                "last_seen": datetime.now(UTC),
                "expires": datetime.now(UTC) + timedelta(days=1),
            }
        )
        response.set_cookie(sessions.COOKIE, secret, secure=True, httponly=True, samesite="lax")
    return response


if __name__ == "__main__":
    client = {
        "client_id": CLIENT,
        "client_name": "Campus Atlas",
        "scope": " ".join(SCOPES),
        "grant_types": ["authorization_code"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
        "redirect_uris": [SITE + "/"],
        "allowed_cors_origins": [SITE],
    }
    response = httpx.post(ADMIN + "/admin/clients", json=client)
    if response.status_code == HTTPStatus.CONFLICT:
        response = httpx.put(ADMIN + "/admin/clients/" + CLIENT, json=client)
    response.raise_for_status()
    uvicorn.run(app, host="127.0.0.1", port=8765, access_log=False)
