class DomainError(Exception):
    """Base class for errors raised by domain/application code."""


class NotFoundError(DomainError):
    def __init__(self, resource: str, identifier: object) -> None:
        super().__init__(f"{resource} {identifier} not found")
        self.resource = resource
        self.identifier = identifier


class UserNotVerifiedError(DomainError):
    """The student exists but has not finished verification in the bot."""


class MethodUnavailableError(DomainError):
    """The auth method is unknown or cannot be used for this user."""


class FallbackNotAllowedError(DomainError):
    """A fallback method was requested while the policy forbids it."""


class AttemptLockedError(DomainError):
    """The user reported "not me": the login challenge is locked."""


class AttemptStateError(DomainError):
    """The attempt is not in a state that allows the requested operation."""


class BindingError(DomainError):
    """The browser does not own the attempt (missing/wrong binding cookie)."""


class InvalidSignatureError(DomainError):
    """A channel message failed HMAC verification or is malformed/expired."""


class UpstreamError(DomainError):
    """The OAuth server (Hydra) rejected or failed a request."""


class LoginRestartRequiredError(DomainError):
    """The login request allows no more attempts; the app must start a new one."""


class DeviceRestartRequiredError(DomainError):
    """A device code was already used; only a new code from the device can start over."""


class RateLimitedError(DomainError):
    """Too many attempts were started or codes guessed; try again later."""


class SandboxDeniedError(DomainError):
    """The student is outside the test client's access list."""
