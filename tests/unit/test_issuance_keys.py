"""Synthetic private bridge authorization and encrypted-backup regressions."""

import base64
import json
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from bson import ObjectId
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from httpx import ASGITransport, AsyncClient

from app.application.issuance_keys import IssuanceKeys
from app.config import Settings
from app.domain.errors import BindingError
from app.main import create_app

if TYPE_CHECKING:
    from pymongo.asynchronous.database import AsyncDatabase

CARD = "0123456789abcdef01234567"
ACTOR = "abcdef0123456789abcdef01"


def service() -> tuple[IssuanceKeys, dict[str, MagicMock], MagicMock]:
    collections: dict[str, MagicMock] = {
        name: MagicMock() for name in ("physical_cards", "web_card_orders", "audit")
    }
    for collection in collections.values():
        collection.find_one = AsyncMock()
        collection.update_one = AsyncMock()
        collection.insert_one = AsyncMock()
    collections["physical_cards"].find_one.return_value = {
        "_id": CARD,
        "subject": ACTOR,
        "status": "approved",
        "issuance_order_id": "synthetic-order",
    }
    collections["physical_cards"].update_one.return_value = MagicMock(matched_count=1)
    collections["web_card_orders"].find_one.return_value = {
        "_id": "synthetic-order",
        "owner": ACTOR,
        "status": "bought",
        "pending_uid": "041234567890AB",
        "payment_status": "paid",
    }
    keys = MagicMock()
    keys.bind = AsyncMock(return_value="card-reference")
    keys.prepare = AsyncMock(return_value="card-reference")
    keys.reveal = AsyncMock(return_value={"key": "synthetic-secret"})
    keys.backup = AsyncMock(
        return_value={"cards": [{"card_id": CARD, "key": "synthetic-secret"}], "cursor": None}
    )
    database = cast("AsyncDatabase[dict[str, Any]]", collections)
    return IssuanceKeys(database, keys, frozenset({ACTOR})), collections, keys


async def test_bind_requires_staged_uid_and_never_publishes_uid() -> None:
    issuance, collections, keys = service()
    with pytest.raises(BindingError):
        await issuance.bind(CARD, "04FFFFFFFFFFFF")
    keys.bind.assert_not_awaited()
    assert await issuance.bind(CARD, "041234567890AB") == "card-reference"
    assert collections["physical_cards"].update_one.await_args.args[1] == {
        "$set": {"key_ref": "card-reference"}
    }
    query = collections["web_card_orders"].find_one.await_args.args[0]
    assert query["payment_status"] == "paid"
    assert query["status"] == "bought"
    assert collections["physical_cards"].update_one.await_args.args[0] == {
        "_id": ObjectId(CARD),
        "subject": ACTOR,
        "status": "approved",
        "issuance_order_id": "synthetic-order",
    }


@pytest.mark.parametrize("status", ["rejected", "revoked"])
@pytest.mark.parametrize("operation", ["prepare", "bind", "reveal"])
async def test_terminal_physical_card_denies_paid_key_operations(
    status: str, operation: str
) -> None:
    issuance, collections, keys = service()
    card = {**collections["physical_cards"].find_one.return_value, "status": status}

    async def find_card(query: dict[str, Any]) -> dict[str, Any] | None:
        return card if card["status"] in query["status"]["$in"] else None

    collections["physical_cards"].find_one.side_effect = find_card
    arguments = {"prepare": (), "bind": ("041234567890AB",), "reveal": (ACTOR,)}
    with pytest.raises(BindingError):
        await getattr(issuance, operation)(CARD, *arguments[operation])
    getattr(keys, operation).assert_not_awaited()
    collections["physical_cards"].update_one.assert_not_awaited()


@pytest.mark.parametrize("operation", ["prepare", "bind"])
async def test_key_persistence_denies_concurrent_physical_change(operation: str) -> None:
    issuance, collections, _keys = service()
    collections["physical_cards"].update_one.return_value = MagicMock(matched_count=0)
    arguments = ("041234567890AB",) if operation == "bind" else ()
    with pytest.raises(BindingError):
        await getattr(issuance, operation)(CARD, *arguments)
    collections["audit"].insert_one.assert_not_awaited()


