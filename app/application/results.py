"""Handling of signed bot -> auth-api result messages."""

import json
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from app.application.login import BotResult, LoginService
from app.domain import signing
from app.domain.errors import InvalidSignatureError
from app.domain.methods import CONSENT_ANSWERS, OUTCOMES, RESULT_VERSIONS, Outcome

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

MAX_AGE_SECONDS = 600
MAX_SCOPES = 64


def parse_result(
    secret: bytes, raw: str | bytes, now: Callable[[], datetime] = lambda: datetime.now(UTC)
) -> BotResult:
    """Verify and decode one message; raise InvalidSignatureError for anything untrusted."""
    try:
        payload = json.loads(raw)
    except ValueError:
        msg = "malformed json"
        raise InvalidSignatureError(msg) from None
    if not isinstance(payload, dict):
        msg = "not an object"
        raise InvalidSignatureError(msg)
    signing.verify(secret, payload)
    attempt_id, outcome, chosen, at = (
        payload.get("attempt_id"),
        payload.get("outcome"),
        payload.get("chosen"),
        payload.get("at"),
    )
    if (
        payload.get("v") not in RESULT_VERSIONS
        or not isinstance(attempt_id, str)
        or outcome not in OUTCOMES
        or not isinstance(at, int)
        or isinstance(at, bool)
        or not (chosen is None or (isinstance(chosen, int) and not isinstance(chosen, bool)))
    ):
        msg = "invalid fields"
        raise InvalidSignatureError(msg)
    if abs(now().timestamp() - at) > MAX_AGE_SECONDS:
        msg = "expired message"
        raise InvalidSignatureError(msg)
    consent, granted = None, []
    if payload["v"] > 1:
        consent, granted = payload.get("consent"), payload.get("granted_scopes") or []
        if (
            consent not in (None, *CONSENT_ANSWERS)
            or not isinstance(granted, list)
            or len(granted) > MAX_SCOPES
            or not all(isinstance(scope, str) for scope in granted)
        ):
            msg = "invalid consent"
            raise InvalidSignatureError(msg)
    checked: Outcome = outcome
    return BotResult(
        attempt_id=attempt_id,
        outcome=checked,
        chosen=chosen,
        consent=consent,
        granted_scopes=tuple(granted),
    )


async def handle_result(service: LoginService, secret: bytes, raw: str | bytes) -> bool:
    """Process one message. Returns False (and logs without PII) if it was dropped."""
    try:
        result = parse_result(secret, raw)
    except InvalidSignatureError as exc:
        logger.warning("dropped auth result", extra={"reason": str(exc)})
        return False
    await service.apply_bot_result(result)
    return True
