"""Create or update the built-in public OAuth client of 21ID CLI: `python -m app.register_cli`."""

from urllib.parse import quote

import httpx

from app.application.claims import CLI_SCOPES
from app.config import get_settings

DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"


def client_definition(client_id: str) -> dict[str, object]:
    return {
        "client_id": client_id,
        "client_name": "21ID CLI",
        "token_endpoint_auth_method": "none",
        "grant_types": [DEVICE_GRANT, "refresh_token"],
        "response_types": [],
        "redirect_uris": [],
        "scope": " ".join(sorted(CLI_SCOPES)),
        "metadata": {"tier": "first-party"},
    }


def register(hydra: httpx.Client, client_id: str) -> None:
    """Safe to run on every deployment."""
    client = client_definition(client_id)
    response = hydra.post("/admin/clients", json=client)
    if response.status_code == httpx.codes.CONFLICT:
        response = hydra.put(f"/admin/clients/{quote(client_id, safe='')}", json=client)
    response.raise_for_status()


def main() -> None:
    settings = get_settings()
    with httpx.Client(
        base_url=settings.hydra_admin_url, timeout=settings.hydra_timeout_seconds
    ) as hydra:
        register(hydra, settings.cli_client_id)


if __name__ == "__main__":
    main()
