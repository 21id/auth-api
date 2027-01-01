from functools import cached_property, lru_cache
from ipaddress import IPv4Network, IPv6Network, ip_network
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.domain.policy import FlowPolicy, RateLimits
from app.domain.signing import MIN_SECRET_BYTES

_DEV_SECRET = "dev-only-secret-change-me-0123456789abcdef"  # noqa: S105
_DEV_SESSION_SECRET = "dev-only-session-secret-change-me-0123456789ab"  # noqa: S105

_OBJECT_ID_HEX_LEN = 24


def _networks(name: str, value: str) -> tuple[IPv4Network | IPv6Network, ...]:
    networks = tuple(ip_network(item, strict=False) for item in value.replace(",", " ").split())
    if any(network.prefixlen == 0 for network in networks):
        msg = f"{name} must not cover every address"
        raise ValueError(msg)
    return networks


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "21id-auth-api"
    app_version: str = "0.1.0"
    environment: Literal["local", "test", "staging", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    # None = on only in local/test.
    docs_enabled: bool | None = None

    # Bot-owned Mongo: `user` is read-only here; auth-api owns `auth_attempt` and `audit`.
    mongo_uri: str = "mongodb://127.0.0.1:27017"
    mongo_db_name: str = "21id"
    attempt_retention_seconds: int = Field(default=86_400, ge=60)

    redis_url: str = "redis://127.0.0.1:6379/0"
    # Shared with the bot (docs/contracts/bot-auth-channel.md). >= 32 bytes.
    auth_channel_secret: SecretStr = SecretStr(_DEV_SECRET)
    requests_stream: str = "21id:auth:requests"
    results_stream: str = "21id:auth:results"
    results_group: str = "auth-api"
    results_consumer: str = "auth-api-1"

    hydra_admin_url: str = "http://127.0.0.1:4445"
    hydra_public_url: str = "https://auth.21id.uz"
    portal_origin: str = "https://app.21id.uz"
    hydra_timeout_seconds: float = Field(default=5.0, gt=0)

    # Internal bridges. An empty token disables the corresponding endpoint.
    issuance_portal_token: SecretStr = SecretStr("")
    issuance_admin_ids: str = ""
    hardware_portal_token: SecretStr = SecretStr("")
    # Portal and CLI confirmations in Telegram; at least 32 bytes, empty disables.
    confirm_portal_token: SecretStr = SecretStr("")
    # The one secret all terminals shared: the old booking backend only, and only when
    # `terminal_shared_token` is on. Terminals use their own tokens from the portal.
    terminal_api_token: SecretStr = SecretStr("")
    terminal_shared_token: bool = False
    terminal_public_origin: str = "https://auth.21id.uz"
    hardware_reader_token: SecretStr = SecretStr("")
    hardware_vault_url: str = ""
    hardware_vault_token: SecretStr = SecretStr("")
    hardware_vault_mount: str = Field(default="secret", pattern=r"^[a-zA-Z0-9_-]+$")

    # Comma-separated CIDRs of the reverse proxies whose X-Forwarded-For is believed.
    trusted_proxies: str = ""
    # Local MaxMind-format city database; empty or missing shows "location unknown".
    geoip_database_path: str = ""
    face_signin_enabled: bool = False
    # OAuth client of the developer docs, the only one that may ask for apps:manage.
    docs_client_id: str = "21id-docs"
    # Built-in public client of 21ID CLI (device flow); may also ask for apps:manage.
    cli_client_id: str = "21id-cli"
    # The student portal signs in through these pages as this first-party client.
    portal_client_id: str = "21id-portal"
    # Hydra public API as reached from this service. Set it, and route
    # /oauth2/device/auth here, to show on the device page who asked for a code.
    hydra_internal_public_url: str = ""

    # Signs CSRF tokens and OTP hashes. Independent from the channel secret.
    session_secret: SecretStr = SecretStr(_DEV_SESSION_SECRET)
    remember_login: bool = True
    # As long as a portal session lives (web-app `sessions.AGE`); 0 would never end in Hydra.
    remember_login_seconds: int = Field(default=2_592_000, ge=0, le=2_592_000)
    remember_consent_seconds: int = Field(default=2_592_000, ge=0)
    complaint_url: str = ""

    push_ttl_seconds: int = Field(default=120, ge=30)
    otp_ttl_seconds: int = Field(default=300, ge=60)
    otp_max_tries: int = Field(default=5, ge=1)
    max_attempts_per_challenge: int = Field(default=5, ge=1)

    # Throttles (Redis), per source IP and per source+student: one open attempt, N starts per
    # window, cool-down after "not me". Unfamiliar sources also share a budget per student.
    limit_ip_starts: int = Field(default=30, ge=1)
    limit_ip_window_seconds: int = Field(default=600, ge=1)
    # Comma-separated CIDRs of campus networks, where many students share one address.
    campus_networks: str = ""
    campus_ip_multiplier: int = Field(default=10, ge=1, le=100)
    limit_user_starts: int = Field(default=5, ge=1)
    limit_user_window_seconds: int = Field(default=600, ge=1)
    limit_target_starts: int = Field(default=10, ge=1)
    known_source_seconds: int = Field(default=2_592_000, ge=1)
    not_me_cooldown_seconds: int = Field(default=900, ge=1)
    not_me_cooldown_max_seconds: int = Field(default=86_400, ge=1)
    otp_failure_budget: int = Field(default=10, ge=1)
    otp_failure_window_seconds: int = Field(default=3600, ge=1)

    @property
    def docs_visible(self) -> bool:
        if self.docs_enabled is None:
            return self.environment in {"local", "test"}
        return self.docs_enabled

    @property
    def rate_limits(self) -> RateLimits:
        return RateLimits(
            ip_starts=self.limit_ip_starts,
            ip_window_seconds=self.limit_ip_window_seconds,
            user_starts=self.limit_user_starts,
            user_window_seconds=self.limit_user_window_seconds,
            target_starts=self.limit_target_starts,
            known_source_seconds=self.known_source_seconds,
            not_me_cooldown_seconds=self.not_me_cooldown_seconds,
            not_me_cooldown_max_seconds=self.not_me_cooldown_max_seconds,
            otp_failure_budget=self.otp_failure_budget,
            otp_failure_window_seconds=self.otp_failure_window_seconds,
            campus_networks=_networks("campus_networks", self.campus_networks),
            campus_ip_multiplier=self.campus_ip_multiplier,
        )

    @cached_property
    def trusted_proxy_networks(self) -> tuple[IPv4Network | IPv6Network, ...]:
        return _networks("trusted_proxies", self.trusted_proxies)

    @property
    def cookie_secure(self) -> bool:
        return self.environment in {"staging", "production"}

    @property
    def flow_policy(self) -> FlowPolicy:
        return FlowPolicy(
            push_ttl_seconds=self.push_ttl_seconds,
            otp_ttl_seconds=self.otp_ttl_seconds,
            otp_max_tries=self.otp_max_tries,
            max_attempts_per_challenge=self.max_attempts_per_challenge,
        )

    @model_validator(mode="after")
    def _check_secrets(self) -> Self:
        for name in ("auth_channel_secret", "session_secret"):
            value = getattr(self, name).get_secret_value()
            if len(value.encode()) < MIN_SECRET_BYTES:
                msg = f"{name} must be at least {MIN_SECRET_BYTES} bytes"
                raise ValueError(msg)
            if self.environment in {"staging", "production"} and value in {
                _DEV_SECRET,
                _DEV_SESSION_SECRET,
            }:
                msg = f"{name} must be set explicitly in {self.environment}"
                raise ValueError(msg)
        if self.auth_channel_secret.get_secret_value() == self.session_secret.get_secret_value():
            msg = "auth_channel_secret and session_secret must differ"
            raise ValueError(msg)
        if self.remember_login and not self.remember_login_seconds:
            msg = "REMEMBER_LOGIN needs REMEMBER_LOGIN_SECONDS above 0"
            raise ValueError(msg)
        self._check_hardware()
        # Parsing also rejects a bad list at startup.
        _networks("campus_networks", self.campus_networks)
        if not self.trusted_proxy_networks and self.cookie_secure:
            msg = (
                "TRUSTED_PROXIES is required in staging and production: list the CIDRs of your"
                " reverse proxies, or every student shares one address"
            )
            raise ValueError(msg)
        return self

    def _check_hardware(self) -> None:
        portal = self.hardware_portal_token.get_secret_value()
        reader = self.hardware_reader_token.get_secret_value()
        vault = self.hardware_vault_token.get_secret_value()
        issuance = self.issuance_portal_token.get_secret_value()
        terminal = self.terminal_api_token.get_secret_value()
        if len({value for value in (portal, reader, vault, issuance, terminal) if value}) != sum(
            bool(value) for value in (portal, reader, vault, issuance, terminal)
        ):
            msg = "hardware credentials must be independent"
            raise ValueError(msg)
        if any(
            value and len(value.encode()) < MIN_SECRET_BYTES
            for value in (portal, reader, issuance, terminal)
        ):
            msg = "hardware portal and reader tokens must be at least 32 bytes"
            raise ValueError(msg)
        if bool(vault) != bool(self.hardware_vault_url) or (reader and not (portal and vault)):
            msg = "hardware reader requires an enabled portal and Vault"
            raise ValueError(msg)
        if issuance and not vault:
            msg = "issuance requires Vault"
            raise ValueError(msg)
        for actor in self.issuance_admin_ids.replace(",", " ").split():
            if len(actor) != _OBJECT_ID_HEX_LEN or any(
                character not in "0123456789abcdef" for character in actor
            ):
                msg = "issuance admin IDs must be Mongo ObjectId strings"
                raise ValueError(msg)
        if portal:
            self._hardware_origin(self.portal_origin)
        if vault:
            self._hardware_origin(self.hardware_vault_url)

    def _hardware_origin(self, origin: str) -> None:
        parsed = urlsplit(origin)
        loopback = not self.cookie_secure and parsed.hostname in {"127.0.0.1", "::1", "localhost"}
        if (
            not parsed.hostname
            or parsed.username is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
            or (parsed.scheme != "https" and not (loopback and parsed.scheme == "http"))
        ):
            msg = "hardware origin must be HTTPS or an explicit local loopback origin"
            raise ValueError(msg)


@lru_cache
def get_settings() -> Settings:
    return Settings()
