"""Hydra admin API client (https://www.ory.sh/docs/hydra/reference/api)."""

import hmac
from typing import TYPE_CHECKING, Any

import httpx

from app.application.ports import ClientInfo, ConsentChallenge, LoginChallenge
from app.domain.errors import NotFoundError, UpstreamError

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

_GONE = {404, 410}


def _client(data: Mapping[str, Any]) -> ClientInfo:
    return ClientInfo(
        id=str(data.get("client_id", "")),
        name=str(data.get("client_name") or data.get("client_id", "")),
        redirect_uris=tuple(data.get("redirect_uris") or ()),
        metadata=data.get("metadata") or {},
        subject_type=data.get("subject_type") or "public",
    )


class HydraAdminClient:
    def __init__(self, http: httpx.AsyncClient, sandbox_key: bytes) -> None:
        self._http = http
        self._sandbox_key = sandbox_key

    async def _call(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str],
        body: Mapping[str, object] | None = None,
    ) -> dict[str, Any]:
        try:
            response = await self._http.request(
                method, f"/admin/oauth2/auth/requests/{path}", params=params, json=body
            )
        except httpx.HTTPError as exc:
            msg = "hydra unreachable"
            raise UpstreamError(msg) from exc
        if response.status_code in _GONE:
            kind = "challenge"
            raise NotFoundError(kind, path)
        if response.is_error:
            msg = f"hydra returned {response.status_code}"
            raise UpstreamError(msg)
        return response.json()

    async def get_login(self, challenge: str) -> LoginChallenge:
        data = await self._call("GET", "login", params={"login_challenge": challenge})
        return LoginChallenge(
            challenge=challenge,
            client=_client(data.get("client", {})),
            request_url=data.get("request_url", ""),
            requested_scope=tuple(data.get("requested_scope") or ()),
            skip=bool(data.get("skip")),
            subject=data.get("subject", ""),
        )

    async def accept_login(
        self,
        challenge: str,
        *,
        subject: str,
        amr: Sequence[str],
        acr: str,
        remember: bool,
        remember_for: int,
    ) -> str:
        login = await self.get_login(challenge)
        body: dict[str, Any] = {
            "subject": subject,
            "remember": remember,
            "remember_for": remember_for,
        }
        if login.client.is_sandbox:
            if login.client.subject_type != "pairwise":
                msg = "sandbox client must use pairwise subjects"
                raise UpstreamError(msg)
            body["force_subject_identifier"] = hmac.digest(
                self._sandbox_key, f"{login.client.id}:{subject}".encode(), "sha256"
            ).hex()
        if amr:
            body["amr"] = list(amr)
        if acr:
            body["acr"] = acr
        data = await self._call(
            "PUT", "login/accept", params={"login_challenge": challenge}, body=body
        )
        return str(data["redirect_to"])

    async def get_consent(self, challenge: str) -> ConsentChallenge:
        data = await self._call("GET", "consent", params={"consent_challenge": challenge})
        return ConsentChallenge(
            challenge=challenge,
            subject=data.get("subject", ""),
            client=_client(data.get("client", {})),
            request_url=data.get("request_url", ""),
            requested_scope=tuple(data.get("requested_scope") or ()),
            skip=bool(data.get("skip")),
        )

    async def accept_consent(
        self,
        challenge: str,
        *,
        grant_scope: Sequence[str],
        id_token_claims: Mapping[str, Any],
        remember: bool,
        remember_for: int,
    ) -> str:
        body = {
            "grant_scope": list(grant_scope),
            "remember": remember,
            "remember_for": remember_for,
            "session": {"id_token": dict(id_token_claims)},
        }
        data = await self._call(
            "PUT", "consent/accept", params={"consent_challenge": challenge}, body=body
        )
        return str(data["redirect_to"])

    async def reject_consent(self, challenge: str, *, error: str, description: str) -> str:
        data = await self._call(
            "PUT",
            "consent/reject",
            params={"consent_challenge": challenge},
            body={"error": error, "error_description": description},
        )
        return str(data["redirect_to"])

    async def accept_device(self, device_challenge: str, *, user_code: str) -> str:
        data = await self._call(
            "PUT",
            "device/accept",
            params={"device_challenge": device_challenge},
            body={"user_code": user_code},
        )
        return str(data["redirect_to"])

    async def accept_logout(self, challenge: str) -> str:
        data = await self._call("PUT", "logout/accept", params={"logout_challenge": challenge})
        return str(data["redirect_to"])