@pytest.mark.parametrize("operation", ["prepare", "bind"])
async def test_key_persistence_denies_changed_paid_order(operation: str) -> None:
    issuance, collections, _keys = service()
    order = collections["web_card_orders"].find_one.return_value
    collections["web_card_orders"].find_one.side_effect = [order, None]
    arguments = ("041234567890AB",) if operation == "bind" else ()
    with pytest.raises(BindingError):
        await getattr(issuance, operation)(CARD, *arguments)
    collections["physical_cards"].update_one.assert_not_awaited()


async def test_reveal_denies_revocation_during_vault_read() -> None:
    issuance, collections, keys = service()
    card = collections["physical_cards"].find_one.return_value
    collections["physical_cards"].find_one.side_effect = [card, None]
    with pytest.raises(BindingError):
        await issuance.reveal(CARD, ACTOR)
    keys.reveal.assert_awaited_once_with(CARD)


async def test_paid_key_prepare_does_not_trust_or_require_order_amount() -> None:
    issuance, collections, keys = service()
    assert await issuance.prepare(CARD) == "card-reference"
    keys.prepare.assert_awaited_once_with(CARD)
    assert "price_tiyin" not in collections["web_card_orders"].find_one.await_args.args[0]


async def test_backup_is_decryptable_only_with_operator_private_key() -> None:
    issuance, collections, keys = service()
    private = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    pem = (
        private.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    envelope = await issuance.backup(ACTOR, pem, None, 100)
    assert "synthetic-secret" not in json.dumps(envelope)
    key = private.decrypt(
        base64.b64decode(envelope["encrypted_key"]),
        padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
    )
    page = json.loads(
        AESGCM(key).decrypt(
            base64.b64decode(envelope["nonce"]), base64.b64decode(envelope["ciphertext"]), None
        )
    )
    assert page == keys.backup.return_value
    assert "synthetic-secret" not in str(collections["audit"].insert_one.await_args)
    with pytest.raises(BindingError):
        await issuance.backup(CARD, pem, None, 100)
    assert keys.backup.await_count == 1


async def test_reveal_denies_non_admin_before_vault_access() -> None:
    issuance, collections, keys = service()
    keys.reveal = AsyncMock()
    with pytest.raises(BindingError):
        await issuance.reveal(CARD, CARD)
    keys.reveal.assert_not_awaited()
    collections["physical_cards"].find_one.assert_not_awaited()


async def test_dedicated_service_token_and_backup_bounds() -> None:
    app = create_app(
        Settings(
            environment="test",
            issuance_portal_token="i" * 32,
            hardware_vault_token="v" * 32,
            hardware_vault_url="http://127.0.0.1:8200",
        )
    )
    app.state.issuance_keys = AsyncMock()
    app.state.issuance_keys.prepare.return_value = "synthetic-reference"
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        response = await client.post(
            "/auth/issuance-keys/prepare",
            json={"card_id": CARD},
            headers={"Authorization": "Bearer " + "i" * 32},
        )
        assert response.status_code == 200
        assert response.json() == {"key_ref": "synthetic-reference"}
        assert response.headers["cache-control"] == "no-store"
        response = await client.post(
            "/auth/issuance-keys/backup",
            json={"actor": ACTOR, "public_key_pem": "synthetic", "limit": 501},
            headers={"Authorization": "Bearer " + "i" * 32},
        )
        assert response.status_code == 422
    app.state.issuance_keys.backup.assert_not_awaited()


async def test_private_bridge_rejects_hardware_and_unconfigured_tokens() -> None:
    app = create_app(Settings(environment="test", hardware_portal_token="p" * 32))
    app.state.issuance_keys = AsyncMock()
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        for token in ("", "Bearer " + "p" * 32, "Bearer reader-token"):
            response = await client.post(
                "/auth/issuance-keys/prepare",
                json={"card_id": CARD},
                headers={"Authorization": token},
            )
            assert response.status_code == 403
    app.state.issuance_keys.prepare.assert_not_awaited()
    assert not any("issuance-keys" in path for path in app.openapi()["paths"])
