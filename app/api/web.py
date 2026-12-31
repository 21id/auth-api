"""Server-rendered pages: Jinja environment, language, CSRF and cookie helpers."""

import hashlib
import hmac
import re
import secrets
from pathlib import Path
from typing import Annotated
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import Cookie, Form, HTTPException, Request, status
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from app.api.i18n import pick_language, translate
from app.config import Settings
from app.domain.errors import DeviceRestartRequiredError, UpstreamError
from app.domain.signing import derive_key

BASE = Path(__file__).parent
templates = Jinja2Templates(directory=BASE / "templates")

CSRF_COOKIE = "csrf"
LANG_COOKIE = "lang"
BINDING_COOKIE = "attempt_binding"
BINDING_MAX_AGE = 900


def settings_of(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


_CSRF_COOKIE_RE = re.compile(r"[A-Za-z0-9_-]{43}")


def valid_csrf_cookie(value: str | None) -> bool:
    """Cookies we issue are token_urlsafe(32); anything else is attacker-chosen input."""
    return value is not None and _CSRF_COOKIE_RE.fullmatch(value) is not None


def csrf_token(settings: Settings, cookie_value: str) -> str:
    key = derive_key(settings.session_secret.get_secret_value().encode(), b"csrf")
    return hmac.new(key, cookie_value.encode(), hashlib.sha256).hexdigest()


def language(request: Request, account_language: str | None = None) -> str:
    return pick_language(
        request.query_params.get("lang"),
        request.cookies.get(LANG_COOKIE),
        request.headers.get("accept-language"),
        account=account_language,
    )


def render(
    request: Request,
    name: str,
    *,
    status_code: int = 200,
    account_language: str | None = None,
    **context: object,
) -> Response:
    """`account_language` is what a known student chose in 21ID; it beats the browser's."""
    settings = settings_of(request)
    lang = language(request, account_language)
    csrf_cookie = request.cookies.get(CSRF_COOKIE)
    new_cookie = None
    if csrf_cookie is None or not valid_csrf_cookie(csrf_cookie):
        new_cookie = secrets.token_urlsafe(32)
        csrf_cookie = new_cookie
    context.update(
        lang=lang,
        t=lambda key, **values: translate(lang, key, **values),
        csrf_token=csrf_token(settings, csrf_cookie),
    )
    response = templates.TemplateResponse(request, name, context, status_code=status_code)
    if new_cookie is not None:
        set_cookie(response, settings, CSRF_COOKIE, new_cookie)
    if "lang" in request.query_params and lang != request.cookies.get(LANG_COOKIE):
        set_cookie(response, settings, LANG_COOKIE, lang, max_age=31_536_000)
    return response


def set_cookie(
    response: Response, settings: Settings, name: str, value: str, *, max_age: int | None = None
) -> None:
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/auth",
    )


def redirect(url: str, *, status_code: int = status.HTTP_303_SEE_OTHER) -> RedirectResponse:
    return RedirectResponse(url, status_code=status_code)


async def require_csrf(
    request: Request,
    csrf_field: Annotated[str, Form(alias="csrf_token")],
    csrf_cookie: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
) -> None:
    expected = (
        csrf_token(settings_of(request), csrf_cookie)
        if csrf_cookie is not None and valid_csrf_cookie(csrf_cookie)
        else None
    )
    if (
        expected is None
        or not csrf_field.isascii()
        or not hmac.compare_digest(expected, csrf_field)
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid CSRF token")


def restartable(request_url: str) -> bool:
    """Tell an app's request, which can be sent again, from a device code, which is spent."""
    return urlsplit(request_url).path != "/oauth2/device/verify"


def account_restart(request: Request, request_url: str) -> RedirectResponse:
    if not restartable(request_url):
        raise DeviceRestartRequiredError
    settings = settings_of(request)
    issuer = urlsplit(settings.hydra_public_url)
    original = urlsplit(request_url)
    if (
        original.scheme != issuer.scheme
        or original.netloc != issuer.netloc
        or original.path != "/oauth2/auth"
        or original.fragment
    ):
        msg = "unexpected Hydra authorization URL"
        raise UpstreamError(msg)
    params = [
        (key, value)
        for key, value in parse_qsl(original.query, keep_blank_values=True)
        if key != "prompt"
    ]
    params.append(("prompt", "login"))
    return redirect(urlunsplit(original._replace(query=urlencode(params))))


def client_icon(client_id: str) -> str:
    """Only the portal may serve app icons. Never fetch a URL from client metadata."""
    if re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", client_id):
        return f"/api/icons/{client_id}"
    return ""
