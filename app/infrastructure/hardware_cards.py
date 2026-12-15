import base64
import hmac
import secrets
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx
from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
from cryptography.hazmat.primitives.ciphers import Cipher, modes

from app.domain.errors import BindingError, UpstreamError

if TYPE_CHECKING:
    from app.application.hardware import Card

_KEY_BYTES = 16
_BLOCK_BYTES = 8
_FRAME_BYTES = 1 + _BLOCK_BYTES


class VaultCardKeys:
    """Store one card secret per immutable physical card record with KV v2 CAS."""

    def __init__(self, http: httpx.AsyncClient, mount: str) -> None:
        self._http = http
        self._prefix = f"/v1/{mount}/data/21id-original"

    async def create(self, card: Card) -> str:
        path = self._path(card.id)
        key = secrets.token_bytes(_KEY_BYTES)
        # DES parity bits are ignored. Exclude pairs with the same effective key.
        while all(
            (left & 0xFE) == (right & 0xFE)
            for left, right in zip(key[:_BLOCK_BYTES], key[_BLOCK_BYTES:], strict=True)
        ):
            key = secrets.token_bytes(_KEY_BYTES)
        try:
            response = await self._http.post(
                path,
                json={
                    "options": {"cas": 0},
                    "data": {"uid": card.uid, "key": base64.b64encode(key).decode("ascii")},
                },
            )
            if response.status_code in {HTTPStatus.BAD_REQUEST, HTTPStatus.FORBIDDEN}:
                await self._read(card, path)
            else:
                response.raise_for_status()
        except httpx.HTTPError:
            raise UpstreamError from None
        return path

    async def get(self, card: Card) -> bytes:
        path = self._path(card.id)
        if not hmac.compare_digest(card.key_ref, path):
            raise BindingError
        return await self._read(card, path)

    def _path(self, id_: str) -> str:
        return f"{self._prefix}/{id_}"

    async def _read(self, card: Card, path: str) -> bytes:
        try:
            response = await self._http.get(path)
            data = response.raise_for_status().json()["data"]["data"]
            key = base64.b64decode(data["key"], validate=True)
            if data["uid"] != card.uid or len(key) != _KEY_BYTES:
                raise UpstreamError
        except httpx.HTTPError, KeyError, TypeError, ValueError:
            raise UpstreamError from None
        return key


def _rotate(block: bytes) -> bytes:
    return block[1:] + block[:1]


def _cipher(key: bytes, iv: bytes) -> Cipher[modes.CBC]:
    # The card stores K1 || K2. Expand it to the equivalent EDE key K1 || K2 || K1.
    return Cipher(TripleDES(key + key[:_BLOCK_BYTES]), modes.CBC(iv))


class UltralightC:
    """Two-key 3DES CBC authentication for provisioned 21ID Original cards."""

    def challenge(self, key: bytes, challenge: str) -> tuple[str, bytes, bytes]:
        encrypted = bytes.fromhex(challenge)
        if len(encrypted) != _FRAME_BYTES or encrypted[:1] != b"\xaf":
            raise BindingError
        encrypted = encrypted[1:]
        decrypt = _cipher(key, bytes(_BLOCK_BYTES)).decryptor()
        card_random = decrypt.update(encrypted) + decrypt.finalize()
        random = secrets.token_bytes(_BLOCK_BYTES)
        encrypt = _cipher(key, encrypted).encryptor()
        reply = encrypt.update(random + _rotate(card_random)) + encrypt.finalize()
        return (b"\xaf" + reply).hex().upper(), random, reply[-_BLOCK_BYTES:]

    def verify(self, key: bytes, random: bytes, iv: bytes, response: str) -> bool:
        encrypted = bytes.fromhex(response)
        if len(encrypted) != _FRAME_BYTES or encrypted[0] != 0:
            return False
        decrypt = _cipher(key, iv).decryptor()
        rotated = decrypt.update(encrypted[1:]) + decrypt.finalize()
        return hmac.compare_digest(rotated, _rotate(random))
