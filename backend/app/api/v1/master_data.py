"""主数据对外 API 网关：核心只做门面（取 Key、转发调用），实现体在 master-data 扩展。

公共入口（API Key 鉴权，免登录 JWT）：
- GET /api/v1/master-data/openapi.json          公开说明（只列已启用且模型已发布的数据服务，不含密钥）
- GET /api/v1/master-data/api/{service_path}    按服务路径查询主数据（X-API-Key / Authorization: Bearer / ?api_key=）

API Key 形如 md_<hex>，在 DataHub「主数据服务」页面创建或重置。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from app.core.errors import ApiError
from app.core.net import client_ip
from app.core.response import ok as ok_response
from app.extension.loader import manager

router = APIRouter(prefix="/master-data", tags=["master-data"])

_QUERY_KEYS = ("q", "code", "status", "page", "page_size")


def _service() -> Any:
    rec = manager.records.get("master-data")
    if rec is None or rec.status != "enabled" or not rec.loaded:
        raise ApiError(403, "EXTENSION_DISABLED", "扩展 master-data 未启用", {"ext_key": "master-data"})
    router_mod = rec.modules.get("router")
    service = getattr(router_mod, "service", None) if router_mod is not None else None
    if service is None:
        raise ApiError(503, "DEPENDENCY_UNAVAILABLE", "master-data 未提供主数据服务实现")
    return service


def _extract_api_key(request: Request) -> str:
    api_key = (request.headers.get("x-api-key") or "").strip()
    if not api_key:
        auth = (request.headers.get("authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            api_key = auth[7:].strip()
    if not api_key:
        api_key = (request.query_params.get("api_key") or "").strip()
    return api_key


def _to_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


@router.get("/openapi.json")
def openapi_document() -> dict:
    return ok_response(_service().openapi_document())


@router.get("/api/{service_path}")
def invoke_service(service_path: str, request: Request) -> dict:
    service = _service()
    query = {k: request.query_params.get(k) for k in _QUERY_KEYS if request.query_params.get(k) is not None}
    data = service.read_service(
        service_path,
        q=query.get("q"),
        code=query.get("code"),
        status=query.get("status"),
        page=_to_int(query.get("page"), 1),
        page_size=_to_int(query.get("page_size"), 20),
        api_key=_extract_api_key(request),
        require_key=True,
        client_ip=client_ip(request),
    )
    return ok_response(data)