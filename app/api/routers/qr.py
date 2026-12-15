from typing import Annotated

import segno
from fastapi import APIRouter, Depends, Form, HTTPException, Request

from app.api.web import CSRF_COOKIE, require_csrf
from app.application.qr import LIFETIME, QRLogin

router = APIRouter(prefix="/qr", include_in_schema=False, dependencies=[Depends(require_csrf)])


@router.post("/issue")
async def issue(
    request: Request, challenge: Annotated[str, Form(min_length=1, max_length=8192)]
) -> dict[str, str | int]:
    service: QRLogin = request.app.state.qr
    pair = await service.issue(challenge, request.cookies[CSRF_COOKIE])
    if not pair:
        raise HTTPException(409, "Login already completed")
    token, poll = pair
    demo = getattr(request.app.state, "synthetic_demo", False)
    origin = "http://127.0.0.1:8765" if demo else "https://app.21id.uz"
    link = f"{origin}/scan#{token}"
    code = segno.make_qr(link, error="m")
    return {
        "image": code.png_data_uri(scale=6),
        "poll": poll,
        "expires_in": LIFETIME,
        **({"demo_link": link} if demo else {}),
    }


@router.post("/poll")
async def poll(
    request: Request, poll: Annotated[str, Form(pattern=r"^[\w-]{43}$")]
) -> dict[str, str]:
    service: QRLogin = request.app.state.qr
    return await service.poll(poll, request.cookies[CSRF_COOKIE])
