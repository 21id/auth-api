"""Hydra logout handler."""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request, Response

from app.api.deps import ServicesDep
from app.api.web import redirect, render, require_csrf

router = APIRouter(prefix="/logout", tags=["logout"], include_in_schema=False)


@router.get("")
async def logout_page(request: Request, logout_challenge: str) -> Response:
    return render(request, "logout.html", challenge=logout_challenge)


@router.post("", dependencies=[Depends(require_csrf)])
async def logout_submit(
    services: ServicesDep, logout_challenge: Annotated[str, Form()]
) -> Response:
    return redirect(await services.logout.accept(logout_challenge))
