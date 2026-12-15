"""Read-only scope catalog and the scope -> claims mapping."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from app.domain.user import UserView


@dataclass(frozen=True, slots=True)
class ScopeSpec:
    name: str
    claims: tuple[str, ...]
    locked: bool = False


# claim name -> UserView attribute
_CLAIM_SOURCE: dict[str, str] = {
    "login": "login",
    "name": "name",
    "surname": "surname",
    "campus": "campus",
    "wave": "wave",
    "parallel": "parallel",
    "personal_email": "personal_email",
    "phone": "phone",
    "telegram_id": "telegram_id",
}

DEFAULT_CATALOG: dict[str, ScopeSpec] = {
    spec.name: spec
    for spec in (
        ScopeSpec("openid", (), locked=True),
        ScopeSpec("profile", ("login", "name", "surname"), locked=True),
        ScopeSpec("s21:campus", ("campus", "wave", "parallel")),
        ScopeSpec("email", ("personal_email",)),
        ScopeSpec("phone", ("phone",)),
        ScopeSpec("telegram", ("telegram_id",)),
        ScopeSpec("offline_access", ()),
    )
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
                value = _SANDBOX_VALUES[claim] if sandbox else getattr(user, _CLAIM_SOURCE[claim])
                if value is not None and value != "":
                    claims[claim] = value
        return claims

    def grantable(self, requested: Iterable[str], selected: Iterable[str]) -> list[str]:
        """Locked scopes are always granted; optional ones only if selected. Unknown are dropped."""
        chosen = set(selected)
        return [
            scope
            for scope in requested
            if (spec := self.catalog.get(scope)) is not None and (spec.locked or scope in chosen)
        ]
