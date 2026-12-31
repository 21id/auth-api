"""Student portal verification return endpoint."""

import secrets
from typing import Annotated
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import APIRouter, Form, Request, Response

from app.api.web import redirect, settings_of, valid_csrf_cookie
from app.application.portal import BINDING_LIFETIME, PortalLogin
from app.domain.errors import BindingError

router = APIRouter(prefix="/portal", include_in_schema=False)


def _cookie_name(request: Request) -> str:
    return "__Host-21id_portal" if settings_of(request).cookie_secure else "21id_portal"


async def bind_portal(request: Request, response: Response, challenge: str) -> None:
    portal: PortalLogin | None = getattr(request.app.state, "portal_login", None)
    if portal is None:
        return
    name = _cookie_name(request)
    value = request.cookies.get(name)
    if value is None or not valid_csrf_cookie(value):
        value = secrets.token_urlsafe(32)
    await portal.bind(challenge, value)
    response.set_cookie(
        name,
        value,
        max_age=BINDING_LIFETIME,
        httponly=True,
        secure=settings_of(request).cookie_secure,
        samesite="lax",
        path="/",
    )


def signin_links(
    challenge: str,
    request_url: str,
    *,
    face: bool = False,
    passkey: bool = False,
    id_card: bool = False,
) -> dict[str, str]:
    form = {"challenge": challenge}
    prompts = parse_qs(urlsplit(request_url).query).get("prompt", [])
    if any("login" in value.split() for value in prompts):
        form["switch"] = "1"
    methods = ["telegram", "email"]
    if face:
        methods.append("face")
    if passkey:
        methods.append("passkey")
    if id_card:
        methods.append("id_card")
    return {method: "/signin?" + urlencode({**form, "method": method}) for method in methods}


@router.post("/complete")
async def complete(
    request: Request, token: Annotated[str, Form(pattern=r"^[A-Za-z0-9_-]{43}$")]
) -> Response:
    origin = request.headers.get("origin")
    same_origin = request.headers.get("sec-fetch-site") == "same-origin"
    if origin != settings_of(request).portal_origin and not (
        origin in {None, "null"} and same_origin
    ):
        raise BindingError
    service: PortalLogin = request.app.state.portal_login
    return redirect(await service.complete(token, request.cookies.get(_cookie_name(request))))


async def photo_of(request: Request, subject: str) -> str:
    portal: PortalLogin | None = getattr(request.app.state, "portal_login", None)
    return await portal.photo(subject) if portal else ""
