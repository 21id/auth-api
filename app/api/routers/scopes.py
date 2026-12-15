"""Catalog of application permissions accepted by consent."""

from fastapi import APIRouter, Request

from app.api.deps import ServicesDep
from app.api.i18n import translate
from app.api.schemas import ScopeInfo
from app.api.web import language

router = APIRouter(tags=["scopes"])


@router.get("/scopes")
async def scope_catalog(request: Request, services: ServicesDep) -> list[ScopeInfo]:
    lang = language(request)
    return [
        ScopeInfo(id=spec.name, label=translate(lang, f"scope_{spec.name}"), required=spec.locked)
        for spec in services.consent.scope_catalog()
    ]
