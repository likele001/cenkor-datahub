"""数据集与口径钉版网关（06 篇第 6 节）：核心只做权限校验与委托，实现体在 metric-engine 扩展。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.v1.metrics import _extension_service
from app.core import enterprise as enterprise_hooks
from app.core.deps import CurrentUser, require_permission
from app.core.response import ok

router = APIRouter(prefix="/datasets", tags=["datasets"])

_READ = require_permission("datahub:dataset:read")
_WRITE = require_permission("datahub:dataset:write")


class DatasetCreateIn(BaseModel):
    key: str
    name: str | None = None
    metric_keys: list[str] = Field(default_factory=list)
    dimension_keys: list[str] = Field(default_factory=list)
    refresh_mode: str = "inline"
    ads_table: str | None = None
    refresh_cron: str | None = None


class DatasetPinsIn(BaseModel):
    pins: list[dict[str, Any]] = Field(default_factory=list)


class DatasetQueryIn(BaseModel):
    metrics: list[str] | None = None
    dimensions: list[str] = Field(default_factory=list)
    filters: list[dict[str, Any]] = Field(default_factory=list)
    time_range: dict[str, str] | None = None
    granularity: str | None = None
    order_by: list[dict[str, Any]] = Field(default_factory=list)
    limit: int = Field(default=500, ge=1, le=100000)
    include_meta: bool = True


class DatasetRefreshIn(BaseModel):
    time_range: dict[str, str] | None = None


def execute_ads_refresh_all() -> dict[str, Any]:
    """供 Dagster ADS 刷新 asset 调用：不经过 HTTP。"""
    return _extension_service().refresh_all_materialized_datasets()


@router.get("")
def list_datasets(
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
    user: CurrentUser = Depends(_READ),
) -> dict:
    data = _extension_service().list_datasets(user, q=q, page=page, page_size=page_size)
    return ok(enterprise_hooks.filter_list(user, "dataset", data))


@router.post("")
def create_dataset(payload: DatasetCreateIn, user: CurrentUser = Depends(_WRITE)) -> dict:
    data = _extension_service().create_dataset(user, payload.model_dump())
    key = data.get("key") if isinstance(data, dict) else None
    if key:
        enterprise_hooks.assign_resource(user, "dataset", str(key))
    return ok(data)


@router.get("/{key}")
def get_dataset(key: str, user: CurrentUser = Depends(_READ)) -> dict:
    enterprise_hooks.check_resource(user, "dataset", key)
    return ok(_extension_service().get_dataset(user, key))


@router.put("/{key}/pins")
def update_dataset_pins(
    key: str, payload: DatasetPinsIn, user: CurrentUser = Depends(_WRITE)
) -> dict:
    enterprise_hooks.check_resource(user, "dataset", key)
    data = _extension_service().update_dataset_pins(user, key, payload.model_dump())
    from app.services.event_bus import emit_event_safe

    emit_event_safe(
        "dataset.pinned",
        {"key": key, "dataset_key": key, "pins": payload.pins, "pins_count": len(payload.pins or []), "updated_by": getattr(user, "username", "")},
        source="core.datasets",
    )
    return ok(data)


@router.post("/{key}/query")
def query_dataset(
    key: str, payload: DatasetQueryIn, user: CurrentUser = Depends(_READ)
) -> dict:
    enterprise_hooks.check_resource(user, "dataset", key)
    return ok(_extension_service().query_dataset(user, key, payload.model_dump()))


@router.post("/refresh-all")
def refresh_all_datasets(user: CurrentUser = Depends(_WRITE)) -> dict:
    return ok(_extension_service().refresh_all_materialized_datasets())


@router.post("/{key}/refresh")
def refresh_dataset(
    key: str,
    payload: DatasetRefreshIn | None = None,
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    enterprise_hooks.check_resource(user, "dataset", key)
    return ok(_extension_service().refresh_dataset(user, key, payload.model_dump() if payload else {}))
