"""Hydra device-verification handler (RFC 8628)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request, Response

from app.api.context import client_ip
from app.api.deps import ServicesDep
from app.api.web import redirect, render, require_csrf, settings_of
from app.domain.errors import NotFoundError

router = APIRouter(prefix="/device", tags=["device"], include_in_schema=False)


async def _page(
    request: Request,
    services: ServicesDep,
    challenge: str,
    user_code: str,
    *,
    confirm: bool = False,
    wrong: bool = False,
) -> Response:
    origin = await services.device.origin(user_code, client_ip(request))
    return render(
        request,
        "device.html",
        challenge=challenge,
        user_code=user_code,
        origin=origin,
        confirm=confirm,
        wrong=wrong,
        cli=origin is not None and origin.client_id == settings_of(request).cli_client_id,
    )


@router.get("")
async def device_page(
    request: Request, device_challenge: str, services: ServicesDep, user_code: str = ""
) -> Response:
    return await _page(request, services, device_challenge, user_code.strip())


@router.get("/success")
async def device_success(request: Request) -> Response:
    return render(request, "device_done.html")


@router.get("/cancelled")
async def device_cancelled(request: Request) -> Response:
    """Nothing to tell Hydra: a code nobody confirms expires by itself."""
    return render(
        request, "message.html", title_key="device_cancelled", text_key="device_cancelled_text"
    )


@router.post("", dependencies=[Depends(require_csrf)])
async def device_submit(
    request: Request,
    services: ServicesDep,
    device_challenge: Annotated[str, Form()],
    user_code: Annotated[str, Form(max_length=32)],
    shown_code: Annotated[str, Form(max_length=32)] = "",
) -> Response:
    code = user_code.strip()
    ip = client_ip(request)
    # A typed code: show where it was asked from before it is accepted.
    if code != shown_code and await services.device.origin(code, ip):
        return await _page(request, services, device_challenge, code, confirm=True)
    try:
        return redirect(await services.device.confirm(device_challenge, code, ip))
    except NotFoundError:
        return await _page(request, services, device_challenge, "", wrong=True)
