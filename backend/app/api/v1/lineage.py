"""血缘网关（06 篇第 7 节）：核心只做权限校验与委托，实现体在 governance 扩展。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.core.deps import CurrentUser, require_permission
from app.core.errors import ApiError
from app.core.response import ok
from app.extension.loader import manager

router = APIRouter(prefix="/lineage", tags=["lineage"])

_READ = require_permission("datahub:catalog:read")
_ADMIN = require_permission("datahub:catalog:admin")


def _governance_service() -> Any:
    rec = manager.records.get("governance")
    if rec is None or rec.status != "enabled" or not rec.loaded:
        raise ApiError(
            403,
            "EXTENSION_DISABLED",
            "扩展 governance 未启用",
            {"ext_key": "governance"},
        )
    router_mod = rec.modules.get("router")
    service = getattr(router_mod, "service", None) if router_mod is not None else None
    if service is None:
        raise ApiError(503, "DEPENDENCY_UNAVAILABLE", "governance 未提供血缘服务实现")
    return service


@router.post("/rebuild")
def rebuild_lineage(user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_governance_service().rebuild(user))


@router.get("/{asset_type}/{asset_key}")
def get_lineage(
    asset_type: str,
    asset_key: str,
    direction: str = "up",
    depth: int = 3,
    column: bool = False,
    user: CurrentUser = Depends(_READ),
) -> dict:
    return ok(
        _governance_service().trace(
            user,
            asset_type,
            asset_key,
            direction=direction,
            depth=depth,
            include_column=column,
        )
    )
