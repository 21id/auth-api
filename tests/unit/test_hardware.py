import base64
import json
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fido2.cose import ES256
from fido2.utils import websafe_decode
from fido2.webauthn import (
    Aaguid,
    AttestationObject,
    AttestedCredentialData,
    AuthenticationResponse,
    AuthenticatorAssertionResponse,
    AuthenticatorAttestationResponse,
    AuthenticatorData,
    CollectedClientData,
    RegistrationResponse,
)
from pydantic import SecretStr

from app.application.hardware import Card, Factor, Hardware, HardwareRecords, now
from app.application.login import hash_binding
from app.application.portal import PortalHandoff, PortalLogin
from app.application.qr import QRLogin
from app.domain.errors import BindingError, UpstreamError
from app.infrastructure.hardware_cards import UltralightC, VaultCardKeys
from app.infrastructure.webauthn import PasskeyWebAuthn
from app.main import create_app
from tests.fakes import STUDENT

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.conftest import World

ORIGIN = "http://localhost:8765"
RP = sha256(b"localhost").digest()
FLAGS = AuthenticatorData.FLAG.UP | AuthenticatorData.FLAG.UV
BINDING = "browser-binding-fixture"
OTHER = "different-browser-binding"
# NXP MF0ICU2 §7.5.6 published test fixture.
NXP_EXAMPLE_KEY = bytes.fromhex("49454D4B41455242214E4143554F5946")
NXP_CHALLENGE = "AF577293FD2F34CA51"
NXP_COMMAND = "AF0A638559FC7737F9F15D7862EBBE967A"
NXP_RESPONSE = "003B884FA07C137CE1"


class TestAuthenticator:
    __test__ = False

    def __init__(self) -> None:
        self.id = b"test authenticator id"
        self.key = ec.generate_private_key(ec.SECP256R1())

    def register(self, challenge: str) -> dict[str, Any]:
        credential = AttestedCredentialData.create(
            Aaguid.NONE, self.id, ES256.from_cryptography_key(self.key.public_key())
        )
        auth = AuthenticatorData.create(RP, FLAGS | AuthenticatorData.FLAG.AT, 0, credential)
        client = CollectedClientData.create(
            CollectedClientData.TYPE.CREATE, websafe_decode(challenge), ORIGIN
        )
        return dict(
            RegistrationResponse(
                raw_id=self.id,
                response=AuthenticatorAttestationResponse(
                    client_data=client,
                    attestation_object=AttestationObject.create("none", auth, {}),
                ),
            )
        )

    def sign(
        self,
        challenge: str,
        *,
        origin: str = ORIGIN,
        flags: AuthenticatorData.FLAG = FLAGS,
        user: bytes = bytes.fromhex(STUDENT.id),
        counter: int = 1,
    ) -> dict[str, Any]:
        auth = AuthenticatorData.create(RP, flags, counter)
        client = CollectedClientData.create(
            CollectedClientData.TYPE.GET, websafe_decode(challenge), origin
        )
        return dict(
            AuthenticationResponse(
                raw_id=self.id,
                response=AuthenticatorAssertionResponse(
                    client_data=client,
                    authenticator_data=auth,
                    signature=self.key.sign(auth + client.hash, ec.ECDSA(hashes.SHA256())),
                    user_handle=user,
                ),
            )
        )


def records() -> tuple[AsyncMock, dict[str, dict[str, Any]]]:
    calls = AsyncMock(spec=HardwareRecords)
    written: dict[str, dict[str, Any]] = {}

    async def create(key: str, record: dict[str, Any]) -> None:
        written[key] = record

    async def get(key: str, **query: object) -> dict[str, Any] | None:
        row = written.get(key)
        if row and row["expires_at"] > now() and all(row.get(k) == v for k, v in query.items()):
            return row
        return None

    async def take(key: str, **query: object) -> dict[str, Any] | None:
        if await get(key, **query):
            return written.pop(key)
        return None

    async def advance(key: str, changes: dict[str, Any], **query: object) -> dict[str, Any] | None:
        if row := await get(key, **query):
            row.update(changes)
        return row

    calls.create.side_effect = create
    calls.get.side_effect = get
    calls.take.side_effect = take
    calls.advance.side_effect = advance
    calls.passkeys.return_value = []
    calls.active.return_value = True
    calls.add_passkey.return_value = True
    calls.use_passkey.return_value = True
    calls.approve_qr.return_value = True
    return calls, written


