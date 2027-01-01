"""Private bridge for the portal: approve an action in Telegram.

Public ingress MUST deny /auth/confirm/.
"""

import hmac
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_services
from app.api.web import settings_of
from app.application.login import LoginService
from app.domain.attempt import Attempt, AttemptStatus, RequestContext
from app.domain.errors import BindingError
from app.domain.signing import MIN_SECRET_BYTES


def require_service(
    request: Request,
    authorization: Annotated[str, Header(max_length=512)] = "",
) -> None:
    secret = settings_of(request).confirm_portal_token.get_secret_value()
    if len(secret) < MIN_SECRET_BYTES or not hmac.compare_digest(
        authorization.encode(), b"Bearer " + secret.encode()
    ):
        raise BindingError


def login_of(request: Request, response: Response) -> LoginService:
    response.headers["Cache-Control"] = "no-store"
    return get_services(request).login


Service = Annotated[LoginService, Depends(login_of)]
router = APIRouter(
    prefix="/confirm", include_in_schema=False, dependencies=[Depends(require_service)]
)


class Ref(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject: Annotated[str, Field(pattern=r"^[a-f0-9]{24}$")]
    action: Annotated[str, Field(pattern=r"^[a-z_]{1,40}$")]


class Start(Ref):
    method: Literal["push", "code"] = "push"
    ip: Annotated[str, Field(max_length=64)] = ""
    device: Annotated[str, Field(max_length=80)] = ""
    locale: Annotated[str, Field(max_length=16)] = ""


class Of(Ref):
    id: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


class Code(Of):
    code: Annotated[str, Field(pattern=r"^\d{6}$")]


def state_of(attempt: Attempt) -> dict[str, str]:
    if attempt.status is AttemptStatus.LOCKED:
        return {"state": "failed"}
    return {"state": attempt.status.value}


@router.post("/start")
async def start(payload: Start, request: Request, service: Service) -> dict[str, object]:
    city, country = request.app.state.geoip.locate(payload.ip)
    attempt = await service.start_confirmation(
        payload.subject,
        action=payload.action,
        method_id="tg_push" if payload.method == "push" else "otp_telegram",
        context=RequestContext(ip=payload.ip, device=payload.device, city=city, country=country),
        locale=payload.locale,
    )
    return {"id": attempt.id, "number": attempt.number, "expires_at": attempt.expires_at}


@router.post("/status")
async def status(payload: Of, service: Service) -> dict[str, str]:
    return state_of(await service.confirmation(payload.id, payload.subject, payload.action))


@router.post("/code")
async def code(payload: Code, service: Service) -> dict[str, str]:
    return state_of(
        await service.confirmation_code(payload.id, payload.subject, payload.action, payload.code)
    )


@router.post("/cancel", status_code=204)
async def cancel(payload: Of, service: Service) -> None:
    await service.cancel_confirmation(payload.id, payload.subject, payload.action)


@router.post("/consume")
async def consume(payload: Of, service: Service) -> dict[str, str]:
    attempt = await service.consume_confirmation(payload.id, payload.subject, payload.action)
    return {"method": attempt.method}
