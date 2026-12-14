from dataclasses import dataclass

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


@dataclass(frozen=True, slots=True)
class RateLimits:
    """Per-user and per-IP throttles on starting attempts and guessing codes."""

    ip_starts: int = 30
    ip_window_seconds: int = 600
    user_starts: int = 5
    user_window_seconds: int = 600
    not_me_cooldown_seconds: int = 900
    not_me_cooldown_max_seconds: int = 86_400
    otp_failure_budget: int = 10
    otp_failure_window_seconds: int = 3600
