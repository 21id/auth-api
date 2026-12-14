from typing import Annotated

from fastapi import APIRouter, Cookie

from app.api.deps import ServicesDep
from app.api.problems import PROBLEM_RESPONSES
from app.api.schemas import AttemptState
from app.api.web import BINDING_COOKIE

router = APIRouter(prefix="/v1/attempts", tags=["attempts"])


@router.get(
    "/{attempt_id}",
    operation_id="get_attempt",
    responses={k: v for k, v in PROBLEM_RESPONSES.items() if k in {403, 404}},
)
async def get_attempt(
    attempt_id: str,
    services: ServicesDep,
    binding: Annotated[str | None, Cookie(alias=BINDING_COOKIE)] = None,
) -> AttemptState:
    """Poll an attempt. Only the browser that started it (binding cookie) may read it."""
    view = await services.login.status(attempt_id, binding)
    attempt = view.attempt
    return AttemptState.model_validate(
        {
            "id": attempt.id,
            "status": attempt.status.value,
            "method": attempt.method,
            "fail_reason": attempt.fail_reason.value if attempt.fail_reason else None,
            "expires_at": attempt.expires_at,
            "tries_left": attempt.tries_left,
            "fallbacks": list(view.fallbacks),
        }
    )
