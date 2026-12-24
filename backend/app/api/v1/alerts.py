"""预警网关（06 篇第 8 节）：核心只做权限校验与委托，实现体在 dashboard-studio 扩展。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.deps import CurrentUser, require_permission
from app.core.errors import ApiError
from app.core.response import ok
from app.extension.loader import manager

router = APIRouter(prefix="/alerts", tags=["alerts"])

_READ = require_permission("datahub:dashboard:read")
_WRITE = require_permission("datahub:dashboard:write")


class AlertCreateIn(BaseModel):
    key: str
    metric_key: str
    comparator: str
    threshold: float
    dashboard_id: int | None = None
    filters: dict[str, Any] | list[dict[str, Any]] = Field(default_factory=dict)
    window_min: int = 60
    silence_min: int = 30
    channels: list[str] = Field(default_factory=list)
    enabled: bool = True


class AlertUpdateIn(BaseModel):
    metric_key: str | None = None
    comparator: str | None = None
    threshold: float | None = None
    dashboard_id: int | None = None
    filters: dict[str, Any] | list[dict[str, Any]] | None = None
    window_min: int | None = None
    silence_min: int | None = None
    channels: list[str] | None = None
    enabled: bool | None = None


def _alert_service() -> Any:
    rec = manager.records.get("dashboard-studio")
    if rec is None or rec.status != "enabled" or not rec.loaded:
        raise ApiError(
            403,
            "EXTENSION_DISABLED",
            "扩展 dashboard-studio 未启用",
            {"ext_key": "dashboard-studio"},
        )
    router_mod = rec.modules.get("router")
    service = getattr(router_mod, "alert_service", None) if router_mod is not None else None
    if service is None:
        raise ApiError(503, "DEPENDENCY_UNAVAILABLE", "dashboard-studio 未提供预警服务实现")
    return service


def execute_alert_eval() -> dict[str, Any]:
    """供 Dagster alert_eval asset 调用：不经过 HTTP。"""
    return _alert_service().evaluate_alerts(None)


@router.get("")
def list_alerts(
    metric_key: str | None = None,
    enabled: bool | None = None,
    page: int = 1,
    page_size: int = 20,
    user: CurrentUser = Depends(_READ),
) -> dict:
    return ok(
        _alert_service().list_alerts(
            user, metric_key=metric_key, enabled=enabled, page=page, page_size=page_size
        )
    )


@router.post("")
def create_alert(payload: AlertCreateIn, user: CurrentUser = Depends(_WRITE)) -> dict:
    return ok(_alert_service().create_alert(user, payload.model_dump()))


@router.post("/evaluate")
def evaluate_alerts(user: CurrentUser = Depends(_WRITE)) -> dict:
    return ok(_alert_service().evaluate_alerts(user))


@router.put("/{key}")
def update_alert(key: str, payload: AlertUpdateIn, user: CurrentUser = Depends(_WRITE)) -> dict:
    return ok(_alert_service().update_alert(user, key, payload.model_dump(exclude_unset=True)))
