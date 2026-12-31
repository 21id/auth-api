"""Private terminal bridge (bearer-protected) and the public scan redirect."""

import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, IPvAnyAddress

from app.api.ua import device_hint
from app.api.web import settings_of
from app.application.terminal import TerminalLogin
from app.domain.attempt import RequestContext
from app.domain.errors import BindingError, MethodUnavailableError
from app.logging import client_var

Poll = Annotated[str, Field(pattern=r"^[\w-]{43}$")]


class PollBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    poll: Poll


class IssueBody(BaseModel):
    """Where the terminal runs, if the bridge knows it."""

    model_config = ConfigDict(extra="forbid")
    client_ip: IPvAnyAddress | None = None
    user_agent: Annotated[str, Field(max_length=512)] = ""


async def require_service(  # async: context variables set in a thread would be lost
    request: Request, authorization: Annotated[str, Header(max_length=512)] = ""
) -> None:
    secret = settings_of(request).terminal_api_token.get_secret_value()
    if not secret or not hmac.compare_digest(authorization.encode(), b"Bearer " + secret.encode()):
        raise BindingError
    # The bridge's own address is not the student's.
    client_var.set((None, None))


def service_of(request: Request, response: Response) -> TerminalLogin:
    response.headers["Cache-Control"] = "no-store"
    service = getattr(request.app.state, "terminal", None)
    if service is None:
        raise MethodUnavailableError
    return service


router = APIRouter(include_in_schema=False)
private = APIRouter(prefix="/terminal", dependencies=[Depends(require_service)])


@router.get("/scan")
async def scan(request: Request) -> RedirectResponse:
    # The UUID lives in the URL fragment, which browsers keep across redirects
    # and never send to servers, so it cannot reach logs.
    return RedirectResponse(f"{settings_of(request).portal_origin.rstrip('/')}/scan", 307)


@private.post("/issue")
async def issue(
    request: Request, body: IssueBody, service: Annotated[TerminalLogin, Depends(service_of)]
) -> dict[str, str | int]:
    if body.client_ip is None:
        return await service.issue()
    ip = str(body.client_ip)
    city, country = request.app.state.geoip.locate(ip)
    return await service.issue(RequestContext(ip, device_hint(body.user_agent), city, country))


@private.post("/poll")
async def poll(
    body: PollBody, service: Annotated[TerminalLogin, Depends(service_of)]
) -> dict[str, str]:
    return await service.poll(body.poll)


@private.post("/cancel")
async def cancel(
    body: PollBody, service: Annotated[TerminalLogin, Depends(service_of)]
) -> dict[str, bool]:
    await service.cancel(body.poll)
    return {"ok": True}


router.include_router(private)
