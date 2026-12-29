from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ProblemDetail(BaseModel):
    """RFC 9457 problem details."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None
    request_id: str | None = None
    errors: list[dict[str, object]] | None = None


class HealthStatus(BaseModel):
    status: Literal["ok"]


class AttemptState(BaseModel):
    """Polling view of an authentication attempt. Never contains the number or any code."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": "0f3c1a9e5b7d4c2a8e6f1b3d5a7c9e2f",
                    "status": "pending",
                    "method": "tg_push",
                    "fail_reason": None,
                    "expires_at": "2026-01-01T12:02:00Z",
                    "tries_left": 0,
                    "fallbacks": [],
                }
            ]
        }
    )

    id: str
    status: Literal["pending", "approved", "failed", "locked", "expired"]
    method: str
    fail_reason: Literal["wrong_number", "not_me", "timeout", "too_many_tries", "denied"] | None = (
        None
    )
    expires_at: datetime
    tries_left: int = Field(ge=0)
    fallbacks: list[str] = Field(description="Method ids the student may switch to now.")


class ScopeProvider(BaseModel):
    app_id: str
    name: str


class ScopeInfo(BaseModel):
    id: str
    titles: dict[str, str] = Field(description="Keyed by en, ru, uz, uz_new, tg.")
    descriptions: dict[str, str]
    sensitive: bool
    locked: bool = Field(description="Always granted; the student cannot switch it off.")
    admin_granted: bool = Field(
        description="Given to a named app by an administrator; an app cannot request it."
    )
    provider: ScopeProvider | None = Field(description="Set for cross-app actions.")
