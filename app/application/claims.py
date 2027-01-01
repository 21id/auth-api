"""The scope registry and the scope -> claims mapping."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from app.application.scope_texts import TEXTS

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping

    from app.domain.user import UserView

DEFAULT_LANGUAGE = "en"
# Only the first-party documentation and CLI clients may hold these scopes.
FIRST_PARTY_SCOPES = frozenset({"apps:manage"})
# Everything 21ID CLI may ever be granted, whatever it is registered for.
CLI_SCOPES = frozenset({"openid", "profile", "offline_access", "apps:manage"})


@dataclass(frozen=True, slots=True)
class Provider:
    """The app whose API a cross-app `app.<slug>.<action>` scope opens."""

    app_id: str
    name: str


@dataclass(frozen=True, slots=True)
class ScopeSpec:
    name: str
    claims: tuple[str, ...] = ()
    locked: bool = False
    sensitive: bool = False
    titles: Mapping[str, str] = field(default_factory=dict)
    descriptions: Mapping[str, str] = field(default_factory=dict)
    provider: Provider | None = None
    # A 21ID administrator grants it to a named app; the app cannot ask for it itself.
    admin_granted: bool = False

    def title(self, lang: str) -> str:
        return self.titles.get(lang) or self.titles.get(DEFAULT_LANGUAGE) or self.name

    def description(self, lang: str) -> str:
        return self.descriptions.get(lang) or self.descriptions.get(DEFAULT_LANGUAGE) or ""


class AppActions(Protocol):
    async def actions(self, ids: Collection[str] | None, *, sandbox: bool) -> list[ScopeSpec]:
        """Cross-app scopes by id (all when None); unapproved ones only for sandbox clients."""
        ...

    async def profile(self, client_id: str) -> AppProfile:
        """Return what the developer registered to be shown on the consent screen."""
        ...


@dataclass(frozen=True, slots=True)
class AppProfile:
    description: str = ""
    privacy_url: str = ""
    tos_url: str = ""
    # The developer's own words on why each scope is needed.
    reasons: Mapping[str, str] = field(default_factory=dict)
    icon: bool = False
    # Permissions the app cannot work without: agreed to together, never one by one.
    required: frozenset[str] = frozenset()


def _builtin(
    name: str,
    *claims: str,
    locked: bool = False,
    sensitive: bool = False,
    admin_granted: bool = False,
) -> ScopeSpec:
    titles, descriptions = TEXTS[name]
    return ScopeSpec(
        name, claims, locked, sensitive, titles, descriptions, admin_granted=admin_granted
    )


DEFAULT_CATALOG: dict[str, ScopeSpec] = {
    spec.name: spec
    for spec in (
        _builtin("openid", locked=True),
        _builtin(
            "profile",
            "login",
            "name",
            "surname",
            "preferred_username",
            "given_name",
            "family_name",
            "account_type",
            locked=True,
        ),
        _builtin("s21:campus", "campus", "wave", "parallel"),
        _builtin("email", "personal_email", "email"),
        _builtin("phone", "phone", "phone_number"),
        _builtin("telegram", "telegram_id"),
        _builtin("offline_access"),
        _builtin("directory:read"),
        _builtin("contacts:read"),
        _builtin("communities:read"),
        _builtin("card:read"),
        _builtin("school:read"),
        _builtin("school:logtime:read", sensitive=True),
        _builtin("school:feedback:read", sensitive=True),
        _builtin("school:students:read", sensitive=True, admin_granted=True),
        _builtin("ai:use", sensitive=True),
        _builtin("messages:send", sensitive=True),
        _builtin("messages:moderated", sensitive=True, admin_granted=True),
        _builtin("messages:images", sensitive=True, admin_granted=True),
        _builtin("apps:manage", sensitive=True),
    )
}

# claim name -> UserView attribute. Older names stay for existing clients next to the
# standard OIDC ones. No `*_verified` claim: nothing proves the personal e-mail or phone.
_CLAIM_SOURCE: dict[str, str] = {
    "login": "login",
    "preferred_username": "login",
    "name": "name",
    "given_name": "name",
    "surname": "surname",
    "family_name": "surname",
    "campus": "campus",
    "wave": "wave",
    "parallel": "parallel",
    "personal_email": "personal_email",
    "email": "personal_email",
    "phone": "phone",
    "phone_number": "phone",
    "telegram_id": "telegram_id",
    "account_type": "account_type",
}

_SANDBOX_VALUES: dict[str, object] = {
    "login": "teststudent",
    "name": "Test",
    "surname": "Student",
    "campus": "Sandbox Campus",
    "wave": "SANDBOX",
    "parallel": "Sandbox",
    "personal_email": "student@example.invalid",
    "phone": "+12025550100",
    "telegram_id": 0,
    # The made-up user is a student.
    "account_type": None,
}


class ClaimsService:
    def __init__(self, catalog: Mapping[str, ScopeSpec] = DEFAULT_CATALOG) -> None:
        self.catalog = dict(catalog)

    def claims_for(
        self, user: UserView, scopes: Iterable[str], *, sandbox: bool = False
    ) -> dict[str, Any]:
        """Claims for granted scopes; unknown scopes yield nothing, missing values are omitted."""
        claims: dict[str, Any] = {}
        for scope in scopes:
            spec = self.catalog.get(scope)
            if spec is None:
                continue
            for claim in spec.claims:
                source = _CLAIM_SOURCE[claim]
                value = _SANDBOX_VALUES[source] if sandbox else getattr(user, source)
                if value is not None and value != "":
                    claims[claim] = value
        return claims
