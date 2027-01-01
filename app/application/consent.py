"""Consent orchestration: what the student agrees to share, and cancel."""

import hashlib
import logging
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from app.application.claims import CLI_SCOPES, FIRST_PARTY_SCOPES, AppProfile
from app.application.ports import (
    ConsentChallenge,
    HydraClient,
    client_domain,
    prompts,
    silent_allowed,
)
from app.domain.errors import (
    AttemptStateError,
    NotFoundError,
    SandboxDeniedError,
    UserNotVerifiedError,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable

    from app.application.claims import AppActions, ClaimsService, ScopeSpec
    from app.application.ports import ClientInfo
    from app.domain.attempt import AuditLog
    from app.domain.user import UserRepository, UserView

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ConsentPrompt:
    consent: ConsentChallenge
    domain: str
    locked: tuple[ScopeSpec, ...]
    optional: tuple[ScopeSpec, ...]
    actions: tuple[ScopeSpec, ...]
    ongoing: bool
    app: AppProfile
    user: UserView
    first_party: bool = False


@dataclass(frozen=True, slots=True)
class ConsentRedirect:
    url: str


class SandboxAccess(Protocol):
    async def permits(self, app_id: str, client_id: str, subject: str) -> bool: ...


class ConsentService:
    def __init__(  # noqa: PLR0913
        self,
        *,
        hydra: HydraClient,
        users: UserRepository,
        audit: AuditLog,
        claims: ClaimsService,
        remember: bool,
        remember_for: int,
        sandbox_access: SandboxAccess | None = None,
        actions: AppActions | None = None,
        docs_client_id: str = "21id-docs",
        cli_client_id: str = "21id-cli",
        portal_client_id: str = "21id-portal",
    ) -> None:
        self._hydra = hydra
        self._users = users
        self._audit = audit
        self._claims = claims
        self._remember = remember
        self._remember_for = remember_for
        self._sandbox_access = sandbox_access
        self._actions = actions
        self._docs_client_id = docs_client_id
        self._cli_client_id = cli_client_id
        self._portal_client_id = portal_client_id

    def is_first_party(self, client_id: str) -> bool:
        """Tell 21ID's own docs and CLI from other apps, by id and never by client metadata."""
        return client_id in {self._docs_client_id, self._cli_client_id}

    async def app_profile(self, client_id: str) -> AppProfile:
        """Return what the app's developer registered to be shown to students."""
        return await self._actions.profile(client_id) if self._actions else AppProfile()

    async def scope_catalog(self) -> list[ScopeSpec]:
        """Built-in scopes plus approved cross-app actions."""
        catalog = list(self._claims.catalog.values())
        if self._actions:
            catalog += await self._actions.actions(None, sandbox=False)
        return catalog

    async def describe(
        self, scopes: Iterable[str], lang: str, *, sandbox: bool = False
    ) -> list[dict[str, object]]:
        """Titles of the known requested scopes, for the Telegram consent request."""
        specs = await self._specs(scopes, sandbox=sandbox)
        return [
            {
                "id": name,
                "title": spec.title(lang),
                "sensitive": spec.sensitive,
                "provider": spec.provider is not None,
            }
            for name, spec in specs.items()
            if name != "openid"
        ]

    async def begin(
        self, challenge: str, *, device_hint: str = ""
    ) -> ConsentPrompt | ConsentRedirect:
        consent = await self._hydra.get_consent(challenge)
        # The portal is 21ID itself: there is nothing to ask the student.
        if consent.client.id == self._portal_client_id:
            return ConsentRedirect(
                await self._grant(
                    consent,
                    consent.requested_scope,
                    consent.requested_scope,
                    skipped=True,
                    device_hint=device_hint,
                )
            )
        user = await self._require_student(consent)
        specs = await self._client_specs(consent.client, consent.requested_scope)
        if remembered := await self._remembered(consent, specs):
            granted, expires_at = remembered
            return ConsentRedirect(
                await self._grant(
                    consent,
                    consent.requested_scope,
                    granted,
                    skipped=True,
                    device_hint=device_hint,
                    until=expires_at,
                )
            )
        return ConsentPrompt(
            consent,
            client_domain(consent.request_url, consent.client),
            locked=tuple(s for s in specs.values() if s.locked),
            optional=tuple(s for s in specs.values() if not s.locked and not s.provider),
            actions=tuple(s for s in specs.values() if s.provider),
            ongoing="offline_access" in specs,
            app=await self.app_profile(consent.client.id),
            user=user,
            first_party=self.is_first_party(consent.client.id),
        )

    async def accept(self, challenge: str, selected: list[str], *, device_hint: str = "") -> str:
        # Re-read from Hydra: the form is never trusted for what was requested.
        consent = await self._hydra.get_consent(challenge)
        return await self._grant(
            consent, consent.requested_scope, selected, skipped=False, device_hint=device_hint
        )

    async def accept_from_chat(
        self,
        consent_challenge: str,
        *,
        user_id: str,
        client_id: str,
        requested: frozenset[str],
        granted: list[str],
        device_hint: str = "",
    ) -> str:
        """Apply the answer given in Telegram; only if it still matches and nothing is sensitive."""
        consent = await self._hydra.get_consent(consent_challenge)
        if (
            consent.subject != user_id
            or consent.client.id != client_id
            or frozenset(consent.requested_scope) != requested
        ):
            raise AttemptStateError
        specs = await self._client_specs(consent.client, consent.requested_scope)
        if any(spec.sensitive or spec.provider for spec in specs.values()):
            raise AttemptStateError
        return await self._grant(
            consent,
            consent.requested_scope,
            granted,
            skipped=False,
            device_hint=device_hint,
            via="chat",
        )

    async def login_session(self, challenge: str) -> str:
        return (await self._hydra.get_consent(challenge)).login_session

    async def request_url(self, challenge: str) -> str:
        return (await self._hydra.get_consent(challenge)).request_url

    async def reject(self, challenge: str) -> str:
        consent = await self._hydra.get_consent(challenge)
        url = await self._hydra.reject_consent(
            challenge, error="access_denied", description="The student denied the request."
        )
        await self._audit.record(
            "consent.rejected",
            user_id=consent.subject,
            client_id=consent.client.id,
            client_name=consent.client.name,
        )
        return url

    async def _specs(self, scopes: Iterable[str], *, sandbox: bool) -> dict[str, ScopeSpec]:
        """Known scopes in request order; unknown and unavailable actions are dropped."""
        wanted = list(scopes)
        specs = {s: self._claims.catalog[s] for s in wanted if s in self._claims.catalog}
        action_ids = [s for s in wanted if s.startswith("app.")]
        if action_ids and self._actions:
            for spec in await self._actions.actions(action_ids, sandbox=sandbox):
                specs[spec.name] = spec
        return {s: specs[s] for s in wanted if s in specs}

    async def _client_specs(
        self, client: ClientInfo, requested: Collection[str]
    ) -> dict[str, ScopeSpec]:
        """Narrow the requested scopes to the ones this client is registered for.

        The CLI cannot work without `apps:manage`, so for it the permission is part of signing
        in; the client is known by the configured id, never by its name or the request.
        """
        allowed = [s for s in requested if s in client.scopes]
        if client.id == self._cli_client_id:
            allowed = [s for s in allowed if s in CLI_SCOPES]
        elif client.id != self._docs_client_id:
            allowed = [s for s in allowed if s not in FIRST_PARTY_SCOPES]
        specs = await self._specs(allowed, sandbox=client.is_sandbox)
        required = (await self.app_profile(client.id)).required
        specs = {
            name: replace(spec, locked=True) if name in required else spec
            for name, spec in specs.items()
        }
        if client.id == self._cli_client_id:
            # Signing in on a computer lasts: no separate box for ongoing access.
            for name in ("apps:manage", "offline_access"):
                if name in specs:
                    specs[name] = replace(specs[name], locked=True)
        return specs

    def _may_remember(self, consent: ConsentChallenge) -> bool:
        """Tell whether the answer may be reused: never for managing apps, the CLI or a device."""
        return (
            self._remember
            and consent.client.id not in {self._cli_client_id, self._portal_client_id}
            and FIRST_PARTY_SCOPES.isdisjoint(consent.requested_scope)
            and silent_allowed(consent.request_url)
        )

    async def _remembered(
        self, consent: ConsentChallenge, specs: dict[str, ScopeSpec]
    ) -> tuple[frozenset[str], datetime] | None:
        """Return the scopes already agreed to and until when, or None if the student must be asked.

        Hydra's own `skip` is not enough: it asks again whenever an optional scope was left off.
        For each scope the newest answer counts. The answers live in Hydra only, so revoking
        the app's access forgets them.
        """
        if not self._may_remember(consent) or "consent" in prompts(consent.request_url):
            return None
        decided: dict[str, bool] = {}
        until: list[datetime] = []
        for past in await self._hydra.past_consents(consent.subject, consent.client.id):
            news = past.requested.intersection(consent.requested_scope) - decided.keys()
            if news:
                decided |= {scope: scope in past.granted for scope in news}
                until.append(past.expires_at)
        if any(scope not in decided for scope in consent.requested_scope) or any(
            spec.locked and not decided[name] for name, spec in specs.items()
        ):
            return None
        return frozenset(scope for scope, granted in decided.items() if granted), min(until)

    async def _grant(
        self,
        consent: ConsentChallenge,
        requested: Collection[str],
        selected: Collection[str],
        *,
        skipped: bool,
        device_hint: str,
        via: str = "page",
        until: datetime | None = None,
    ) -> str:
        user = await self._require_student(consent)
        specs = await self._client_specs(consent.client, requested)
        granted = [name for name, spec in specs.items() if spec.locked or name in selected]
        first_party = self.is_first_party(consent.client.id)
        remember = self._may_remember(consent)
        # A repeated answer keeps the end of the first one.
        remember_for = (
            max(1, int((until - datetime.now(UTC)).total_seconds()))
            if until
            else self._remember_for
        )
        url = await self._hydra.accept_consent(
            consent.challenge,
            grant_scope=granted,
            id_token_claims=self._claims.claims_for(
                user, granted, sandbox=consent.client.is_sandbox
            )
            | (
                {"credential": consent.credential}
                if consent.credential and consent.client.id == self._portal_client_id
                else {}
            ),
            remember=remember,
            remember_for=remember_for if remember else 0,
            # The docs console and the CLI act only for so long after a real sign-in.
            # `grant` names this sign-in, so that the portal can list and end it.
            access_token_claims={
                "auth_time": consent.auth_time,
                "grant": hashlib.sha256(consent.challenge.encode()).hexdigest()[:32],
            }
            if first_party and consent.auth_time
            else None,
        )
        await self._audit.record(
            "consent.granted",
            user_id=user.id,
            client_id=consent.client.id,
            client_name=consent.client.name,
            scopes=granted,
            skipped=skipped,
            device_hint=device_hint,
            via=via,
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
