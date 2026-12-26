"""Hydra device-verification handler (RFC 8628)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request, Response

from app.api.deps import ServicesDep
from app.api.web import redirect, render, require_csrf, settings_of

router = APIRouter(prefix="/device", tags=["device"], include_in_schema=False)


async def _page(
    request: Request, services: ServicesDep, challenge: str, user_code: str, *, confirm: bool
) -> Response:
    origin = await services.device.origin(user_code)
    return render(
        request,
        "device.html",
        challenge=challenge,
        user_code=user_code,
        origin=origin,
        confirm=confirm,
        cli=origin is not None and origin.client_id == settings_of(request).cli_client_id,
    )


@router.get("")
async def device_page(
    request: Request, device_challenge: str, services: ServicesDep, user_code: str = ""
) -> Response:
    return await _page(request, services, device_challenge, user_code.strip(), confirm=False)


@router.get("/success")
async def device_success(request: Request) -> Response:
    return render(request, "device_done.html")


@router.post("", dependencies=[Depends(require_csrf)])
async def device_submit(
    request: Request,
    services: ServicesDep,
    device_challenge: Annotated[str, Form()],
    user_code: Annotated[str, Form(max_length=32)],
    shown_code: Annotated[str, Form(max_length=32)] = "",
) -> Response:
    code = user_code.strip()
    # A typed code: show where it was asked from before it is accepted.
    if code != shown_code and await services.device.origin(code):
        return await _page(request, services, device_challenge, code, confirm=True)
    return redirect(await services.device.confirm(device_challenge, code))
