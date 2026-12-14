import logging

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from app.api.problems import problem_response
from app.api.schemas import HealthStatus, ProblemDetail

router = APIRouter(tags=["health"])
logger = logging.getLogger(__name__)


@router.get("/health", operation_id="liveness")
async def health() -> HealthStatus:
    """Liveness: the process is up."""
    return HealthStatus(status="ok")


@router.get(
    "/health/ready",
    operation_id="readiness",
    response_model=HealthStatus,
    responses={503: {"model": ProblemDetail, "description": "A dependency is unavailable"}},
)
async def ready(request: Request) -> HealthStatus | JSONResponse:
    """Readiness: Mongo and Redis answer."""
    try:
        await request.app.state.mongo.admin.command("ping")
        await request.app.state.redis.ping()
    except Exception:
        logger.exception("readiness check failed")
        return problem_response(
            request,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            title="Service Unavailable",
            type_="urn:problem:not-ready",
            detail="Mongo or Redis is unavailable.",
        )
    return HealthStatus(status="ok")
