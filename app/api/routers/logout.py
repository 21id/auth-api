"""Hydra logout handler."""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request, Response

from app.api.deps import ServicesDep
from app.api.web import redirect, render, require_csrf

router = APIRouter(prefix="/logout", tags=["logout"], include_in_schema=False)


@router.get("")
async def logout_page(request: Request, logout_challenge: str) -> Response:
    return render(request, "logout.html", challenge=logout_challenge)


@router.get("/success")
async def logout_success(request: Request) -> Response:
    """Where Hydra ends a sign-out that names no app to return to."""
    return render(request, "message.html", title_key="signed_out", text_key="signed_out_text")


@router.post("", dependencies=[Depends(require_csrf)])
async def logout_submit(
    services: ServicesDep, logout_challenge: Annotated[str, Form()]
) -> Response:
    return redirect(await services.logout.accept(logout_challenge))