async def test_passkey_login_is_browser_bound_and_rechecks_revocation(world: World) -> None:
    store, written = records()
    adapter = PasskeyWebAuthn("localhost", ORIGIN)
    service = Hardware(store, world.users, world.audit, world.hydra, adapter)
    authenticator = TestAuthenticator()
    creation = await service.options("register", STUDENT.id, BINDING)
    # The device lists the passkey under the nickname, so linked accounts can be told apart.
    assert creation["publicKey"]["user"]["name"] == STUDENT.login
    assert creation["publicKey"]["authenticatorSelection"]["userVerification"] == "required"
    credential = authenticator.register(creation["publicKey"]["challenge"])
    registered = await service.passkey_finish(
        "register",
        creation["ceremony"],
        BINDING,
        credential,
        subject=STUDENT.id,
        label="Test phone",
    )
    key, label = store.add_passkey.await_args.args
    assert label == "Test phone"
    assert registered == {"subject": STUDENT.id, "id": credential["id"]}
    store.get_passkey.return_value = key

    request = await service.options("login", None, BINDING)
    signed = authenticator.sign(request["publicKey"]["challenge"])
    with pytest.raises(BindingError):
        await service.passkey_finish("login", request["ceremony"], OTHER, signed)
    result = await service.passkey_finish("login", request["ceremony"], BINDING, signed)
    assert await service.consume(result["proof"], BINDING) == Factor("passkey", STUDENT.id, key.id)
    with pytest.raises(BindingError):
        await service.consume(result["proof"], BINDING)
    with pytest.raises(BindingError):
        await service.passkey_finish("login", request["ceremony"], BINDING, signed)

    request = await service.options("login", None, BINDING)
    signed = authenticator.sign(request["publicKey"]["challenge"], counter=2)
    result = await service.passkey_finish("login", request["ceremony"], BINDING, signed)
    store.active.return_value = False
    with pytest.raises(BindingError):
        await service.consume(result["proof"], BINDING)

    request = await service.options("login", None, BINDING)
    written[hash_binding(request["ceremony"])]["expires_at"] = now() - timedelta(seconds=1)
    with pytest.raises(BindingError):
        await service.passkey_finish("login", request["ceremony"], BINDING, signed)


def test_passkey_validates_origin_user_verification_subject_and_counter() -> None:
    adapter = PasskeyWebAuthn("localhost", ORIGIN)
    authenticator = TestAuthenticator()
    options, state = adapter.options("register", STUDENT.id, [], STUDENT.login)
    key = adapter.register(
        state, STUDENT.id, authenticator.register(options["publicKey"]["challenge"])
    )
    options, state = adapter.options("login", None, [], "")
    challenge = options["publicKey"]["challenge"]
    with pytest.raises(BindingError):
        adapter.authenticate(state, key, authenticator.sign(challenge, origin="https://else.test"))
    with pytest.raises(BindingError):
        adapter.authenticate(
            state, key, authenticator.sign(challenge, flags=AuthenticatorData.FLAG.UP)
        )
    with pytest.raises(BindingError):
        adapter.authenticate(state, key, authenticator.sign(challenge, user=bytes(12)))
    with pytest.raises(BindingError):
        adapter.authenticate(state, replace(key, counter=1), authenticator.sign(challenge))
    assert adapter.authenticate(state, key, authenticator.sign(challenge)) == 1


