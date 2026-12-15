"""Initialize or unseal the loopback Vault and write scoped local auth settings."""

import json
import os
import secrets
import sys
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from typing import Any

import httpx

VAULT = "http://127.0.0.1:8200"
LOCAL = Path(__file__).resolve().parent.parent / "examples/local/.vault-local"
POLICY = LOCAL.parent / "vault/auth-api.hcl"
ADMIN = LOCAL / "admin.json"
LEASE = LOCAL / "lease.json"
ENV = LOCAL / "auth.env"
POLICY_NAME = "21id-local-card-keys"


def _write(path: Path, value: str) -> None:
    temporary = path.with_suffix(".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(value)
    temporary.replace(path)


def _object(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _initialize(client: httpx.Client) -> dict[str, Any]:
    if client.get("/v1/sys/init").raise_for_status().json()["initialized"]:
        return _object(ADMIN)
    if ADMIN.exists():
        msg = "Vault volume and local admin file disagree. Restore the original volume first."
        raise RuntimeError(msg)
    result = (
        client.post("/v1/sys/init", json={"secret_shares": 1, "secret_threshold": 1})
        .raise_for_status()
        .json()
    )
    admin = {"unseal": result["keys_base64"][0], "token": result["root_token"]}
    _write(ADMIN, json.dumps(admin))
    return admin


def _configure(client: httpx.Client, admin: dict[str, Any]) -> None:
    if client.get("/v1/sys/seal-status").raise_for_status().json()["sealed"]:
        client.post("/v1/sys/unseal", json={"key": admin["unseal"]}).raise_for_status()
    client.headers["X-Vault-Token"] = admin["token"]
    mount = client.get("/v1/sys/mounts").raise_for_status().json().get("secret/")
    if not mount:
        client.post(
            "/v1/sys/mounts/secret", json={"type": "kv", "options": {"version": "2"}}
        ).raise_for_status()
    elif mount["type"] != "kv" or (mount["options"] or {}).get("version") != "2":
        msg = "The secret mount must be a KV v2 engine"
        raise RuntimeError(msg)
    client.post("/v1/secret/config", json={"cas_required": True}).raise_for_status()
    client.put(
        f"/v1/sys/policies/acl/{POLICY_NAME}", json={"policy": POLICY.read_text(encoding="utf-8")}
    ).raise_for_status()


def _lease(client: httpx.Client) -> dict[str, Any]:
    current = _object(LEASE) if LEASE.exists() else {}
    if current and datetime.fromisoformat(current["expires"]) > datetime.now(UTC):
        result = client.post("/v1/auth/token/lookup", json={"token": current["token"]})
        if result.is_success:
            return current
        if result.status_code not in {HTTPStatus.BAD_REQUEST, HTTPStatus.FORBIDDEN}:
            result.raise_for_status()
    result = (
        client.post(
            "/v1/auth/token/create",
            json={
                "policies": [POLICY_NAME],
                "no_default_policy": True,
                "ttl": "168h",
                "display_name": "21id-local-auth-api",
            },
        )
        .raise_for_status()
        .json()["auth"]
    )
    current = {
        "expires": (datetime.now(UTC) + timedelta(seconds=result["lease_duration"])).isoformat(),
        "token": result["client_token"],
        "portal": current.get("portal") or secrets.token_urlsafe(48),
        "reader": current.get("reader") or secrets.token_urlsafe(48),
    }
    _write(LEASE, json.dumps(current))
    return current


def main() -> None:
    LOCAL.mkdir(mode=0o700, parents=True, exist_ok=True)
    with httpx.Client(
        base_url=VAULT, trust_env=False, transport=httpx.HTTPTransport(retries=5)
    ) as client:
        admin = _initialize(client)
        _configure(client, admin)
        lease = _lease(client)
    _write(
        ENV,
        f"HARDWARE_VAULT_URL={VAULT}\n"
        f"HARDWARE_VAULT_TOKEN={lease['token']}\n"
        f"HARDWARE_PORTAL_TOKEN={lease['portal']}\n"
        f"HARDWARE_READER_TOKEN={lease['reader']}\n",
    )
    print(
        "Local Vault is unsealed; scoped auth settings are in examples/local/.vault-local/auth.env"
    )


if __name__ == "__main__":
    try:
        main()
    except httpx.ConnectError:
        print("Vault is unreachable at 127.0.0.1:8200", file=sys.stderr)
        raise SystemExit(1) from None
