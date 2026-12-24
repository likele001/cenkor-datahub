"""数据服务网关（B-SV-02 ~ B-SV-04）：核心只做权限校验与委托，实现体在 data-service 扩展。

公共入口（API Key 鉴权）：
- GET  /api/v1/data-service/openapi.json   公开的 OpenAPI 文档（仅包含已发布接口）
- GET/POST /api/v1/data-service/api/{key}  按 API Key 调用数据接口（X-API-Key 或 Bearer）

管理入口（JWT + datahub:api:admin）：/api/v1/data-service/keys|endpoints|logs|stats|openapi
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.core.deps import CurrentUser, require_permission
from app.core.errors import ApiError
from app.core.net import client_ip
from app.core.response import ok as ok_response
from app.extension.loader import manager

router = APIRouter(prefix="/data-service", tags=["data-service"])

_ADMIN = require_permission("datahub:api:admin")


def _service() -> Any:
    rec = manager.records.get("data-service")
    if rec is None or rec.status != "enabled" or not rec.loaded:
        raise ApiError(
            403,
            "EXTENSION_DISABLED",
            "扩展 data-service 未启用",
            {"ext_key": "data-service"},
        )
    router_mod = rec.modules.get("router")
    service = getattr(router_mod, "service", None) if router_mod is not None else None
    if service is None:
        raise ApiError(503, "DEPENDENCY_UNAVAILABLE", "data-service 未提供数据服务实现")
    return service


class KeyCreateIn(BaseModel):
    name: str
    scopes: list[str] | str | None = None
    qps_limit: int = 5
    daily_quota: int = 10000
    expires_at: str | None = None


class KeyUpdateIn(BaseModel):
    name: str | None = None
    scopes: list[str] | str | None = None
    qps_limit: int | None = None
    daily_quota: int | None = None
    expires_at: str | None = None


class EndpointCreateIn(BaseModel):
    key: str
    name: str | None = None
    api_type: str
    target_key: str
    method: str = "GET"
    description: str = ""
    params_json: dict[str, Any] = Field(default_factory=dict)
    response_format: str = "envelope"
    published: bool = True


class EndpointUpdateIn(BaseModel):
    name: str | None = None
    api_type: str | None = None
    target_key: str | None = None
    method: str | None = None
    description: str | None = None
    params_json: dict[str, Any] | None = None
    response_format: str | None = None
    status: str | None = None
    published: bool | None = None


@router.get("/keys")
def list_keys(user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok_response(_service().list_keys(user))


@router.post("/keys")
def create_key(payload: KeyCreateIn, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok_response(_service().create_key(user, payload.model_dump()))


@router.put("/keys/{key_id}")
def update_key(key_id: int, payload: KeyUpdateIn, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok_response(_service().update_key(user, key_id, payload.model_dump(exclude_unset=True)))


@router.post("/keys/{key_id}/revoke")
def revoke_key(key_id: int, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok_response(_service().revoke_key(user, key_id))


@router.get("/endpoints")
def list_endpoints(
    api_type: str | None = None,
    status: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 50,
    user: CurrentUser = Depends(_ADMIN),
) -> dict:
    return ok_response(
        _service().list_endpoints(
            user, api_type=api_type, status=status, q=q, page=page, page_size=page_size
        )
    )


@router.post("/endpoints")
def create_endpoint(payload: EndpointCreateIn, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok_response(_service().create_endpoint(user, payload.model_dump()))


@router.put("/endpoints/{key}")
def update_endpoint(key: str, payload: EndpointUpdateIn, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok_response(_service().update_endpoint(user, key, payload.model_dump(exclude_unset=True)))


@router.delete("/endpoints/{key}")
def delete_endpoint(key: str, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok_response(_service().delete_endpoint(user, key))


@router.get("/logs")
def list_logs(
    key_id: int | None = None,
    key_prefix: str | None = None,
    endpoint_key: str | None = None,
    ok: bool | None = None,
    page: int = 1,
    page_size: int = 50,
    user: CurrentUser = Depends(_ADMIN),
) -> dict:
    return ok_response(
        _service().list_logs(
            user,
            key_id=key_id,
            key_prefix=key_prefix,
            endpoint_key=endpoint_key,
            ok=ok,
            page=page,
            page_size=page_size,
        )
    )


@router.get("/stats")
def get_stats(user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok_response(_service().stats(user))


@router.get("/openapi")
def preview_openapi(user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok_response(_service().openapi_document())


@router.get("/openapi.json")
def openapi_document() -> dict:
    return _service().openapi_document()


@router.post("/exports/{export_id}/download-url")
def create_export_download_url(export_id: int, request: Request, stream: bool = False) -> dict:
    """异步导出下载鉴权对接：API Key（X-API-Key / Bearer）鉴权并校验属主后签发一次性下载 URL。"""
    api_key = (request.headers.get("x-api-key") or "").strip()
    if not api_key:
        auth = (request.headers.get("authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            api_key = auth[7:].strip()
    return ok_response(_service().create_export_download_url(api_key, export_id, stream=stream))


@router.api_route("/api/{endpoint_key}", methods=["GET", "POST"])
async def invoke_api(endpoint_key: str, request: Request) -> JSONResponse:
    service = _service()
    query: dict[str, Any] = {}
    for key, value in request.query_params.multi_items():
        if key in query:
            current = query[key]
            if isinstance(current, list):
                current.append(value)
            else:
                query[key] = [current, value]
        else:
            query[key] = value
    body: Any = None
    if request.method in ("POST", "PUT", "PATCH"):
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001 - 非 JSON 请求体按空处理，由参数校验返回 422
            body = None
    api_key = (request.headers.get("x-api-key") or "").strip()
    if not api_key:
        auth = (request.headers.get("authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            api_key = auth[7:].strip()
    status, payload, headers = service.invoke(
        endpoint_key,
        method=request.method,
        query=query,
        body=body,
        api_key=api_key,
        client_ip=client_ip(request),
        trace_id=getattr(request.state, "trace_id", ""),
    )
    return JSONResponse(status_code=status, content=payload, headers=headers or None)