async def test_card_relay_keeps_proof_in_browser_and_rejects_replay(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, written = records()
    card = Card("621f1c2ab1c2d3e4f5a6b7c8", STUDENT.id, "04010203040506", "/key")
    store.active_card.return_value = card
    keys = AsyncMock()
    keys.get.return_value = NXP_EXAMPLE_KEY
    monkeypatch.setattr(
        "app.infrastructure.hardware_cards.secrets",
        SimpleNamespace(token_bytes=lambda _: bytes.fromhex("A8AF3B256C75ED40")),
    )
    service = Hardware(
        store,
        world.users,
        world.audit,
        world.hydra,
        PasskeyWebAuthn("localhost", ORIGIN),
        keys,
        UltralightC(),
    )
    issued = await service.card_options(None, BINDING)
    assert isinstance(issued["ceremony"], str)
    ceremony = issued["ceremony"]
    assert await service.card_poll(ceremony, BINDING) == {"status": "pending"}
    start = await service.card_start(ceremony, card.uid, NXP_CHALLENGE)
    assert start["command"] == NXP_COMMAND
    assert set(start) == {"command", "exchange"}
    with pytest.raises(BindingError):
        await service.card_start(ceremony, card.uid, NXP_CHALLENGE)
    await service.card_finish(start["exchange"], NXP_RESPONSE)
    with pytest.raises(BindingError):
        await service.card_finish(start["exchange"], NXP_RESPONSE)
    assert await service.card_poll(ceremony, OTHER) == {"status": "expired"}
    result = await service.card_poll(ceremony, BINDING)
    assert result["status"] == "approved"
    assert await service.card_poll(ceremony, BINDING) == {"status": "expired"}
    await service.approve_qr("scanner", BINDING, result["proof"])
    store.approve_qr.assert_awaited_once_with(
        hash_binding("scanner"), Factor("id_card", STUDENT.id, card.id)
    )

    ceremony = str((await service.card_options(None, BINDING))["ceremony"])
    start = await service.card_start(ceremony, card.uid, NXP_CHALLENGE)
    written[hash_binding(start["exchange"])]["expires_at"] = now() - timedelta(seconds=1)
    with pytest.raises(BindingError):
        await service.card_finish(start["exchange"], NXP_RESPONSE)

    ceremony = str((await service.card_options(None, BINDING))["ceremony"])
    start = await service.card_start(ceremony, card.uid, NXP_CHALLENGE)
    with pytest.raises(BindingError):
        await service.card_finish(start["exchange"], "000000000000000000")
    with pytest.raises(BindingError):
        await service.card_finish(start["exchange"], NXP_RESPONSE)


def vault_endpoint(
    vault: dict[str, dict[str, Any]], versions: dict[str, int]
) -> Callable[[httpx.Request], httpx.Response]:
    def endpoint(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "LIST":
            assert path == "/v1/secret/metadata/21id-original"
            return httpx.Response(
                200,
                json={
                    "data": {
                        "keys": [
                            key.rsplit("/", 1)[-1] for key in vault if "/21id-original/" in key
                        ]
                    }
                },
            )
        assert path.startswith("/v1/secret/data/21id-original")
        if request.method == "POST":
            body = json.loads(request.content)
            if body["options"]["cas"] != versions.get(path, 0):
                return httpx.Response(400)
            vault[path] = body["data"]
            versions[path] = versions.get(path, 0) + 1
            return httpx.Response(200)
        if path not in vault:
            return httpx.Response(404)
        return httpx.Response(
            200, json={"data": {"data": vault[path], "metadata": {"version": versions[path]}}}
        )

    return endpoint


async def test_vault_creates_once_and_validates_reference_and_uid() -> None:
    vault: dict[str, dict[str, Any]] = {}
    versions: dict[str, int] = {}

    async with httpx.AsyncClient(
        base_url="http://vault.test", transport=httpx.MockTransport(vault_endpoint(vault, versions))
    ) as client:
        keys = VaultCardKeys(client, "secret")
        card = Card("621f1c2ab1c2d3e4f5a6b7c8", STUDENT.id, "04010203040506")
        ref = await keys.prepare(card.id)
        prepared = await keys.reveal(card.id)
        assert prepared["uid"] is None
        assert await keys.prepare(card.id) == ref
        assert (await keys.reveal(card.id))["key"] == prepared["key"]
        assert await keys.bind(card.id, card.uid) == ref
        card = replace(card, key_ref=ref)
        original = await keys.get(card)
        assert base64.b64encode(original).decode("ascii") == prepared["key"]
        with pytest.raises(BindingError):
            await keys.bind(card.id, "04010203040507")
        await keys.prepare("other-card")
        with pytest.raises(BindingError):
            await keys.bind("other-card", card.uid)
        assert len(original) == 16
        assert ref == await keys.create(card)
        assert original == await keys.get(card)
        with pytest.raises(BindingError):
            await keys.get(replace(card, key_ref="/other/path"))
        with pytest.raises(UpstreamError):
            await keys.get(replace(card, uid="04010203040507"))
        page = await keys.backup(limit=1)
        assert page["cards"] == [await keys.reveal(card.id)]
        assert page["cursor"] == card.id
        assert isinstance(page["cursor"], str)
        second_page = await keys.backup(cursor=page["cursor"], limit=1)
        assert second_page == {"cards": [await keys.reveal("other-card")], "cursor": None}
        for invalid in ("../another-secret", "nested/path", ""):
            with pytest.raises(BindingError):
                await keys.reveal(invalid)
        with pytest.raises(BindingError):
            await keys.backup(limit=101)
        # Already-provisioned entries retain both the key and their Vault version.
        legacy_path = "/v1/secret/data/21id-original/legacy-card"
        vault[legacy_path] = {"uid": "04010203040508", "key": prepared["key"]}
        versions[legacy_path] = 7
        assert await keys.bind("legacy-card", "04010203040508") == legacy_path
        assert versions[legacy_path] == 7
        assert (await keys.reveal("legacy-card"))["key"] == prepared["key"]


async def test_reader_and_portal_tokens_have_separate_permissions(world: World) -> None:
    portal, reader = "a" * 43, "b" * 43
    settings = world.settings.model_copy(
        update={
            "hardware_portal_token": SecretStr(portal),
            "hardware_reader_token": SecretStr(reader),
        }
    )
    app = create_app(settings)
    service = AsyncMock()
    service.card_start.return_value = {"command": NXP_COMMAND, "exchange": "d" * 43}
    app.state.hardware = service
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        route = "/auth/hardware/reader/start"
        payload = {"ceremony": "c" * 43, "uid": "04010203040506", "challenge": NXP_CHALLENGE}
        response = await client.post(
            route, json=payload, headers={"Authorization": "Bearer " + portal}
        )
        assert response.status_code == 403
        service.card_start.assert_not_awaited()
        response = await client.post(
            route, json=payload, headers={"Authorization": "Bearer " + reader}
        )
        assert response.json() == {"command": NXP_COMMAND, "exchange": "d" * 43}
        response = await client.post(
            "/auth/hardware/passkey/list",
            json={"subject": STUDENT.id},
            headers={"Authorization": "Bearer " + reader},
        )
        assert response.status_code == 403


async def test_hardware_oauth_handoff_uses_the_exact_browser_and_active_factor(
    world: World,
) -> None:
    hardware, _ = records()
    portal = AsyncMock()
    portal.bound.return_value = True
    portal.consume.return_value = True
    portal.handoff.return_value = PortalHandoff(
        "challenge", STUDENT.id, "passkey", hash_binding(BINDING + "challenge"), "credential"
    )
    login = PortalLogin(portal, world.hydra, world.users, world.audit, hardware=hardware)
    with pytest.raises(BindingError):
        await login.complete("token", OTHER)
    hardware.active.assert_not_awaited()
    portal.consume.assert_not_awaited()

    hardware.active.return_value = False
    with pytest.raises(BindingError):
        await login.complete("token", BINDING)
    portal.consume.assert_not_awaited()
    hardware.active.return_value = True
    await login.complete("token", BINDING)
    assert world.hydra.calls[-1][1]["amr"] == ["passkey"]


async def test_hardware_qr_revalidates_passkey_before_accepting_unlinked_user(world: World) -> None:
    world.users.users[STUDENT.id] = replace(STUDENT, telegram_id=None)
    hardware, _ = records()
    qr = AsyncMock()
    qr.find_one_and_delete.return_value = {
        "state": "approved",
        "challenge": "challenge",
        "subject": STUDENT.id,
        "method": "passkey",
        "credential_id": "credential",
    }
    login = QRLogin(qr, world.hydra, world.users, world.audit, hardware=hardware)
    hardware.active.return_value = False
    with pytest.raises(BindingError):
        await login.poll("poll", BINDING)
    assert world.hydra.calls == []
    hardware.active.return_value = True
    assert (await login.poll("poll", BINDING))["status"] == "approved"
    assert world.hydra.calls[-1][1]["amr"] == ["qr", "passkey"]


async def test_recovery_revokes_every_factor_even_for_unverified_students(world: World) -> None:
    store, _ = records()
    store.revoke_factors.return_value = (2, 1)
    service = Hardware(
        store, world.users, world.audit, world.hydra, PasskeyWebAuthn("localhost", ORIGIN)
    )
    assert await service.revoke_all("unverified") == {"passkeys": 2, "cards": 1}
    store.revoke_factors.assert_awaited_once_with("unverified")
    assert world.audit.events[-1][0] == "hardware.factors.revoke"
    assert world.hydra.calls == [("end_logins", {"subject": "unverified"})]


async def test_a_removed_passkey_ends_app_sign_ins_or_stays(world: World) -> None:
    store = AsyncMock()
    webauthn = PasskeyWebAuthn("localhost", ORIGIN)
    service = Hardware(store, world.users, world.audit, world.hydra, webauthn)
    world.hydra.fail_accept = True
    with pytest.raises(UpstreamError):
        await service.revoke(STUDENT.id, "key")
    store.revoke_passkey.assert_not_awaited()
    world.hydra.fail_accept = False
    await service.revoke(STUDENT.id, "key")
    store.revoke_passkey.assert_awaited_once_with(STUDENT.id, "key")
    assert world.hydra.calls == [("end_logins", {"subject": STUDENT.id})]
