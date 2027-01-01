"""Hydra admin API client (https://www.ory.sh/docs/hydra/reference/api)."""

import hmac
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol

import httpx

from app.application.ports import ClientInfo, ConsentChallenge, LoginChallenge, PastConsent
from app.domain.errors import NotFoundError, UpstreamError

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

_GONE = frozenset({404, 410})
# Methods whose sign-in is completed right after the student passes the check.
# A code or tap just now. A face, card or QR approval proves no fresh sign-in by itself.
_FRESH_AMR = {"tg_push", "otp_tg", "otp_email"}


def _client(data: Mapping[str, Any]) -> ClientInfo:
    return ClientInfo(
        id=str(data.get("client_id", "")),
        name=str(data.get("client_name") or data.get("client_id", "")),
        redirect_uris=tuple(data.get("redirect_uris") or ()),
        metadata=data.get("metadata") or {},
        subject_type=data.get("subject_type") or "public",
        scopes=frozenset(str(data.get("scope") or "").split()),
    )


class LoginMemory(Protocol):
    async def put(self, session: str, auth_time: int) -> None: ...

    async def get(self, session: str) -> int | None: ...


class HydraAdminClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        sandbox_key: bytes,
        portal_client_id: str = "",
        memory: LoginMemory | None = None,
    ) -> None:
        self._memory = memory
        self._portal_client_id = portal_client_id
        self._http = http
        self._sandbox_key = sandbox_key

    async def _call(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str],
        body: Mapping[str, object] | None = None,
        gone: frozenset[int] = _GONE,
    ) -> dict[str, Any]:
        try:
            response = await self._http.request(
                method, f"/admin/oauth2/auth/requests/{path}", params=params, json=body
            )
        except httpx.HTTPError as exc:
            msg = "hydra unreachable"
            raise UpstreamError(msg) from exc
        if response.status_code in gone:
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
            session=str(data.get("session_id") or ""),
        )

    async def remembered_auth_time(self, session: str) -> int | None:
        return await self._memory.get(session) if self._memory and session else None

    async def accept_login(
        self,
        challenge: str,
        *,
        subject: str,
        amr: Sequence[str],
        acr: str,
        remember: bool,
        remember_for: int,
        context: Mapping[str, str] | None = None,
        auth_time: int | None = None,
    ) -> str:
        login = await self.get_login(challenge)
        body: dict[str, Any] = {
            "subject": subject,
            # Signing out of the portal must not leave a session that signs in to apps.
            "remember": remember and login.client.id != self._portal_client_id,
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
        if auth_time is None and _FRESH_AMR.intersection(amr):
            auth_time = int(time.time())
        if auth_time is None and login.skip:
            # "Continue as" keeps the time of the sign-in that is being continued.
            auth_time = await self.remembered_auth_time(login.session)
        elif auth_time is not None and self._memory and login.session:
            await self._memory.put(login.session, auth_time)
        if context or auth_time is not None:
            body["context"] = dict(context or {})
            if auth_time is not None:
                body["context"]["auth_time"] = auth_time
        data = await self._call(
            "PUT", "login/accept", params={"login_challenge": challenge}, body=body
        )
        return str(data["redirect_to"])

    async def reject_login(self, challenge: str, *, error: str, description: str) -> str:
        data = await self._call(
            "PUT",
            "login/reject",
            params={"login_challenge": challenge},
            body={"error": error, "error_description": description},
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
            attempt_id=str((data.get("context") or {}).get("attempt_id") or ""),
            auth_time=(data.get("context") or {}).get("auth_time"),
            credential=str((data.get("context") or {}).get("credential") or ""),
            login_session=str(data.get("login_session_id") or ""),
        )

    async def accept_consent(
        self,
        challenge: str,
        *,
        grant_scope: Sequence[str],
        id_token_claims: Mapping[str, Any],
        remember: bool,
        remember_for: int,
        access_token_claims: Mapping[str, Any] | None = None,
    ) -> str:
        session = {"id_token": dict(id_token_claims)}
        if access_token_claims:
            session["access_token"] = dict(access_token_claims)
        body = {
            "grant_scope": list(grant_scope),
            "remember": remember,
            "remember_for": remember_for,
            "session": session,
        }
        data = await self._call(
            "PUT", "consent/accept", params={"consent_challenge": challenge}, body=body
        )
        return str(data["redirect_to"])

    async def end_logins(self, subject: str) -> None:
        try:
            response = await self._http.delete(
                "/admin/oauth2/auth/sessions/login", params={"subject": subject}
            )
        except httpx.HTTPError as exc:
            msg = "hydra unreachable"
            raise UpstreamError(msg) from exc
        if response.is_error and response.status_code != httpx.codes.NOT_FOUND:
            msg = f"hydra returned {response.status_code}"
            raise UpstreamError(msg)

    async def past_consents(self, subject: str, client_id: str) -> list[PastConsent]:
        now = datetime.now(UTC)
        found = []
        # Hydra can neither filter by client nor sort, so every page counts.
        url: str | None = "/admin/oauth2/auth/sessions/consent"
        params: dict[str, str] | None = {"subject": subject, "page_size": "500"}
        while url:
            try:
                response = await self._http.get(url, params=params)
            except httpx.HTTPError as exc:
                msg = "hydra unreachable"
                raise UpstreamError(msg) from exc
            if response.is_error:
                msg = f"hydra returned {response.status_code}"
                raise UpstreamError(msg)
            for row in response.json() or []:
                request = row["consent_request"]
                if request["client"]["client_id"] != client_id or not row.get("remember"):
                    continue
                answered_at = datetime.fromisoformat(row["handled_at"])
                expires_at = answered_at + timedelta(seconds=row["remember_for"])
                if expires_at > now:
                    found.append(
                        PastConsent(
                            frozenset(request.get("requested_scope") or ()),
                            frozenset(row.get("grant_scope") or ()),
                            answered_at,
                            expires_at,
                        )
                    )
            # The link is relative and carries every parameter.
            url, params = response.links.get("next", {}).get("url"), None
        return sorted(found, key=lambda past: past.answered_at, reverse=True)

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
            # Hydra answers 400 for a wrong or expired code.
            gone=_GONE | {400},
        )
        return str(data["redirect_to"])

    async def accept_logout(self, challenge: str) -> str:
        data = await self._call("PUT", "logout/accept", params={"logout_challenge": challenge})
        return str(data["redirect_to"])
