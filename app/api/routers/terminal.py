"""Private terminal bridge (bearer-protected) and the public scan redirect."""

import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.web import settings_of
from app.application.terminal import TerminalLogin
from app.domain.errors import BindingError, MethodUnavailableError

Poll = Annotated[str, Field(pattern=r"^[\w-]{43}$")]


class PollBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    poll: Poll


class IssueBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


def require_service(
    request: Request, authorization: Annotated[str, Header(max_length=512)] = ""
) -> None:
    secret = settings_of(request).terminal_api_token.get_secret_value()
    if not secret or not hmac.compare_digest(authorization.encode(), b"Bearer " + secret.encode()):
        raise BindingError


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
    _: IssueBody, service: Annotated[TerminalLogin, Depends(service_of)]
) -> dict[str, str | int]:
    return await service.issue()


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
