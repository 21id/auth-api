"""Ports the application layer depends on, plus the Hydra request models."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import parse_qs, urlencode, urlsplit

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    from app.domain.methods import OutboundRequest


@dataclass(frozen=True, slots=True)
class ClientInfo:
    id: str
    name: str
    redirect_uris: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    subject_type: str = "public"
    # Scopes registered for the client in Hydra; nothing else can be granted.
    scopes: frozenset[str] = frozenset()

    @property
    def is_sandbox(self) -> bool:
        return "test_app_id" in self.metadata

    @property
    def test_app_id(self) -> str:
        value = self.metadata.get("test_app_id")
        return value if isinstance(value, str) else ""

    @property
    def security_reviewed(self) -> bool:
        return self.metadata.get("security_reviewed") is True

    @property
    def device_name(self) -> str:
        return str(self.metadata.get("device_name", ""))

    @property
    def room(self) -> str:
        return str(self.metadata.get("room", ""))


@dataclass(frozen=True, slots=True)
class LoginChallenge:
    challenge: str
    client: ClientInfo
    request_url: str
    requested_scope: tuple[str, ...]
    skip: bool = False
    subject: str = ""
    # The browser's login session in Hydra.
    session: str = ""


@dataclass(frozen=True, slots=True)
class ConsentChallenge:
    challenge: str
    subject: str
    client: ClientInfo
    request_url: str
    requested_scope: tuple[str, ...]
    skip: bool = False
    # From the context our own login acceptance passed to Hydra.
    attempt_id: str = ""
    # When the student last proved who they are; None for skipped or remembered sign-ins.
    auth_time: int | None = None
    # The passkey, card or face behind a QR approval; told to the portal only.
    credential: str = ""
    # The browser's login session in Hydra.
    login_session: str = ""


@dataclass(frozen=True, slots=True)
class PastConsent:
    """An answer Hydra still remembers."""

    requested: frozenset[str]
    granted: frozenset[str]
    answered_at: datetime
    expires_at: datetime


async def proof_page(hydra: HydraClient, challenge: str, first_party: frozenset[str]) -> str | None:
    """Where to send a sign-in of unknown age that is for 21ID's own CLI or docs.

    They act on how old a sign-in is, so the student approves it in Telegram first.
    """
    if first_party and (await hydra.get_login(challenge)).client.id in first_party:
        return "/auth/login?" + urlencode({"login_challenge": challenge})
    return None


def silent_allowed(request_url: str) -> bool:
    """Whether a remembered sign-in or answer may stand in for the student.

    Never for a device code, which someone else may have sent, and never for a redirect
    address that another program could have claimed (RFC 8252, section 8.6).
    """
    url = urlsplit(request_url)
    redirect = parse_qs(url.query).get("redirect_uri", [""])[0]
    return url.path == "/oauth2/auth" and urlsplit(redirect).scheme == "https"


def prompts(request_url: str) -> frozenset[str]:
    """Return what the app insists on showing: the values of the `prompt` parameter."""
    values = parse_qs(urlsplit(request_url).query).get("prompt", [])
    return frozenset(" ".join(values).split())


def client_domain(request_url: str, client: ClientInfo) -> str:
    """Host the user will be sent back to: the actual redirect_uri, not the display name."""
    redirect = next(iter(parse_qs(urlsplit(request_url).query).get("redirect_uri", [])), "")
    if not redirect and client.redirect_uris:
        redirect = client.redirect_uris[0]
    return urlsplit(redirect).hostname or ""


@dataclass(frozen=True, slots=True)
class DeviceRequest:
    """The device that asked for a device-flow code."""

    client_id: str
    ip: str
    device: str
    city: str | None = None
    country: str | None = None


class DeviceRequests(Protocol):
    async def put(self, user_code: str, request: DeviceRequest, ttl: int) -> None: ...

    async def get(self, user_code: str) -> DeviceRequest | None: ...


class HydraClient(Protocol):
    async def get_login(self, challenge: str) -> LoginChallenge: ...

    async def remembered_auth_time(self, session: str) -> int | None:
        """When the student really signed in to this Hydra session, if known."""
        ...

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
        """Return the URL to redirect the browser to; `context` reaches the consent request."""
        ...

    async def reject_login(self, challenge: str, *, error: str, description: str) -> str: ...

    async def get_consent(self, challenge: str) -> ConsentChallenge: ...

    async def accept_consent(
        self,
        challenge: str,
        *,
        grant_scope: Sequence[str],
        id_token_claims: Mapping[str, Any],
        remember: bool,
        remember_for: int,
        access_token_claims: Mapping[str, Any] | None = None,
    ) -> str: ...

    async def end_logins(self, subject: str) -> None:
        """Forget the student's remembered sign-ins in every browser."""
        ...

    async def past_consents(self, subject: str, client_id: str) -> list[PastConsent]:
        """Answers to this app that are still remembered, newest first."""
        ...

    async def reject_consent(self, challenge: str, *, error: str, description: str) -> str: ...

    async def accept_device(self, device_challenge: str, *, user_code: str) -> str: ...

    async def accept_logout(self, challenge: str) -> str: ...


class RequestPublisher(Protocol):
    async def publish(self, request: OutboundRequest) -> None:
        """Sign and enqueue for the bot; raise UpstreamError if it cannot be queued."""
        ...


class AttemptLimiter(Protocol):
    """Limits keyed by source IP and student, so one source cannot lock out another."""

    async def admit_source(self, source: str) -> None:
        """Count one start request of the source, known student or not; raise RateLimitedError."""
        ...

    async def begin(self, user_id: str, attempt_id: str, *, ttl: int, source: str) -> None:
        """Admit one new attempt or raise AttemptLockedError / RateLimitedError.

        Takes the source's single "open attempt" slot for the student, held until `release`
        or `ttl`.
        """
        ...

    async def release(self, user_id: str, attempt_id: str, *, source: str) -> None: ...

    async def check_open(self, user_id: str, source: str) -> None:
        """Raise if the source is blocked (not me) or cooling down (wrong codes)."""
        ...

    async def not_me(self, user_id: str, source: str) -> None:
        """Block the source for this student with an exponentially growing cool-down."""
        ...

    async def otp_failed(self, user_id: str, source: str) -> None: ...

    async def trust(self, user_id: str, source: str) -> None:
        """Remember a source the student completed a sign-in from."""
        ...
