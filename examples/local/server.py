"""Loopback demo. Real Hydra and production consent. Synthetic identity in memory."""  # noqa: INP001

import base64
import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Annotated, cast
from uuid import uuid4

import httpx
import mongomock
import uvicorn
from bson import ObjectId
from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from jinja2 import ChoiceLoader, FileSystemLoader
from starlette.middleware.trustedhost import TrustedHostMiddleware
from web21 import sessions
from web21.cards import configure, indexes, issue
from web21.main import app as portal

from app.api.routers import consent, qr
from app.api.web import BASE, render, require_csrf, templates
from app.application.claims import ClaimsService
from app.application.consent import ConsentService
from app.application.qr import QRLogin
from app.config import Settings
from app.infrastructure.hydra import HydraAdminClient
from app.infrastructure.mongo import user_from_document

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from starlette.types import ASGIApp, Receive, Scope, Send

    from app.application.qr import QRRecords
    from app.domain.user import UserView

ROOT = Path(__file__).resolve().parents[3]
DIST = ROOT / "web-app/frontend/dist"
ADMIN = "http://127.0.0.1:4445"
CLIENT = "00000000-0000-4000-8000-000000000021"
db = mongomock.MongoClient(tz_aware=True).demo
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


class MemoryPhotos:
    def __init__(self) -> None:
        self.photos: dict[str, bytes] = {}

    def put_object(self, *, Key: str, Body: bytes, **_options: str) -> None:  # noqa: N803 - S3 keywords
        self.photos[Key] = Body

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
portal.state.settings = SimpleNamespace(bot_username="demo", s3_bucket="memory")
hydra = HydraAdminClient(httpx.AsyncClient(base_url=ADMIN))


class Users:
    async def get_by_id(self, user_id: str) -> UserView | None:
        if user_id != str(uid):
            return None
        return user_from_document({**student, **(db.web_profiles.find_one({"_id": uid}) or {})})

    async def get_by_login(self, login: str) -> UserView | None:
        return await self.get_by_id(str(uid)) if login == student["nickname"] else None


class Audit:
    async def record(self, event: str, **fields: object) -> None:
        db.audit.insert_one({"at": datetime.now(UTC), "event": event, **fields})


class Records:
    def __getattr__(self, name: str) -> Callable[..., Awaitable[object]]:
        async def operation(*args: object, **kwargs: object) -> object:
            return getattr(db.auth_qr, name)(*args, **kwargs)

        return operation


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
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])
app.state.synthetic_demo = True
app.state.db = db
app.state.settings = Settings(
    _env_file=None, environment="test", session_secret=secrets.token_hex(32)
)
# Only the demo adapts the synchronous in-memory collection to the async interface.
app.state.qr = QRLogin(cast("QRRecords", Records()), hydra, Users(), Audit())
app.state.services = SimpleNamespace(
    consent=ConsentService(
        hydra=hydra,
        users=Users(),
        audit=Audit(),
        claims=ClaimsService(),
        remember=False,
        remember_for=0,
    )
)
app.include_router(qr.router, prefix="/auth")
app.include_router(consent.router, prefix="/auth")
app.mount("/auth/static", StaticFiles(directory=BASE / "static"))
app.mount("/assets", StaticFiles(directory=DIST / "assets"))

templates.env.loader = ChoiceLoader(
    [FileSystemLoader(BASE / "templates"), FileSystemLoader(Path(__file__).parent)]
)


@app.get("/auth/login")
async def login(request: Request, login_challenge: str) -> Response:
    entry = await hydra.get_login(login_challenge)
    return render(
        request,
        "demo_login.html",
        challenge=entry.challenge,
        client_id=CLIENT,
        client_name=entry.client.name,
        domain="127.0.0.1",
    )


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
    if not sessions.session(request):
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
        "scope": "openid profile s21:campus email",
        "grant_types": ["authorization_code"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
        "redirect_uris": ["http://127.0.0.1:9999/"],
        "allowed_cors_origins": ["http://127.0.0.1:9999"],
    }
    response = httpx.post(ADMIN + "/admin/clients", json=client)
    if response.status_code != HTTPStatus.CONFLICT:
        response.raise_for_status()
    uvicorn.run(app, host="127.0.0.1", port=8765, access_log=False)
