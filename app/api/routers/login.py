"""Hydra login handler: login -> attempt page -> (poll | code) -> complete."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Form, Request, Response

from app.api.deps import ServicesDep
from app.api.routers.portal import bind_portal, photo_of, signin_links
from app.api.ua import device_hint
from app.api.web import (
    BINDING_COOKIE,
    BINDING_MAX_AGE,
    account_restart,
    client_icon,
    redirect,
    render,
    require_csrf,
    set_cookie,
    settings_of,
)
from app.application.login import LoginPrompt
from app.domain.attempt import AttemptStatus, FailReason
from app.domain.errors import NotFoundError, UserNotVerifiedError

router = APIRouter(prefix="/login", tags=["login"], include_in_schema=False)

Binding = Annotated[str | None, Cookie(alias=BINDING_COOKIE)]

_FAIL_KEYS = {
    FailReason.WRONG_NUMBER: "failed_wrong_number",
    FailReason.TIMEOUT: "failed_timeout",
    FailReason.DELIVERY_FAILED: "failed_delivery",
    FailReason.TOO_MANY_TRIES: "failed_too_many",
    FailReason.NOT_ME: "failed_locked",
}


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


async def _prompt_page(
    request: Request, prompt: LoginPrompt, *, error: str = "", value: str = ""
) -> Response:
    user = prompt.user
    settings = settings_of(request)
    response = render(
        request,
        "login.html",
        challenge=prompt.login.challenge,
        client_id=prompt.login.client.id,
        client_name=prompt.login.client.name,
        icon=client_icon(prompt.login.client.id),
        portal_links=signin_links(
            prompt.login.challenge,
            prompt.login.request_url,
            passkey=bool(settings.hardware_portal_token),
            id_card=bool(settings.hardware_reader_token),
        ),
        remembered=prompt.login.skip,
        user=user,
        photo=await photo_of(request, user.id) if user else "",
        domain=prompt.domain,
        error=error,
        value=value,
    )
    await bind_portal(request, response, prompt.login.challenge)
    return response


@router.get("")
async def login_page(request: Request, login_challenge: str, services: ServicesDep) -> Response:
    result = await services.login.begin(login_challenge, show_account=True)
    if isinstance(result, LoginPrompt):
        return await _prompt_page(request, result)
    return redirect(result.url)


@router.post("", dependencies=[Depends(require_csrf)])
async def login_submit(
    request: Request,
    services: ServicesDep,
    login_challenge: Annotated[str, Form()],
    login: Annotated[str, Form(max_length=64)],
) -> Response:
    try:
        flow = await services.login.submit_login(
            login_challenge,
            login,
            device_hint=device_hint(request.headers.get("user-agent")),
            locale="",
            client_ip=client_ip(request),
        )
    except NotFoundError:
        prompt = await services.login.begin(login_challenge)
        if isinstance(prompt, LoginPrompt):
            return await _prompt_page(request, prompt, error="err_not_found", value=login)
        return redirect(prompt.url)
    except UserNotVerifiedError:
        return render(request, "unverified.html", status_code=403)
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
    remaining = max(0, int((attempt.expires_at - datetime.now(UTC)).total_seconds()))
    return render(
        request,
        "attempt.html",
        attempt=attempt,
        is_push=attempt.method == "tg_push",
        is_pending=attempt.status is AttemptStatus.PENDING,
        is_approved=attempt.status is AttemptStatus.APPROVED,
        fail_key=_FAIL_KEYS.get(attempt.fail_reason) if attempt.fail_reason else None,
        fallbacks=view.fallbacks,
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
        attempt_id,
        method,
        binding,
        device_hint=device_hint(request.headers.get("user-agent")),
        client_ip=client_ip(request),
    )
    return redirect(f"/auth/login/attempt/{attempt.id}")


@router.post("/attempt/{attempt_id}/complete", dependencies=[Depends(require_csrf)])
async def complete(attempt_id: str, services: ServicesDep, binding: Binding = None) -> Response:
    return redirect(await services.login.complete(attempt_id, binding))
