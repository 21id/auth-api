"""Hydra login handler: login -> attempt page -> (poll | code) -> complete."""

import hashlib
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import APIRouter, Cookie, Depends, Form, Request, Response

from app.api.context import request_context
from app.api.deps import ServicesDep, get_services
from app.api.routers.portal import bind_portal, photo_of, signin_links
from app.api.web import (
    BINDING_COOKIE,
    BINDING_MAX_AGE,
    account_restart,
    client_icon,
    redirect,
    render,
    require_csrf,
    restartable,
    set_cookie,
    settings_of,
)
from app.application.login import LoginPrompt
from app.domain.attempt import AttemptStatus, FailReason

router = APIRouter(prefix="/login", tags=["login"], include_in_schema=False)

Binding = Annotated[str | None, Cookie(alias=BINDING_COOKIE)]

# Set by the portal on this host. Its presence only decides where to ask; the portal checks it.
PORTAL_SESSION_COOKIE = "__Host-21id"
# The challenge whose methods page was already asked for in this browser.
ASKED_COOKIE = "signin_asked"


def _asked(challenge: str) -> str:
    return hashlib.sha256(challenge.encode()).hexdigest()


def _use_portal_session(request: Request, prompt: LoginPrompt) -> bool:
    """Send a signed-in browser to the portal once, unless the app wants a new proof."""
    login = prompt.login
    url = urlsplit(login.request_url)
    params = parse_qs(url.query, keep_blank_values=True)
    asked = {value for item in params.get("prompt", []) for value in item.split()}
    return (
        PORTAL_SESSION_COOKIE in request.cookies
        and request.cookies.get(ASKED_COOKIE) != _asked(login.challenge)
        and not login.skip
        and login.client.id != settings_of(request).portal_client_id
        and url.path == "/oauth2/auth"
        and asked <= {"consent"}
        and "max_age" not in params
    )


def _mark_asked(request: Request, response: Response, challenge: str) -> None:
    set_cookie(
        response, settings_of(request), ASKED_COOKIE, _asked(challenge), max_age=BINDING_MAX_AGE
    )


_TELEGRAM_METHODS = ("tg_push", "otp_telegram")

_FAIL_KEYS = {
    FailReason.WRONG_NUMBER: "failed_wrong_number",
    FailReason.TIMEOUT: "failed_timeout",
    FailReason.TOO_MANY_TRIES: "failed_too_many",
    FailReason.NOT_ME: "failed_locked",
    FailReason.DENIED: "failed_denied",
}


async def _prompt_page(request: Request, prompt: LoginPrompt) -> Response:
    user = prompt.user
    settings = settings_of(request)
    client_id = prompt.login.client.id
    app = await get_services(request).consent.app_profile(client_id)
    response = render(
        request,
        "login.html",
        challenge=prompt.login.challenge,
        client_id=prompt.login.client.id,
        client_name=prompt.login.client.name,
        icon=client_icon(client_id) if app.icon else "",
        portal_links=signin_links(
            prompt.login.challenge,
            prompt.login.request_url,
            face=settings.face_signin_enabled,
            passkey=bool(settings.hardware_portal_token),
            id_card=bool(settings.hardware_reader_token),
        ),
        remembered=prompt.login.skip,
        can_switch=restartable(prompt.login.request_url),
        # The portal's own sign-in has no app to cancel back to.
        is_portal=prompt.login.client.id == settings.portal_client_id,
        user=user,
        account_language=user.language if user else None,
        photo=await photo_of(request, user.id) if user else "",
        domain=prompt.domain,
    )
    await bind_portal(request, response, prompt.login.challenge)
    return response


@router.get("")
async def login_page(request: Request, login_challenge: str, services: ServicesDep) -> Response:
    result = await services.login.begin(login_challenge)
    if isinstance(result, LoginPrompt):
        if _use_portal_session(request, result):
            response = redirect("/signin?" + urlencode({"challenge": login_challenge}))
            _mark_asked(request, response, login_challenge)
            await bind_portal(request, response, login_challenge)
            return response
        return await _prompt_page(request, result)
    return redirect(result.url)


@router.post("", dependencies=[Depends(require_csrf)])
async def login_submit(
    request: Request,
    services: ServicesDep,
    login_challenge: Annotated[str, Form()],
    login: Annotated[str, Form(max_length=64)],
    binding: Binding = None,
) -> Response:
    flow = await services.login.submit_login(
        login_challenge,
        login,
        context=request_context(request),
        locale="",
        binding_token=binding,
    )
    response = redirect(f"/auth/login/attempt/{flow.attempt.id}")
    set_cookie(
        response, settings_of(request), BINDING_COOKIE, flow.binding_token, max_age=BINDING_MAX_AGE
    )
    return response


