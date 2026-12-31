import base64
import hmac
import re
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

_MAX_BACKUP_PAGE = 100


class VaultCardKeys:
    """Store one card secret per immutable physical card record with KV v2 CAS."""

    def __init__(self, http: httpx.AsyncClient, mount: str) -> None:
        self._http = http
        self._prefix = f"/v1/{mount}/data/21id-original"

    async def create(self, card: Card) -> str:
        await self.prepare(card.id)
        return await self.bind(card.id, card.uid)

    async def prepare(self, card_id: str) -> str:
        """Create material before a UID is known, without ever replacing it."""
        path = self._path(card_id)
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
                    "data": {"uid": None, "key": base64.b64encode(key).decode("ascii")},
                },
            )
            if response.status_code in {HTTPStatus.BAD_REQUEST, HTTPStatus.FORBIDDEN}:
                await self._entry(path)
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

    async def bind(self, card_id: str, uid: str) -> str:
        """Bind once using Vault version CAS, retaining the original material."""
        if not re.fullmatch(r"[0-9A-Fa-f]{14}", uid):
            raise BindingError
        uid = uid.upper()
        path = self._path(card_id)
        data, version = await self._entry(path)
        current = data.get("uid")
        if current is not None and current.upper() != uid:
            raise BindingError
        # An independent CAS=0 claim prevents two card records sharing a UID.
        claim = f"{self._prefix}-uid/{uid}"
        try:
            response = await self._http.post(
                claim, json={"options": {"cas": 0}, "data": {"card_id": card_id}}
            )
            if response.status_code in {HTTPStatus.BAD_REQUEST, HTTPStatus.FORBIDDEN}:
                existing = await self._http.get(claim)
                owner = existing.raise_for_status().json()["data"]["data"]["card_id"]
                if owner != card_id:
                    raise BindingError
            else:
                response.raise_for_status()
            if current is not None:
                return path
            response = await self._http.post(
                path,
                json={"options": {"cas": version}, "data": {**data, "uid": uid}},
            )
            if response.status_code == HTTPStatus.BAD_REQUEST:
                bound, _ = await self._entry(path)
                if bound.get("uid") != uid:
                    raise BindingError
            else:
                response.raise_for_status()
        except httpx.HTTPError, KeyError, TypeError, ValueError:
            raise UpstreamError from None
        return path

    async def reveal(self, card_id: str) -> dict[str, str | None]:
        """Sensitive domain operation; callers must enforce second authentication."""
        path = self._path(card_id)
        data, _ = await self._entry(path)
        return {"card_id": card_id, "uid": data.get("uid"), "key": data["key"], "key_ref": path}

    async def backup(
        self, cursor: str | None = None, limit: int = _MAX_BACKUP_PAGE
    ) -> dict[str, object]:
        """Return a bounded card-only page for the authorized encryption owner."""
        if not 1 <= limit <= _MAX_BACKUP_PAGE:
            raise BindingError
        if cursor is not None:
            self._path(cursor)
        try:
            response = await self._http.request(
                "LIST", self._prefix.replace("/data/", "/metadata/", 1)
            )
            if response.status_code == HTTPStatus.NOT_FOUND:
                return {"cards": [], "cursor": None}
            names = response.raise_for_status().json()["data"]["keys"]
            if not isinstance(names, list) or any(not isinstance(name, str) for name in names):
                raise UpstreamError
            names = sorted(name for name in names if re.fullmatch(r"[A-Za-z0-9_-]+", name))
            remaining = [name for name in names if cursor is None or name > cursor]
            selected = remaining[:limit]
            cards = [await self.reveal(name) for name in selected]
            return {
                "cards": cards,
                "cursor": selected[-1] if len(remaining) > limit else None,
            }
        except httpx.HTTPError, KeyError, TypeError, ValueError:
            raise UpstreamError from None

    def _path(self, id_: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", id_):
            raise BindingError
        return f"{self._prefix}/{id_}"

    async def _entry(self, path: str) -> tuple[dict, int]:
        try:
            response = await self._http.get(path)
            payload = response.raise_for_status().json()["data"]
            data = payload["data"]
            key = base64.b64decode(data["key"], validate=True)
            uid = data.get("uid")
            if len(key) != _KEY_BYTES or (uid is not None and not isinstance(uid, str)):
                raise UpstreamError
            version = payload["metadata"]["version"]
            if not isinstance(version, int) or isinstance(version, bool) or version < 1:
                raise UpstreamError
        except httpx.HTTPError, KeyError, TypeError, ValueError:
            raise UpstreamError from None
        return data, version

    async def _read(self, card: Card, path: str) -> bytes:
        data, _ = await self._entry(path)
        if data.get("uid") != card.uid:
            raise UpstreamError
        return base64.b64decode(data["key"], validate=True)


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
