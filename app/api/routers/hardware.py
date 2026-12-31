import hmac
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.web import settings_of
from app.application.hardware import Card, Hardware, PasskeyOperation
from app.domain.errors import BindingError, MethodUnavailableError
from app.logging import actor_var, client_var

Token = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{43}$")]
Subject = Annotated[str, Field(pattern=r"^[a-f0-9]{24}$")]
Binding = Annotated[str, Field(min_length=32, max_length=256)]
CredentialID = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,1400}$")]
UID = Annotated[str, Field(pattern=r"^04[A-F0-9]{12}$")]
Frame = Annotated[str, Field(pattern=r"^[0-9a-fA-F]{18}$")]
Authorization = Annotated[str, Header(max_length=512)]


def _authenticate(authorization: str, secret: str) -> None:
    if not secret or not hmac.compare_digest(authorization.encode(), b"Bearer " + secret.encode()):
        raise BindingError


async def require_portal(  # async: context variables set in a thread would be lost
    request: Request,
    authorization: Authorization = "",
    x_client_ip: Annotated[str, Header(max_length=64)] = "",
    x_client_user_agent: Annotated[str, Header(max_length=512)] = "",
    x_actor_id: Annotated[str, Header(max_length=24)] = "",
) -> None:
    _authenticate(authorization, settings_of(request).hardware_portal_token.get_secret_value())
    # Audit the student's browser, never the portal server's own connection.
    client_var.set((x_client_ip or None, x_client_user_agent or None))
    actor_var.set(x_actor_id or None)


def require_reader(request: Request, authorization: Authorization = "") -> None:
    _authenticate(authorization, settings_of(request).hardware_reader_token.get_secret_value())


def hardware_of(request: Request) -> Hardware:
    service: Hardware | None = getattr(request.app.state, "hardware", None)
    if service is None:
        raise MethodUnavailableError
    return service


Service = Annotated[Hardware, Depends(hardware_of)]

router = APIRouter(prefix="/hardware", include_in_schema=False)
portal = APIRouter(dependencies=[Depends(require_portal)])
reader = APIRouter(prefix="/reader", dependencies=[Depends(require_reader)])


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Options(Input):
    subject: Subject | None = None
    binding: Binding


class Ceremony(Input):
    ceremony: Token
    binding: Binding


class CredentialResponse(Input):
    model_config = ConfigDict(extra="ignore")

    clientDataJSON: Annotated[str, Field(max_length=16384)]  # noqa: N815 - WebAuthn field.
    attestationObject: Annotated[str, Field(max_length=65536)] | None = None  # noqa: N815
    authenticatorData: Annotated[str, Field(max_length=65536)] | None = None  # noqa: N815
    signature: Annotated[str, Field(max_length=16384)] | None = None
    userHandle: Annotated[str, Field(max_length=128)] | None = None  # noqa: N815


class Credential(Input):
    model_config = ConfigDict(extra="ignore")

    id: CredentialID
    rawId: CredentialID  # noqa: N815
    type: Annotated[str, Field(pattern=r"^public-key$")]
    response: CredentialResponse


class Verify(Ceremony):
    subject: Subject | None = None
    label: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    credential: Credential


class DeviceOwner(Input):
    subject: Subject


class Revoke(DeviceOwner):
    id: CredentialID


class Proof(Input):
    proof: Token
    binding: Binding


class Approval(Proof):
    scan: Token


class Provision(DeviceOwner):
    card_id: Subject
    uid: UID


class CardStart(Input):
    ceremony: Token
    uid: UID
    challenge: Frame


class CardFinish(Input):
    exchange: Token
    response: Frame


@portal.post("/methods")
async def methods(request: Request) -> dict[str, bool]:
    """Which factors students can use now; the sign-in page offers the same ones."""
    settings = settings_of(request)
    return {"passkey": True, "id_card": bool(settings.hardware_reader_token)}


@portal.post("/passkey/{operation}/options")
async def passkey_options(
    operation: PasskeyOperation, payload: Options, service: Service
) -> dict[str, Any]:
    return await service.options(operation, payload.subject, payload.binding)


@portal.post("/passkey/{operation}/verify")
async def passkey_verify(
    operation: PasskeyOperation, payload: Verify, service: Service
) -> dict[str, str]:
    return await service.passkey_finish(
        operation,
        payload.ceremony,
        payload.binding,
        payload.credential.model_dump(exclude_none=True),
        subject=payload.subject,
        label=(payload.label or "").strip(),
    )


@portal.post("/passkey/list")
async def passkey_list(payload: DeviceOwner, service: Service) -> dict[str, list[dict[str, Any]]]:
    return await service.devices(payload.subject)


@portal.post("/passkey/revoke")
async def passkey_revoke(payload: Revoke, service: Service) -> dict[str, bool]:
    await service.revoke(payload.subject, payload.id)
    return {"ok": True}


@portal.post("/factors/revoke")
async def factors_revoke(payload: DeviceOwner, service: Service) -> dict[str, int]:
    return await service.revoke_all(payload.subject)


@portal.post("/proof/consume")
async def consume(payload: Proof, service: Service) -> dict[str, str]:
    factor = await service.consume(payload.proof, payload.binding)
    return {"subject": factor.subject, "id": factor.id, "method": factor.method}


@portal.post("/qr/approve")
async def approve(payload: Approval, service: Service) -> dict[str, bool]:
    await service.approve_qr(payload.scan, payload.binding, payload.proof)
    return {"ok": True}


@portal.post("/card/issue")
async def provision(payload: Provision, service: Service) -> dict[str, bool]:
    await service.provision(Card(payload.card_id, payload.subject, payload.uid))
    return {"ok": True}


@portal.post("/card/options")
async def card_options(payload: Options, service: Service) -> dict[str, str | int]:
    return await service.card_options(payload.subject, payload.binding)


@portal.post("/card/poll")
async def card_poll(payload: Ceremony, service: Service) -> dict[str, str]:
    return await service.card_poll(payload.ceremony, payload.binding)


@portal.post("/card/cancel")
async def card_cancel(payload: Ceremony, service: Service) -> dict[str, bool]:
    await service.cancel_card(payload.ceremony, payload.binding)
    return {"ok": True}


@reader.post("/start")
async def reader_start(payload: CardStart, service: Service) -> dict[str, str]:
    return await service.card_start(payload.ceremony, payload.uid, payload.challenge)


@reader.post("/finish")
async def reader_finish(payload: CardFinish, service: Service) -> dict[str, bool]:
    await service.card_finish(payload.exchange, payload.response)
    return {"ok": True}


router.include_router(portal)
router.include_router(reader)
