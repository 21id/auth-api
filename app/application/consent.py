"""Consent orchestration: what the student agrees to share, and cancel."""

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from app.application.ports import ConsentChallenge, HydraClient, client_domain
from app.domain.errors import NotFoundError, SandboxDeniedError, UserNotVerifiedError

if TYPE_CHECKING:
    from app.application.claims import ClaimsService, ScopeSpec
    from app.domain.attempt import AuditLog
    from app.domain.user import UserRepository, UserView

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ConsentPrompt:
    consent: ConsentChallenge
    domain: str
    locked: tuple[str, ...]
    optional: tuple[str, ...]
    user: UserView


@dataclass(frozen=True, slots=True)
class ConsentRedirect:
    url: str


class SandboxAccess(Protocol):
    async def permits(self, app_id: str, client_id: str, subject: str) -> bool: ...


class ConsentService:
    def __init__(
        self,
        *,
        hydra: HydraClient,
        users: UserRepository,
        audit: AuditLog,
        claims: ClaimsService,
        remember: bool,
        remember_for: int,
        sandbox_access: SandboxAccess | None = None,
    ) -> None:
        self._hydra = hydra
        self._users = users
        self._audit = audit
        self._claims = claims
        self._remember = remember
        self._remember_for = remember_for
        self._sandbox_access = sandbox_access

    def scope_catalog(self) -> tuple[ScopeSpec, ...]:
        return tuple(self._claims.catalog.values())

    async def begin(
        self, challenge: str, *, device_hint: str = ""
    ) -> ConsentPrompt | ConsentRedirect:
        consent = await self._hydra.get_consent(challenge)
        if consent.skip and "offline_access" in consent.requested_scope:
            return ConsentRedirect(
                await self._grant(
                    consent, list(consent.requested_scope), skipped=True, device_hint=device_hint
                )
            )
        user = await self._require_student(consent)
        catalog = self._claims.catalog
        known = [s for s in consent.requested_scope if s in catalog]
        return ConsentPrompt(
            consent,
            client_domain(consent.request_url, consent.client),
            locked=tuple(s for s in known if catalog[s].locked),
            optional=tuple(s for s in known if not catalog[s].locked),
            user=user,
        )

    async def accept(self, challenge: str, selected: list[str], *, device_hint: str = "") -> str:
        # Re-read from Hydra: the form is never trusted for what was requested.
        consent = await self._hydra.get_consent(challenge)
        granted = self._claims.grantable(consent.requested_scope, selected)
        return await self._grant(consent, granted, skipped=False, device_hint=device_hint)

    async def request_url(self, challenge: str) -> str:
        return (await self._hydra.get_consent(challenge)).request_url

    async def reject(self, challenge: str) -> str:
        url = await self._hydra.reject_consent(
            challenge, error="access_denied", description="The student denied the request."
        )
        await self._audit.record("consent.rejected")
        return url

    async def _grant(
        self, consent: ConsentChallenge, scopes: list[str], *, skipped: bool, device_hint: str
    ) -> str:
        user = await self._require_student(consent)
        granted = self._claims.grantable(scopes, scopes)
        remember = self._remember and "offline_access" in granted
        url = await self._hydra.accept_consent(
            consent.challenge,
            grant_scope=granted,
            id_token_claims=self._claims.claims_for(
                user, granted, sandbox=consent.client.is_sandbox
            ),
            remember=remember,
            remember_for=self._remember_for if remember else 0,
        )
        await self._audit.record(
            "consent.granted",
            user_id=user.id,
            client_id=consent.client.id,
            client_name=consent.client.name,
            scopes=granted,
            skipped=skipped,
            device_hint=device_hint,
        )
        return url

    async def _require_student(self, consent: ConsentChallenge) -> UserView:
        user = await self._users.get_by_id(consent.subject)
        if user is None:
            kind = "user"
            raise NotFoundError(kind, consent.subject)
        if not user.is_verified:
            raise UserNotVerifiedError
        client = consent.client
        if client.is_sandbox and (
            client.subject_type != "pairwise"
            or self._sandbox_access is None
            or not await self._sandbox_access.permits(client.test_app_id, client.id, user.id)
        ):
            raise SandboxDeniedError
        return user
