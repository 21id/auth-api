"""Hydra device-verification handler (RFC 8628)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request, Response

from app.api.deps import ServicesDep
from app.api.web import redirect, render, require_csrf

router = APIRouter(prefix="/device", tags=["device"], include_in_schema=False)


@router.get("")
async def device_page(request: Request, device_challenge: str, user_code: str = "") -> Response:
    return render(request, "device.html", challenge=device_challenge, user_code=user_code)


@router.get("/success")
async def device_success(request: Request) -> Response:
    return render(request, "device_done.html")


@router.post("", dependencies=[Depends(require_csrf)])
async def device_submit(
    services: ServicesDep,
    device_challenge: Annotated[str, Form()],
    user_code: Annotated[str, Form(max_length=32)],
) -> Response:
    return redirect(await services.device.confirm(device_challenge, user_code.strip()))
