from typing import TYPE_CHECKING, Any

from fido2.server import Fido2Server, reject_cross_origin
from fido2.utils import websafe_encode
from fido2.webauthn import (
    AttestationConveyancePreference,
    AttestedCredentialData,
    AuthenticationResponse,
    PublicKeyCredentialRpEntity,
    PublicKeyCredentialUserEntity,
    RegistrationResponse,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.application.hardware import CEREMONY_TTL, Passkey
from app.domain.errors import BindingError

if TYPE_CHECKING:
    from app.application.hardware import PasskeyOperation

_INVALID = (IndexError, KeyError, OverflowError, TypeError, ValueError)


class PasskeyWebAuthn:
    def __init__(self, rp_id: str, origin: str) -> None:
        self._server = Fido2Server(
            PublicKeyCredentialRpEntity(name="21ID", id=rp_id),
            attestation=AttestationConveyancePreference.NONE,
            verify_origin=lambda value: value == origin,
            verify_top_origin=reject_cross_origin,
            timeout=CEREMONY_TTL * 1000,
        )

    def options(
        self, operation: PasskeyOperation, subject: str | None, keys: list[Passkey], name: str
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        known = [AttestedCredentialData(key.public_key) for key in keys]
        verification = UserVerificationRequirement.REQUIRED
        if operation == "register" and subject:
            creation, state = self._server.register_begin(
                PublicKeyCredentialUserEntity(
                    id=bytes.fromhex(subject), name=name, display_name=name
                ),
                credentials=known,
                resident_key_requirement=ResidentKeyRequirement.REQUIRED,
                user_verification=verification,
            )
            return dict(creation), state
        request, state = self._server.authenticate_begin(
            credentials=known or None, user_verification=verification
        )
        return dict(request), {**state, "discoverable": subject is None}

    def register(self, state: dict[str, Any], subject: str, credential: dict[str, Any]) -> Passkey:
        try:
            parsed = RegistrationResponse.from_dict(credential)
            auth = self._server.register_complete(state, parsed)
        except _INVALID:
            raise BindingError from None
        data = auth.credential_data
        if data is None or not parsed.raw_id or data.credential_id != parsed.raw_id:
            raise BindingError
        return Passkey(websafe_encode(data.credential_id), subject, bytes(data), auth.counter)

    def credential_id(self, credential: dict[str, Any]) -> str:
        try:
            return websafe_encode(AuthenticationResponse.from_dict(credential).raw_id)
        except _INVALID:
            raise BindingError from None

    def authenticate(self, state: dict[str, Any], key: Passkey, credential: dict[str, Any]) -> int:
        try:
            parsed = AuthenticationResponse.from_dict(credential)
            handle = parsed.response.user_handle
            if (handle is not None or state["discoverable"]) and handle != bytes.fromhex(
                key.subject
            ):
                raise BindingError
            self._server.authenticate_complete(
                state, [AttestedCredentialData(key.public_key)], parsed
            )
        except _INVALID:
            raise BindingError from None
        counter = parsed.response.authenticator_data.counter
        if (key.counter or counter) and counter <= key.counter:
            raise BindingError
        return counter
