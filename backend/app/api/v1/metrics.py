"""指标网关（06 篇第 5 节）：核心只做权限校验与委托，实现体在闭源扩展 metric-engine。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core import enterprise as enterprise_hooks
from app.core.deps import CurrentUser, require_permission
from app.core.errors import ApiError
from app.core.response import ok
from app.extension.loader import manager

router = APIRouter(prefix="/metrics", tags=["metrics"])
dimensions_router = APIRouter(tags=["metrics"])

_READ = require_permission("datahub:metric:read")
_WRITE = require_permission("datahub:metric:write")
_PUBLISH = require_permission("datahub:metric:publish")


def _extension_service() -> Any:
    rec = manager.records.get("metric-engine")
    if rec is None or rec.status != "enabled" or not rec.loaded:
        raise ApiError(
            403,
            "EXTENSION_DISABLED",
            "扩展 metric-engine 未启用",
            {"ext_key": "metric-engine"},
        )
    router_mod = rec.modules.get("router")
    service = getattr(router_mod, "service", None) if router_mod is not None else None
    if service is None:
        raise ApiError(503, "DEPENDENCY_UNAVAILABLE", "metric-engine 未提供指标服务实现")
    return service


class MetricWriteIn(BaseModel):
    key: str | None = None
    dsl_yaml: str | None = None
    dsl: dict[str, Any] | None = None
    changelog: str | None = None
    pack_key: str | None = None


class MetricPreviewIn(BaseModel):
    dsl_yaml: str | None = None
    dsl: dict[str, Any] | None = None
    dimensions: list[str] = Field(default_factory=list)
    filters: list[dict[str, Any]] = Field(default_factory=list)
    time_range: dict[str, str] | None = None
    granularity: str | None = None
    order_by: list[dict[str, Any]] = Field(default_factory=list)
    limit: int = Field(default=100, ge=1, le=100)
    include_meta: bool = True


class MetricPublishIn(BaseModel):
    changelog: str | None = None


class MetricImportIn(BaseModel):
    yaml: str | None = None
    items: list[Any] | None = None
    validate_only: bool = False
    publish: bool = False
    source_name: str | None = None
    filename: str | None = None
    pack_key: str | None = None
    changelog: str | None = None


class MetricQueryIn(BaseModel):
    version: int | None = None
    dimensions: list[str] = Field(default_factory=list)
    filters: list[dict[str, Any]] = Field(default_factory=list)
    time_range: dict[str, str] | None = None
    granularity: str | None = None
    order_by: list[dict[str, Any]] = Field(default_factory=list)
    limit: int = Field(default=500, ge=1, le=100000)
    include_meta: bool = True


def execute_metric_query(key: str, body: MetricQueryIn | dict[str, Any]) -> dict[str, Any]:
    """供健康检查等内部调用：不经过 HTTP，直接复用扩展查询服务。"""
    payload = body.model_dump() if hasattr(body, "model_dump") else dict(body)
    return _extension_service().query_metric(None, key, payload)


@router.get("")
def list_metrics(
    domain: str | None = None,
    status: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
    user: CurrentUser = Depends(_READ),
) -> dict:
    data = _extension_service().list_metrics(
        user, domain=domain, status=status, q=q, page=page, page_size=page_size
    )
    return ok(enterprise_hooks.filter_list(user, "metric", data))


@router.post("")
def create_metric(payload: MetricWriteIn, user: CurrentUser = Depends(_WRITE)) -> dict:
    enterprise_hooks.check_quota(user, "metric")
    data = _extension_service().create_metric(user, payload.model_dump())
    key = data.get("key") if isinstance(data, dict) else None
    if key:
        enterprise_hooks.assign_resource(user, "metric", str(key))
    return ok(data)


@router.get("/export")
def export_metrics(
    keys: str | None = None,
    domain: str | None = None,
    status: str | None = None,
    user: CurrentUser = Depends(_READ),
) -> dict:
    key_list = [k.strip() for k in keys.split(",") if k.strip()] if keys else None
    return ok(_extension_service().export_metrics(user, keys=key_list, domain=domain, status=status))


@router.post("/import/validate")
def validate_import(payload: MetricImportIn, user: CurrentUser = Depends(_WRITE)) -> dict:
    data = payload.model_dump()
    data["validate_only"] = True
    return ok(_extension_service().import_metrics(user, data))


@router.post("/import")
def import_metrics(payload: MetricImportIn, user: CurrentUser = Depends(_WRITE)) -> dict:
    return ok(_extension_service().import_metrics(user, payload.model_dump()))


@router.get("/{key}")
def get_metric(key: str, user: CurrentUser = Depends(_READ)) -> dict:
    enterprise_hooks.check_resource(user, "metric", key)
    return ok(_extension_service().get_metric(user, key))


@router.put("/{key}")
def update_metric(key: str, payload: MetricWriteIn, user: CurrentUser = Depends(_WRITE)) -> dict:
    enterprise_hooks.check_resource(user, "metric", key)
    return ok(_extension_service().update_metric(user, key, payload.model_dump()))


@router.post("/{key}/preview")
def preview_metric(key: str, payload: MetricPreviewIn, user: CurrentUser = Depends(_WRITE)) -> dict:
    enterprise_hooks.check_resource(user, "metric", key)
    return ok(_extension_service().preview_metric(user, key, payload.model_dump()))


@router.post("/{key}/publish")
def publish_metric(
    key: str,
    payload: MetricPublishIn | None = None,
    user: CurrentUser = Depends(_PUBLISH),
) -> dict:
    enterprise_hooks.check_resource(user, "metric", key)
    enterprise_hooks.check_publish(user, "metric", key)
    data = _extension_service().publish_metric(user, key, payload.model_dump() if payload else {})
    enterprise_hooks.after_publish(user, "metric", key)
    from app.services.event_bus import emit_event_safe

    emit_event_safe(
        "metric.published",
        {
            "key": key,
            "metric_key": key,
            "name": (data.get("name") if isinstance(data, dict) else "") or "",
            "version": (data.get("current_version") or data.get("version")) if isinstance(data, dict) else None,
            "published_by": getattr(user, "username", ""),
        },
        source="core.metrics",
    )
    return ok(data)


@router.get("/{key}/versions")
def list_versions(key: str, user: CurrentUser = Depends(_READ)) -> dict:
    return ok(_extension_service().list_versions(user, key))


@router.get("/{key}/versions/{no}")
def get_version(key: str, no: int, user: CurrentUser = Depends(_READ)) -> dict:
    return ok(_extension_service().get_version(user, key, no))


@router.get("/{key}/versions/{left_no}/diff/{right_no}")
def compare_versions(
    key: str,
    left_no: int,
    right_no: int,
    user: CurrentUser = Depends(_READ),
) -> dict:
    return ok(_extension_service().compare_versions(user, key, left_no, right_no))


@router.post("/{key}/query")
def query_metric(key: str, payload: MetricQueryIn, user: CurrentUser = Depends(_READ)) -> dict:
    enterprise_hooks.check_resource(user, "metric", key)
    return ok(_extension_service().query_metric(user, key, payload.model_dump()))


@dimensions_router.get("/dimensions")
def list_dimensions(user: CurrentUser = Depends(_READ)) -> dict:
    return ok(_extension_service().list_dimensions())