@router.post("/switch", dependencies=[Depends(require_csrf)])
async def switch_account(
    request: Request, services: ServicesDep, login_challenge: Annotated[str, Form()]
) -> Response:
    return account_restart(request, await services.login.request_url(login_challenge))


@router.post("/cancel", dependencies=[Depends(require_csrf)])
async def cancel(services: ServicesDep, login_challenge: Annotated[str, Form()]) -> Response:
    """Return to the app without signing in."""
    return redirect(await services.login.cancel(login_challenge))


@router.post("/remembered", dependencies=[Depends(require_csrf)])
async def continue_remembered(
    services: ServicesDep, login_challenge: Annotated[str, Form()]
) -> Response:
    return redirect(await services.login.continue_remembered(login_challenge))


@router.get("/attempt/{attempt_id}")
async def attempt_page(
    request: Request,
    attempt_id: str,
    services: ServicesDep,
    binding: Binding = None,
    wrong: int = 0,
) -> Response:
    view = await services.login.status(attempt_id, binding)
    attempt = view.attempt
    if attempt.redirect_url:
        return redirect(attempt.redirect_url)
    remaining = max(0, int((attempt.expires_at - datetime.now(UTC)).total_seconds()))
    telegram_link = ""
    if view.attempt.status is AttemptStatus.PENDING and attempt.method in _TELEGRAM_METHODS:
        url = await services.login.request_url(attempt.login_challenge)
        telegram_link = signin_links(attempt.login_challenge, url)["telegram"]
    return render(
        request,
        "attempt.html",
        attempt=attempt,
        is_push=attempt.method == "tg_push",
        origin=attempt.context,
        consent_mode=attempt.consent_mode,
        is_pending=attempt.status is AttemptStatus.PENDING,
        is_approved=attempt.status is AttemptStatus.APPROVED,
        is_locked=attempt.status is AttemptStatus.LOCKED,
        fail_key=_FAIL_KEYS.get(attempt.fail_reason) if attempt.fail_reason else None,
        fallbacks=view.fallbacks,
        telegram_link=telegram_link,
        remaining=remaining,
        wrong=bool(wrong),
        otp_channel="email" if attempt.method == "otp_email" else "telegram",
    )


@router.post("/attempt/{attempt_id}/code", dependencies=[Depends(require_csrf)])
async def submit_code(
    attempt_id: str,
    services: ServicesDep,
    code: Annotated[str, Form(max_length=16)],
    binding: Binding = None,
) -> Response:
    attempt = await services.login.submit_code(attempt_id, binding, code)
    suffix = "?wrong=1" if attempt.is_open else ""
    return redirect(f"/auth/login/attempt/{attempt.id}{suffix}")


@router.post("/attempt/{attempt_id}/fallback", dependencies=[Depends(require_csrf)])
async def fallback(
    request: Request,
    attempt_id: str,
    services: ServicesDep,
    method: Annotated[str, Form(max_length=32)],
    binding: Binding = None,
) -> Response:
    attempt = await services.login.fallback(
        attempt_id, method, binding, context=request_context(request)
    )
    return redirect(f"/auth/login/attempt/{attempt.id}")


@router.post("/attempt/{attempt_id}/restart", dependencies=[Depends(require_csrf)])
async def restart_attempt(
    request: Request, attempt_id: str, services: ServicesDep, binding: Binding = None
) -> Response:
    """Leave a waiting attempt and choose another nickname or method."""
    challenge = await services.login.leave(attempt_id, binding)
    if not await services.login.has_attempts_left(challenge):
        return account_restart(request, await services.login.request_url(challenge))
    response = redirect("/auth/login?" + urlencode({"login_challenge": challenge}))
    _mark_asked(request, response, challenge)
    return response


@router.post("/attempt/{attempt_id}/cancel", dependencies=[Depends(require_csrf)])
async def cancel_attempt(
    attempt_id: str, services: ServicesDep, binding: Binding = None
) -> Response:
    return redirect(await services.login.cancel_attempt(attempt_id, binding))


@router.post("/attempt/{attempt_id}/complete", dependencies=[Depends(require_csrf)])
async def complete(attempt_id: str, services: ServicesDep, binding: Binding = None) -> Response:
    return redirect(await services.login.complete(attempt_id, binding))
