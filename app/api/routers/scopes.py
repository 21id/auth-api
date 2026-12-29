"""Catalog of application permissions: the only list other services should use."""

from fastapi import APIRouter, Response

from app.api.deps import ServicesDep
from app.api.schemas import ScopeInfo, ScopeProvider

router = APIRouter(tags=["scopes"])


@router.get("/scopes")
async def scope_catalog(response: Response, services: ServicesDep) -> list[ScopeInfo]:
    # Public data without credentials; the developer docs site reads it from another origin.
    response.headers["Access-Control-Allow-Origin"] = "*"
    return [
        ScopeInfo(
            id=spec.name,
            titles=dict(spec.titles),
            descriptions=dict(spec.descriptions),
            sensitive=spec.sensitive,
            locked=spec.locked,
            admin_granted=spec.admin_granted,
            provider=ScopeProvider(app_id=spec.provider.app_id, name=spec.provider.name)
            if spec.provider
            else None,
        )
        for spec in await services.consent.scope_catalog()
    ]
