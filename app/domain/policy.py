from dataclasses import dataclass
from ipaddress import IPv6Address, ip_address, ip_network

from app.domain.attempt import FailReason


@dataclass(frozen=True, slots=True)
class FlowPolicy:
    """Which methods run in which order, and when a fallback is allowed. Pure configuration."""

    primary: str = "tg_push"
    fallbacks: tuple[str, ...] = ("otp_telegram", "otp_email")
    push_ttl_seconds: int = 120
    otp_ttl_seconds: int = 300
    otp_max_tries: int = 5
    max_attempts_per_challenge: int = 3
    # "not_me" locks the challenge and "too_many_tries" ends it: both are deliberately absent.
    fallback_reasons: frozenset[FailReason] = frozenset(
        {
            FailReason.WRONG_NUMBER,
            FailReason.DELIVERY_FAILED,
            FailReason.TIMEOUT,
        }
    )

    def allows_fallback(self, reason: FailReason | None) -> bool:
        return reason in self.fallback_reasons


def source_of(ip: str) -> str:
    """Return the key limits count by: a whole IPv6 /64 is one source, as one host owns it."""
    try:
        address = ip_address(ip)
    except ValueError:
        return ip
    return str(ip_network((address, 64), strict=False)) if isinstance(address, IPv6Address) else ip


@dataclass(frozen=True, slots=True)
class RateLimits:
    """Throttles on starting attempts and guessing codes, per source IP and per source and student.

    `target_starts` is shared by sources the student never signed in from, so strangers cannot
    flood them, while their usual networks stay usable. Such sources also share one wrong-code
    budget per student.
    """

    ip_starts: int = 30
    ip_window_seconds: int = 600
    user_starts: int = 5
    user_window_seconds: int = 600
    target_starts: int = 10
    known_source_seconds: int = 2_592_000
    not_me_cooldown_seconds: int = 900
    not_me_cooldown_max_seconds: int = 86_400
    otp_failure_budget: int = 10
    otp_failure_window_seconds: int = 3600
