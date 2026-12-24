"""行级范围与列级脱敏配置网关（权限 datahub:admin；实现体在 governance 扩展）。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.deps import CurrentUser, require_permission
from app.core.errors import ApiError
from app.core.response import ok
from app.extension.loader import manager

router = APIRouter(prefix="/permissions", tags=["permissions"])

_ADMIN = require_permission("datahub:admin")


class ScopeItemIn(BaseModel):
    dimension_key: str
    allowed_values: list[str] = Field(default_factory=list)


class ScopeSetIn(BaseModel):
    scopes: list[ScopeItemIn] = Field(default_factory=list)


class MaskUpsertIn(BaseModel):
    target_scope: str = "table"
    target_key: str
    target_table: str | None = None
    column_name: str
    mask_type: str
    mask_expr: str = ""
    role_scope: list[str] = Field(default_factory=list)


def _authz_service() -> Any:
    rec = manager.records.get("governance")
    if rec is None or rec.status != "enabled" or not rec.loaded:
        raise ApiError(403, "EXTENSION_DISABLED", "扩展 governance 未启用", {"ext_key": "governance"})
    router_mod = rec.modules.get("router")
    service = getattr(router_mod, "authz_service", None) if router_mod is not None else None
    if service is None:
        raise ApiError(503, "DEPENDENCY_UNAVAILABLE", "governance 未提供权限配置实现")
    return service


@router.get("/scopes")
def list_scopes(user_id: int | None = None, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_authz_service().list_scopes(user, user_id=user_id))


@router.put("/scopes/{user_id}")
def set_scopes(user_id: int, payload: ScopeSetIn, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_authz_service().set_user_scopes(user, user_id, payload.model_dump()))


@router.get("/masks")
def list_masks(
    target_scope: str | None = None,
    target_key: str | None = None,
    user: CurrentUser = Depends(_ADMIN),
) -> dict:
    return ok(_authz_service().list_masks(user, target_scope=target_scope, target_key=target_key))


@router.post("/masks")
def upsert_mask(payload: MaskUpsertIn, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_authz_service().upsert_mask(user, payload.model_dump()))


@router.delete("/masks/{rule_id}")
def delete_mask(rule_id: int, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_authz_service().delete_mask(user, rule_id))
