"""Ports the application layer depends on, plus the Hydra request models."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import parse_qs, urlsplit

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from app.domain.methods import OutboundRequest


@dataclass(frozen=True, slots=True)
class ClientInfo:
    id: str
    name: str
    redirect_uris: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    subject_type: str = "public"

    @property
    def is_sandbox(self) -> bool:
        return "test_app_id" in self.metadata

    @property
    def test_app_id(self) -> str:
        value = self.metadata.get("test_app_id")
        return value if isinstance(value, str) else ""

    @property
    def tier(self) -> str:
        """Trust tier from client metadata: "first-party", "trusted" or "" (unverified)."""
        value = self.metadata.get("tier", "")
        return value if value in {"first-party", "trusted"} else ""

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


@dataclass(frozen=True, slots=True)
class ConsentChallenge:
    challenge: str
    subject: str
    client: ClientInfo
    request_url: str
    requested_scope: tuple[str, ...]
    skip: bool = False


def client_domain(request_url: str, client: ClientInfo) -> str:
    """Host the user will be sent back to: the actual redirect_uri, not the display name."""
    redirect = next(iter(parse_qs(urlsplit(request_url).query).get("redirect_uri", [])), "")
    if not redirect and client.redirect_uris:
        redirect = client.redirect_uris[0]
    return urlsplit(redirect).hostname or ""


class HydraClient(Protocol):
    async def get_login(self, challenge: str) -> LoginChallenge: ...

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
        """Return the URL to redirect the browser to."""
        ...

    async def get_consent(self, challenge: str) -> ConsentChallenge: ...

    async def accept_consent(
        self,
        challenge: str,
        *,
        grant_scope: Sequence[str],
        id_token_claims: Mapping[str, Any],
        remember: bool,
        remember_for: int,
    ) -> str: ...

    async def reject_consent(self, challenge: str, *, error: str, description: str) -> str: ...

    async def accept_device(self, device_challenge: str, *, user_code: str) -> str: ...

    async def accept_logout(self, challenge: str) -> str: ...


class RequestPublisher(Protocol):
    async def publish(self, request: OutboundRequest) -> None:
        """Sign and enqueue for the bot; raise UpstreamError if it cannot be queued."""
        ...


class AttemptLimiter(Protocol):
    async def begin(self, user_id: str, attempt_id: str, *, ttl: int, client_ip: str) -> None:
        """Admit one new attempt or raise AttemptLockedError / RateLimitedError.

        Takes the user's single "open attempt" slot, held until `release` or `ttl`.
        """
        ...

    async def release(self, user_id: str, attempt_id: str) -> None: ...

    async def check_open(self, user_id: str) -> None:
        """Raise if the user is locked (not me) or cooling down (too many wrong codes)."""
        ...

    async def not_me(self, user_id: str) -> None:
        """Lock the user (all challenges) with an exponentially growing cool-down."""
        ...

    async def otp_failed(self, user_id: str) -> None: ...
