"""HMAC signing of auth-channel messages (see docs/contracts/bot-auth-channel.md)."""

import hashlib
import hmac
import json
from typing import TYPE_CHECKING, Any

from app.domain.errors import InvalidSignatureError

if TYPE_CHECKING:
    from collections.abc import Mapping

MIN_SECRET_BYTES = 32


def canonical(payload: Mapping[str, Any]) -> bytes:
    """Canonical JSON of every field except `sig`; byte-identical to the bot's encoder."""
    body = {key: value for key, value in payload.items() if key != "sig"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sign(secret: bytes, payload: Mapping[str, Any]) -> str:
    return hmac.new(secret, canonical(payload), hashlib.sha256).hexdigest()


def with_signature(secret: bytes, payload: Mapping[str, Any]) -> dict[str, Any]:
    return {**{k: v for k, v in payload.items() if k != "sig"}, "sig": sign(secret, payload)}


def verify(secret: bytes, payload: Mapping[str, Any]) -> None:
    """Raise InvalidSignatureError unless `sig` matches (constant-time compare)."""
    provided = payload.get("sig")
    if not isinstance(provided, str):
        msg = "missing signature"
        raise InvalidSignatureError(msg)
    if not hmac.compare_digest(provided.encode(), sign(secret, payload).encode()):
        msg = "bad signature"
        raise InvalidSignatureError(msg)


def derive_key(secret: bytes, label: bytes) -> bytes:
    """Independent subkey per purpose (csrf, otp) so one cannot be used as an oracle for another."""
    return hmac.new(secret, b"21id-auth:" + label, hashlib.sha256).digest()
