"""资产目录网关（06 篇第 7 节）：核心只做权限校验与委托，实现体在 governance 扩展。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.core.deps import CurrentUser, require_permission
from app.core.errors import ApiError
from app.core.response import ok
from app.extension.loader import manager

router = APIRouter(prefix="/catalog", tags=["catalog"])

_READ = require_permission("datahub:catalog:read")
_WRITE = require_permission("datahub:catalog:write")


class CatalogUpdateIn(BaseModel):
    business_desc: str | None = None
    domain: str | None = None
    tags: list[str] | None = None


def _catalog_service() -> Any:
    rec = manager.records.get("governance")
    if rec is None or rec.status != "enabled" or not rec.loaded:
        raise ApiError(403, "EXTENSION_DISABLED", "扩展 governance 未启用", {"ext_key": "governance"})
    router_mod = rec.modules.get("router")
    service = getattr(router_mod, "catalog_service", None) if router_mod is not None else None
    if service is None:
        raise ApiError(503, "DEPENDENCY_UNAVAILABLE", "governance 未提供资产目录实现")
    return service


@router.get("/search")
def search_catalog(
    q: str | None = None,
    asset_type: str | None = Query(None, alias="type"),
    domain: str | None = None,
    owner: str | None = None,
    tag: str | None = None,
    page: int = 1,
    page_size: int = 20,
    user: CurrentUser = Depends(_READ),
) -> dict:
    return ok(
        _catalog_service().search_assets(
            user,
            q=q,
            asset_type=asset_type,
            domain=domain,
            owner=owner,
            tag=tag,
            page=page,
            page_size=page_size,
        )
    )


@router.get("/{asset_type}/{asset_key}")
def get_catalog_asset(
    asset_type: str, asset_key: str, user: CurrentUser = Depends(_READ)
) -> dict:
    return ok(_catalog_service().get_asset(user, asset_type, asset_key))


@router.put("/{asset_type}/{asset_key}")
def update_catalog_asset(
    asset_type: str,
    asset_key: str,
    payload: CatalogUpdateIn,
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    return ok(
        _catalog_service().update_asset(
            user, asset_type, asset_key, payload.model_dump(exclude_unset=True)
        )
    )
