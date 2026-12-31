"""Cross-app actions and app profiles. web-app owns both collections; we only read them."""

import re
from typing import TYPE_CHECKING, Any

from app.application.claims import AppProfile, Provider, ScopeSpec

if TYPE_CHECKING:
    from collections.abc import Collection

    from pymongo.asynchronous.database import AsyncDatabase

_ACTION_ID = re.compile(r"app\.[a-z0-9_-]+\.[a-z0-9_-]+")
# A rejected action is unusable everywhere; drafts and pending ones work in the sandbox only.
_SANDBOX_STATUSES = ["draft", "pending", "approved"]


def _https(value: object) -> str:
    return value if isinstance(value, str) and value.startswith("https://") else ""


class MongoAppActions:
    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._actions = db["app_actions"]
        self._apps = db["web_apps"]

    async def actions(self, ids: Collection[str] | None, *, sandbox: bool) -> list[ScopeSpec]:
        query: dict[str, Any] = {
            "status": {"$in": _SANDBOX_STATUSES} if sandbox else "approved",
        }
        if ids is not None:
            query["_id"] = {"$in": list(ids)}
        rows = [
            row
            async for row in self._actions.find(query).sort("_id", 1)
            if _ACTION_ID.fullmatch(str(row["_id"]))
        ]
        if not rows:
            return []
        apps_query: dict[str, Any] = {"_id": {"$in": list({row["app_id"] for row in rows})}}
        if not sandbox:
            apps_query["status"] = "approved"
        names = {
            app["_id"]: str(app.get("name", ""))
            async for app in self._apps.find(apps_query, {"name": 1})
        }
        return [
            ScopeSpec(
                str(row["_id"]),
                sensitive=bool(row.get("sensitive")),
                titles=row.get("titles") or {"en": str(row.get("name", ""))},
                descriptions=row.get("descriptions") or {},
                provider=Provider(row["app_id"], names[row["app_id"]]),
            )
            for row in rows
            if row.get("app_id") in names
        ]

    async def profile(self, client_id: str) -> AppProfile:
        app = await self._apps.find_one(
            {"$or": [{"_id": client_id}, {"test_client_id": client_id}]},
            {
                "description": 1,
                "privacy_url": 1,
                "tos_url": 1,
                "scope_reasons": 1,
                "icon": 1,
                "mini": 1,
            },
        )
        if not app:
            return AppProfile()
        # A mini-app's permissions come with it unless its manager made them optional.
        mini = app.get("mini") or {}
        return AppProfile(
            required=frozenset(mini.get("scopes") or ()) - set(mini.get("optional_scopes") or ()),
            icon=bool(app.get("icon")),
            description=str(app.get("description") or ""),
            privacy_url=_https(app.get("privacy_url")),
            tos_url=_https(app.get("tos_url")),
            reasons={
                str(scope): str(text) for scope, text in (app.get("scope_reasons") or {}).items()
            },
        )
