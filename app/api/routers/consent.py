"""Hydra consent handler."""

from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Request, Response

from app.api.deps import ServicesDep
from app.api.routers.portal import photo_of
from app.api.ua import device_hint
from app.api.web import (
    BINDING_COOKIE,
    account_restart,
    client_icon,
    language,
    redirect,
    render,
    require_csrf,
    restartable,
    settings_of,
)
from app.application.consent import ConsentPrompt

router = APIRouter(prefix="/consent", tags=["consent"], include_in_schema=False)


def _complaint_url(request: Request, client_id: str, account_language: str | None) -> str:
    base = settings_of(request).complaint_url
    if not base:
        return ""
    sep = "&" if "?" in base else "?"
    lang = language(request, account_language)
    return base + sep + urlencode({"client_id": client_id, "lang": lang})


def _login_cookie(request: Request) -> str:
    return "__Host-21id_login" if settings_of(request).cookie_secure else "21id_login"


@router.get("")
async def consent_page(request: Request, consent_challenge: str, services: ServicesDep) -> Response:
    login_session = await services.consent.login_session(consent_challenge)
    response = await _answer(request, consent_challenge, services)
    settings = settings_of(request)
    if settings.remember_login and login_session:
        # The portal shares this host: signing out there ends this login session in Hydra.
        response.set_cookie(
            _login_cookie(request),
            login_session,
            max_age=settings.remember_login_seconds,
            httponly=True,
            secure=settings.cookie_secure,
            samesite="lax",
            path="/",
        )
    return response


async def _answer(request: Request, consent_challenge: str, services: ServicesDep) -> Response:
    hint = device_hint(request.headers.get("user-agent"))
    # The student may already have answered in Telegram while signing in.
    if url := await services.login.chat_consent(
        consent_challenge, request.cookies.get(BINDING_COOKIE), device_hint=hint
    ):
        return redirect(url)
    result = await services.consent.begin(consent_challenge, device_hint=hint)
    if not isinstance(result, ConsentPrompt):
        return redirect(result.url)
    client = result.consent.client
    return render(
        request,
        "consent.html",
        challenge=consent_challenge,
        client=client,
        can_switch=restartable(result.consent.request_url),
        domain=result.domain,
        app=result.app,
        locked=result.locked,
        optional=result.optional,
        actions=result.actions,
        ongoing=result.ongoing,
        first_party=result.first_party,
        user=result.user,
        account_language=result.user.language,
        login=result.user.login,
        icon=client_icon(client.id) if result.app.icon else "",
        photo=await photo_of(request, result.user.id),
        complaint_url=_complaint_url(request, client.id, result.user.language),
    )


@router.post("", dependencies=[Depends(require_csrf)])
async def consent_submit(
    request: Request,
    services: ServicesDep,
    consent_challenge: Annotated[str, Form()],
    action: Annotated[Literal["accept", "cancel", "switch"], Form()],
    scope: Annotated[list[str] | None, Form()] = None,
) -> Response:
    if action == "switch":
        return account_restart(request, await services.consent.request_url(consent_challenge))
    if action == "cancel":
        return redirect(await services.consent.reject(consent_challenge))
    return redirect(
        await services.consent.accept(
            consent_challenge,
            scope or [],
            device_hint=device_hint(request.headers.get("user-agent")),
        )
    )
