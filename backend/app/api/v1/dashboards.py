"""看板网关（06 篇第 8 节）：核心只做权限校验与委托，实现体在 dashboard-studio 扩展。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core import enterprise as enterprise_hooks
from app.core.deps import CurrentUser, require_permission
from app.core.errors import ApiError
from app.core.response import ok
from app.extension.loader import manager

router = APIRouter(prefix="/dashboards", tags=["dashboards"])

_READ = require_permission("datahub:dashboard:read")
_WRITE = require_permission("datahub:dashboard:write")
_PUBLISH = require_permission("datahub:dashboard:publish")


class DashboardCreateIn(BaseModel):
    key: str
    name: str | None = None
    mode: str = "normal"
    layout_json: dict[str, Any] = Field(default_factory=dict)
    changelog: str | None = None


class DashboardUpdateIn(BaseModel):
    name: str | None = None
    mode: str | None = None
    layout_json: dict[str, Any] | None = None
    changelog: str | None = None


class DashboardRenderIn(BaseModel):
    filters: dict[str, Any] = Field(default_factory=dict)
    components: list[str] | None = None
    refresh_cache: bool = False


class TemplateImportIn(BaseModel):
    template_key: str
    key: str | None = None
    name: str | None = None


def _dashboard_service() -> Any:
    rec = manager.records.get("dashboard-studio")
    if rec is None or rec.status != "enabled" or not rec.loaded:
        raise ApiError(
            403,
            "EXTENSION_DISABLED",
            "扩展 dashboard-studio 未启用",
            {"ext_key": "dashboard-studio"},
        )
    router_mod = rec.modules.get("router")
    service = getattr(router_mod, "dashboard_service", None) if router_mod is not None else None
    if service is None:
        raise ApiError(503, "DEPENDENCY_UNAVAILABLE", "dashboard-studio 未提供看板服务实现")
    return service


@router.get("/templates")
def list_templates(user: CurrentUser = Depends(_READ)) -> dict:
    return ok(_dashboard_service().list_templates(user))


@router.post("/from-template")
def create_from_template(
    payload: TemplateImportIn, user: CurrentUser = Depends(_WRITE)
) -> dict:
    data = _dashboard_service().create_from_template(user, payload.model_dump())
    key = data.get("key") if isinstance(data, dict) else None
    if key:
        enterprise_hooks.assign_resource(user, "dashboard", str(key))
    return ok(data)


@router.get("")
def list_dashboards(
    q: str | None = None,
    status: str | None = None,
    mode: str | None = None,
    page: int = 1,
    page_size: int = 20,
    user: CurrentUser = Depends(_READ),
) -> dict:
    data = _dashboard_service().list_dashboards(
        user, q=q, status=status, mode=mode, page=page, page_size=page_size
    )
    return ok(enterprise_hooks.filter_list(user, "dashboard", data))


@router.post("")
def create_dashboard(payload: DashboardCreateIn, user: CurrentUser = Depends(_WRITE)) -> dict:
    enterprise_hooks.check_quota(user, "dashboard")
    data = _dashboard_service().create_dashboard(user, payload.model_dump())
    key = data.get("key") if isinstance(data, dict) else None
    if key:
        enterprise_hooks.assign_resource(user, "dashboard", str(key))
    return ok(data)


@router.get("/{key}")
def get_dashboard(key: str, user: CurrentUser = Depends(_READ)) -> dict:
    enterprise_hooks.check_resource(user, "dashboard", key)
    return ok(_dashboard_service().get_dashboard(user, key))


@router.put("/{key}")
def update_dashboard(
    key: str, payload: DashboardUpdateIn, user: CurrentUser = Depends(_WRITE)
) -> dict:
    enterprise_hooks.check_resource(user, "dashboard", key)
    return ok(
        _dashboard_service().update_dashboard(user, key, payload.model_dump(exclude_unset=True))
    )


@router.post("/{key}/publish")
def publish_dashboard(key: str, user: CurrentUser = Depends(_PUBLISH)) -> dict:
    enterprise_hooks.check_resource(user, "dashboard", key)
    enterprise_hooks.check_publish(user, "dashboard", key)
    data = _dashboard_service().publish_dashboard(user, key)
    enterprise_hooks.after_publish(user, "dashboard", key)
    from app.services.event_bus import emit_event_safe

    ver = (data.get("current_version") or data.get("version")) if isinstance(data, dict) else None
    emit_event_safe(
        "dashboard.published",
        {"key": key, "dashboard_key": key, "version": ver, "published_by": getattr(user, "username", "")},
        source="core.dashboards",
    )
    return ok(data)


@router.get("/{key}/versions")
def list_dashboard_versions(key: str, user: CurrentUser = Depends(_READ)) -> dict:
    enterprise_hooks.check_resource(user, "dashboard", key)
    return ok(_dashboard_service().list_versions(user, key))


@router.post("/{key}/render")
def render_dashboard(
    key: str, payload: DashboardRenderIn, user: CurrentUser = Depends(_READ)
) -> dict:
    enterprise_hooks.check_resource(user, "dashboard", key)
    return ok(_dashboard_service().render_dashboard(user, key, payload.model_dump()))
