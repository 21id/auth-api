"""Relay of Hydra's RFC 8628 device authorization endpoint.

Hydra does not tell the verification page who asked for a code. The reverse proxy sends
`/oauth2/device/auth` here, so the page can show the address and place of that device.
"""

import base64
import binascii
from urllib.parse import parse_qs, unquote_plus

import httpx
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse

from app.api.context import client_ip, request_context
from app.api.deps import ServicesDep

router = APIRouter(include_in_schema=False)

MAX_BODY = 8192


async def _read_body(request: Request) -> bytes:
    """Stop reading as soon as the body is too large: the caller is anonymous."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE)
    return bytes(body)


def _client_ids(body: bytes, authorization: str) -> set[str]:
    """Every client the request names, in the form body and in HTTP Basic."""
    ids = set(parse_qs(body.decode(errors="replace")).get("client_id", []))
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() == "basic":
        try:
            user = base64.b64decode(value, validate=True).decode().partition(":")[0]
        except binascii.Error, UnicodeDecodeError:
            user = ""
        ids.add(unquote_plus(user))
    return ids


@router.post("/oauth2/device/auth")
async def device_authorization(request: Request, services: ServicesDep) -> Response:
    hydra: httpx.AsyncClient | None = getattr(request.app.state, "hydra_public", None)
    if hydra is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    await services.device.admit(client_ip(request))
    body = await _read_body(request)
    # The page must name the client Hydra issues the code to, so there may be only one.
    ids = _client_ids(body, request.headers.get("authorization", ""))
    if len(ids) > 1:
        return JSONResponse({"error": "invalid_request"}, status.HTTP_400_BAD_REQUEST)
    headers = {
        name: value
        for name in ("authorization", "content-type", "accept")
        if (value := request.headers.get(name))
    }
    # Hydra sits behind TLS termination and checks the original scheme.
    headers["x-forwarded-proto"] = "https"
    try:
        upstream = await hydra.post("/oauth2/device/auth", content=body, headers=headers)
    except httpx.HTTPError:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY) from None
    if upstream.status_code == status.HTTP_200_OK:
        data = upstream.json()
        await services.device.remember(
            data["user_code"],
            next(iter(ids), ""),
            request_context(request),
            int(data["expires_in"]),
        )
    return Response(
        upstream.content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type"),
    )
