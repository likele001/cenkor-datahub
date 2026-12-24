"""质量规则网关（06 篇第 7 节）：核心只做权限校验与委托，实现体在 governance 扩展。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.core.deps import CurrentUser, require_permission
from app.core.errors import ApiError
from app.core.response import ok
from app.extension.loader import manager

router = APIRouter(prefix="/quality", tags=["quality"])

_READ = require_permission("datahub:quality:read")
_WRITE = require_permission("datahub:quality:write")


class QualityRuleCreateIn(BaseModel):
    key: str
    name: str | None = None
    target_table: str
    target_column: str | None = ""
    rule_type: str
    expression: str | None = ""
    severity: str = "warn"
    schedule_cron: str | None = "30 3 * * *"
    enabled: bool = True


class QualityRuleUpdateIn(BaseModel):
    name: str | None = None
    target_table: str | None = None
    target_column: str | None = None
    rule_type: str | None = None
    expression: str | None = None
    severity: str | None = None
    schedule_cron: str | None = None
    enabled: bool | None = None


def _quality_service() -> Any:
    rec = manager.records.get("governance")
    if rec is None or rec.status != "enabled" or not rec.loaded:
        raise ApiError(
            403,
            "EXTENSION_DISABLED",
            "扩展 governance 未启用",
            {"ext_key": "governance"},
        )
    router_mod = rec.modules.get("router")
    service = getattr(router_mod, "quality_service", None) if router_mod is not None else None
    if service is None:
        raise ApiError(503, "DEPENDENCY_UNAVAILABLE", "governance 未提供质量规则实现")
    return service


def execute_quality_run_all() -> dict[str, Any]:
    """供 Dagster quality_check asset 调用：不经过 HTTP。"""
    return _quality_service().run_all_rules(None)


@router.get("/rules")
def list_rules(
    rule_type: str | None = None,
    enabled: bool | None = None,
    user: CurrentUser = Depends(_READ),
) -> dict:
    return ok(_quality_service().list_rules(user, rule_type=rule_type, enabled=enabled))


@router.post("/rules")
def create_rule(payload: QualityRuleCreateIn, user: CurrentUser = Depends(_WRITE)) -> dict:
    return ok(_quality_service().create_rule(user, payload.model_dump()))


@router.put("/rules/{key}")
def update_rule(
    key: str, payload: QualityRuleUpdateIn, user: CurrentUser = Depends(_WRITE)
) -> dict:
    return ok(_quality_service().update_rule(user, key, payload.model_dump(exclude_unset=True)))


@router.post("/rules/{key}/run")
def run_rule(key: str, user: CurrentUser = Depends(_WRITE)) -> dict:
    return ok(_quality_service().run_rule(user, key))


@router.get("/runs")
def list_runs(
    rule: str | None = None,
    status: str | None = None,
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    page: int = 1,
    page_size: int = 20,
    user: CurrentUser = Depends(_READ),
) -> dict:
    return ok(
        _quality_service().list_runs(
            user,
            rule=rule,
            status=status,
            from_=from_,
            to=to,
            page=page,
            page_size=page_size,
        )
    )
