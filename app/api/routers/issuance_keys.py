"""Private service bridge. Public ingress MUST deny /auth/issuance-keys/."""

import hmac
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.web import settings_of
from app.application.issuance_keys import IssuanceKeys
from app.domain.errors import BindingError, MethodUnavailableError

ObjectID = Annotated[str, Field(pattern=r"^[a-f0-9]{24}$")]
UID = Annotated[str, Field(pattern=r"^04[A-F0-9]{12}$")]


def require_service(
    request: Request,
    authorization: Annotated[str, Header(max_length=512)] = "",
) -> None:
    secret = settings_of(request).issuance_portal_token.get_secret_value()
    if not secret or not hmac.compare_digest(authorization.encode(), b"Bearer " + secret.encode()):
        raise BindingError


def service_of(request: Request, response: Response) -> IssuanceKeys:
    response.headers["Cache-Control"] = "no-store"
    service = getattr(request.app.state, "issuance_keys", None)
    if service is None:
        raise MethodUnavailableError
    return service


Service = Annotated[IssuanceKeys, Depends(service_of)]
router = APIRouter(
    prefix="/issuance-keys",
    include_in_schema=False,
    dependencies=[Depends(require_service)],
)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Prepare(Input):
    card_id: ObjectID


class Bind(Prepare):
    uid: UID


class Reveal(Prepare):
    actor: ObjectID


class Backup(Input):
    actor: ObjectID
    public_key_pem: Annotated[str, Field(min_length=1, max_length=16384)]
    cursor: ObjectID | None = None
    limit: Annotated[int, Field(ge=1, le=100)] = 100


class KeyReference(Input):
    key_ref: str


class RevealedKey(Input):
    key: str


class EncryptedBackup(Input):
    algorithm: Literal["RSA-OAEP-256+A256GCM"]
    encrypted_key: str
    nonce: str
    ciphertext: str
    cursor: str | None


@router.post("/prepare", response_model=KeyReference)
async def prepare(payload: Prepare, service: Service) -> KeyReference:
    return KeyReference(key_ref=await service.prepare(payload.card_id))


@router.post("/bind", response_model=KeyReference)
async def bind(payload: Bind, service: Service) -> KeyReference:
    return KeyReference(key_ref=await service.bind(payload.card_id, payload.uid))


@router.post("/reveal", response_model=RevealedKey)
async def reveal(payload: Reveal, service: Service) -> RevealedKey:
    return RevealedKey(key=await service.reveal(payload.card_id, payload.actor))


@router.post("/backup", response_model=EncryptedBackup)
async def backup(payload: Backup, service: Service) -> EncryptedBackup:
    return EncryptedBackup(
        **await service.backup(
            payload.actor,
            payload.public_key_pem,
            payload.cursor,
            payload.limit,
        )
    )
