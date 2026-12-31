"""RFC 9457 `application/problem+json` error responses."""

import logging
from collections.abc import Mapping
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.schemas import ProblemDetail
from app.api.web import render
from app.domain.errors import (
    AttemptLockedError,
    AttemptStateError,
    BindingError,
    DeviceRestartRequiredError,
    DomainError,
    FallbackNotAllowedError,
    InvalidSignatureError,
    LoginRestartRequiredError,
    MethodUnavailableError,
    NotFoundError,
    RateLimitedError,
    SandboxDeniedError,
    UpstreamError,
    UserNotVerifiedError,
)
from app.logging import request_id_var

PROBLEM_MEDIA_TYPE = "application/problem+json"
logger = logging.getLogger(__name__)

PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: {
        "model": ProblemDetail,
        "content": {PROBLEM_MEDIA_TYPE: {}},
        "description": "Attempt belongs to another browser",
    },
    404: {"model": ProblemDetail, "content": {PROBLEM_MEDIA_TYPE: {}}, "description": "Not found"},
    422: {
        "model": ProblemDetail,
        "content": {PROBLEM_MEDIA_TYPE: {}},
        "description": "Validation error",
    },
}


def problem_response(
    request: Request,
    *,
    status_code: int,
    title: str,
    type_: str = "about:blank",
    detail: str | None = None,
    errors: list[dict[str, object]] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    body = ProblemDetail(
        type=type_,
        title=title,
        status=status_code,
        detail=detail,
        instance=request.url.path,
        request_id=request_id_var.get(),
        errors=errors,
    )
    return JSONResponse(
        body.model_dump(mode="json", exclude_none=True),
        status_code=status_code,
        media_type=PROBLEM_MEDIA_TYPE,
        headers=dict(headers) if headers else None,
    )


# domain error -> (status, problem type slug, message key for the HTML pages)
_DOMAIN_MAP: dict[type[DomainError], tuple[int, str, str]] = {
    NotFoundError: (status.HTTP_404_NOT_FOUND, "not-found", "error_link"),
    UserNotVerifiedError: (status.HTTP_403_FORBIDDEN, "user-not-verified", "unverified_text"),
    SandboxDeniedError: (status.HTTP_403_FORBIDDEN, "sandbox-denied", "sandbox_denied"),
    BindingError: (status.HTTP_403_FORBIDDEN, "wrong-browser", "error_browser"),
    MethodUnavailableError: (status.HTTP_409_CONFLICT, "method-unavailable", "error_generic"),
    FallbackNotAllowedError: (status.HTTP_409_CONFLICT, "fallback-not-allowed", "error_generic"),
    AttemptStateError: (status.HTTP_409_CONFLICT, "attempt-state", "error_generic"),
    LoginRestartRequiredError: (
        status.HTTP_409_CONFLICT,
        "login-restart-required",
        "error_generic",
    ),
    DeviceRestartRequiredError: (
        status.HTTP_409_CONFLICT,
        "device-restart-required",
        "error_device_restart",
    ),
    RateLimitedError: (status.HTTP_429_TOO_MANY_REQUESTS, "rate-limited", "error_rate"),
    AttemptLockedError: (status.HTTP_423_LOCKED, "attempt-locked", "failed_locked"),
    InvalidSignatureError: (status.HTTP_400_BAD_REQUEST, "invalid-message", "error_generic"),
    UpstreamError: (status.HTTP_502_BAD_GATEWAY, "upstream", "error_generic"),
}


def _wants_json(request: Request) -> bool:
    return request.url.path.startswith(("/auth/v1/", "/auth/hardware/", "/health"))


def _respond(
    request: Request,
    *,
    status_code: int,
    title: str,
    message_key: str,
    type_: str = "about:blank",
    detail: str | None = None,
    errors: list[dict[str, object]] | None = None,
    headers: Mapping[str, str] | None = None,
) -> Response:
    if _wants_json(request):
        return problem_response(
            request,
            status_code=status_code,
            title=title,
            type_=type_,
            detail=detail,
            errors=errors,
            headers=headers,
        )
    return render(request, "error.html", status_code=status_code, message_key=message_key)


async def _domain(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, DomainError)  # noqa: S101
    status_code, slug, message_key = _DOMAIN_MAP.get(
        type(exc), (status.HTTP_400_BAD_REQUEST, "domain-error", "error_generic")
    )
    return _respond(
        request,
        status_code=status_code,
        title=HTTPStatus(status_code).phrase,
        type_=f"urn:problem:{slug}",
        detail=str(exc) or None,
        message_key=message_key,
    )


async def _validation(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, RequestValidationError)  # noqa: S101
    errors = [
        {"loc": list(err["loc"]), "msg": err["msg"], "type": err["type"]}
        for err in jsonable_encoder(exc.errors(), exclude={"input", "ctx", "url"})
    ]
    return _respond(
        request,
        message_key="error_generic",
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        title="Validation Error",
        type_="urn:problem:validation-error",
        detail="Request validation failed.",
        errors=errors,
    )


async def _http(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, StarletteHTTPException)  # noqa: S101
    try:
        title = HTTPStatus(exc.status_code).phrase
    except ValueError:
        title = "Error"
    not_found = exc.status_code == status.HTTP_404_NOT_FOUND
    return _respond(
        request,
        message_key="error_link" if not_found else "error_generic",
        status_code=exc.status_code,
        title=title,
        detail=exc.detail if isinstance(exc.detail, str) and exc.detail != title else None,
        headers=exc.headers,
    )


async def _unhandled(request: Request, exc: Exception) -> Response:
    logger.error("unhandled exception", exc_info=exc)
    return _respond(
        request,
        message_key="error_generic",
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        title="Internal Server Error",
    )


def register_problem_handlers(app: FastAPI) -> None:
    app.add_exception_handler(DomainError, _domain)
    app.add_exception_handler(RequestValidationError, _validation)
    app.add_exception_handler(StarletteHTTPException, _http)
    app.add_exception_handler(Exception, _unhandled)
