"""AI 网关 / 模型 / 能力 / 场景路由与解析预览接口（P1-7）。

读：datahub:ai:model:read；写与探活测试：datahub:ai:model:write。
密钥只进不出：写接口接受明文 api_key 加密落库，所有读接口只返回 api_key_hint（****xxxx）。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.audit import write_audit
from app.core.deps import CurrentUser, get_db, require_permission
from app.core.errors import ApiError
from app.core.response import ok
from app.core.secrets import encrypt_secret
from app.models.ai_model import AiCapability, AiGateway, AiModel, AiRoute
from app.services.ai_client import chat as ai_chat
from app.services.ai_probe import probe_model, test_gateway
from app.services.ai_registry import SCENE_CAPABILITY, resolve_candidates

router = APIRouter(prefix="/ai", tags=["ai-models"])
_READ = require_permission("datahub:ai:model:read")
_WRITE = require_permission("datahub:ai:model:write")

_CODE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,62}$")
_SCENE_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
_CAP_RE = re.compile(r"^[a-z][a-z0-9_-]{0,30}$")


def _iso(v: datetime | None) -> str | None:
    return v.isoformat() if v else None


def _gw_dict(g: AiGateway, models_count: int | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {
        "id": int(g.id),
        "code": g.code,
        "display_name": g.display_name,
        "base_url": g.base_url,
        "api_key_hint": g.api_key_hint or "",
        "has_api_key": bool(g.api_key_enc),
        "timeout_seconds": int(g.timeout_seconds or 30),
        "max_retries": int(g.max_retries or 0),
        "enabled": bool(g.enabled),
        "is_default": bool(g.is_default),
        "sort_order": int(g.sort_order or 0),
        "last_test_at": _iso(g.last_test_at),
        "last_test_ok": bool(g.last_test_ok),
        "created_at": _iso(g.created_at),
        "updated_at": _iso(g.updated_at),
    }
    if models_count is not None:
        d["models_count"] = models_count
    return d


def _model_dict(m: AiModel, gw: AiGateway | None = None) -> dict[str, Any]:
    return {
        "id": int(m.id),
        "gateway_id": int(m.gateway_id),
        "gateway_code": gw.code if gw else "",
        "code": m.code,
        "display_name": m.display_name,
        "model_id": m.model_id,
        "capability": m.capability,
        "is_vision": bool(m.is_vision),
        "is_default": bool(m.is_default),
        "is_active": bool(m.is_active),
        "sort_order": int(m.sort_order or 0),
        "created_at": _iso(m.created_at),
        "updated_at": _iso(m.updated_at),
    }


def _cap_dict(c: AiCapability, gw_code: str = "") -> dict[str, Any]:
    return {
        "capability": c.capability,
        "provider_id": int(c.provider_id) if c.provider_id else None,
        "gateway_code": gw_code,
        "model": c.model,
        "params": dict(c.params or {}),
        "enabled": bool(c.enabled),
        "updated_at": _iso(c.updated_at),
    }


def _route_dict(r: AiRoute, gw_code: str = "") -> dict[str, Any]:
    return {
        "id": int(r.id),
        "scene": r.scene,
        "provider_id": int(r.provider_id),
        "gateway_code": gw_code,
        "model": r.model,
        "priority": int(r.priority),
        "params": dict(r.params or {}),
        "enabled": bool(r.enabled),
        "created_at": _iso(r.created_at),
        "updated_at": _iso(r.updated_at),
    }


def _clean_url(url: str) -> str:
    u = (url or "").strip()
    if not (u.startswith("http://") or u.startswith("https://")):
        raise ApiError(400, "INVALID_BASE_URL", "base_url 必须以 http:// 或 https:// 开头")
    return u


class GatewayCreate(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    display_name: str = Field(default="", max_length=128)
    base_url: str = Field(min_length=1, max_length=512)
    api_key: str | None = Field(default=None, max_length=512)
    timeout_seconds: int = Field(default=30, ge=1, le=300)
    max_retries: int = Field(default=1, ge=0, le=5)
    enabled: bool = True
    is_default: bool = False
    sort_order: int = Field(default=0, ge=-10000, le=10000)


class GatewayUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=128)
    base_url: str | None = Field(default=None, max_length=512)
    api_key: str | None = Field(default=None, max_length=512)
    clear_key: bool = False
    timeout_seconds: int | None = Field(default=None, ge=1, le=300)
    max_retries: int | None = Field(default=None, ge=0, le=5)
    enabled: bool | None = None
    is_default: bool | None = None
    sort_order: int | None = Field(default=None, ge=-10000, le=10000)


class ModelCreate(BaseModel):
    gateway_id: int
    code: str = Field(min_length=1, max_length=64)
    display_name: str = Field(default="", max_length=128)
    model_id: str = Field(min_length=1, max_length=128)
    capability: str = Field(default="chat", max_length=32)
    is_vision: bool = False
    is_default: bool = False
    is_active: bool = True
    sort_order: int = Field(default=0, ge=-10000, le=10000)


class ModelUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=128)
    model_id: str | None = Field(default=None, min_length=1, max_length=128)
    capability: str | None = Field(default=None, max_length=32)
    is_vision: bool | None = None
    is_default: bool | None = None
    is_active: bool | None = None
    sort_order: int | None = Field(default=None, ge=-10000, le=10000)


class CapabilityIn(BaseModel):
    provider_id: int | None = None
    model: str = Field(default="", max_length=128)
    params: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class RouteCreate(BaseModel):
    scene: str = Field(min_length=1, max_length=64)
    provider_id: int
    model: str = Field(min_length=1, max_length=128)
    priority: int = Field(default=100, ge=1, le=1000000)
    params: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class RouteUpdate(BaseModel):
    provider_id: int | None = None
    model: str | None = Field(default=None, max_length=128)
    priority: int | None = Field(default=None, ge=1, le=1000000)
    params: dict[str, Any] | None = None
    enabled: bool | None = None


class GatewayTestIn(BaseModel):
    model_code: str | None = None


class ResolveIn(BaseModel):
    scene: str | None = None
    capability: str | None = None
    model_code: str | None = None
    gateway_id: int | None = None
    params: dict[str, Any] | None = None


class ChatIn(BaseModel):
    messages: list[dict[str, Any]] = Field(min_length=1, max_length=50)
    scene: str | None = None
    model_code: str | None = None
    params: dict[str, Any] | None = None
    json_mode: bool = False


def _get_gw(db: Session, gw_id: int) -> AiGateway:
    row = db.get(AiGateway, int(gw_id))
    if row is None:
        raise ApiError(404, "NOT_FOUND", "网关不存在")
    return row


def _get_model(db: Session, model_pk: int) -> AiModel:
    row = db.get(AiModel, int(model_pk))
    if row is None:
        raise ApiError(404, "NOT_FOUND", "模型不存在")
    return row


# ── 网关 ─────────────────────────────────────────────────────────────────────

@router.get("/gateways")
def list_gateways(db: Session = Depends(get_db), _: CurrentUser = Depends(_READ)) -> dict:
    gws = db.query(AiGateway).order_by(AiGateway.sort_order.asc(), AiGateway.id.asc()).all()
    items = []
    for g in gws:
        cnt = db.query(AiModel).filter(AiModel.gateway_id == g.id).count()
        items.append(_gw_dict(g, int(cnt)))
    return ok({"items": items})


@router.post("/gateways")
def create_gateway(
    payload: GatewayCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    if not _CODE_RE.match(payload.code):
        raise ApiError(400, "INVALID_CODE", "网关 code 须以字母开头，仅含字母/数字/下划线/中划线")
    if db.query(AiGateway).filter(AiGateway.code == payload.code).first() is not None:
        raise ApiError(409, "DUPLICATE_CODE", f"网关 code 已存在：{payload.code}")
    from app.core.secrets import mask_secret

    g = AiGateway(
        code=payload.code,
        display_name=payload.display_name,
        base_url=_clean_url(payload.base_url),
        api_key_enc=encrypt_secret(payload.api_key or ""),
        api_key_hint=mask_secret(payload.api_key or ""),
        timeout_seconds=payload.timeout_seconds,
        max_retries=payload.max_retries,
        enabled=payload.enabled,
        is_default=payload.is_default,
        sort_order=payload.sort_order,
    )
    db.add(g)
    db.commit()
    write_audit(
        db, "ai_gateway.create", request=request, actor_id=user.id, actor_name=user.username,
        target_type="ai_gateway", target_key=g.code, detail={"base_url": g.base_url, "has_key": bool(g.api_key_enc)},
    )
    db.commit()
    return ok(_gw_dict(g, 0))


@router.put("/gateways/{gw_id}")
def update_gateway(
    gw_id: int,
    payload: GatewayUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    from app.core.secrets import mask_secret

    g = _get_gw(db, gw_id)
    if payload.display_name is not None:
        g.display_name = payload.display_name
    if payload.base_url is not None:
        g.base_url = _clean_url(payload.base_url)
    if payload.clear_key:
        g.api_key_enc = ""
        g.api_key_hint = ""
    elif payload.api_key is not None and payload.api_key != "":
        g.api_key_enc = encrypt_secret(payload.api_key)
        g.api_key_hint = mask_secret(payload.api_key)
    for f in ("timeout_seconds", "max_retries", "enabled", "is_default", "sort_order"):
        v = getattr(payload, f)
        if v is not None:
            setattr(g, f, v)
    g.updated_at = datetime.now(timezone.utc)
    db.commit()
    write_audit(
        db, "ai_gateway.update", request=request, actor_id=user.id, actor_name=user.username,
        target_type="ai_gateway", target_key=g.code, detail={"changed": sorted(k for k in payload.model_dump(exclude_unset=True) if k != "api_key")},
    )
    db.commit()
    return ok(_gw_dict(g))


@router.delete("/gateways/{gw_id}")
def delete_gateway(
    gw_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    g = _get_gw(db, gw_id)
    code = g.code
    db.query(AiCapability).filter(AiCapability.provider_id == g.id).delete(synchronize_session=False)
    db.delete(g)
    db.commit()
    write_audit(
        db, "ai_gateway.delete", request=request, actor_id=user.id, actor_name=user.username,
        target_type="ai_gateway", target_key=code,
    )
    db.commit()
    return ok({"deleted": code})


@router.post("/gateways/{gw_id}/test")
def gateway_test(
    gw_id: int,
    payload: GatewayTestIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    g = _get_gw(db, gw_id)
    return ok(test_gateway(db, g, model_code=payload.model_code, user=user, request=request))


# ── 模型 ─────────────────────────────────────────────────────────────────────

@router.get("/models")
def list_models(
    gateway_id: int | None = None,
    capability: str | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(_READ),
) -> dict:
    q = db.query(AiModel, AiGateway).join(AiGateway, AiGateway.id == AiModel.gateway_id)
    if gateway_id is not None:
        q = q.filter(AiModel.gateway_id == gateway_id)
    if capability:
        q = q.filter(AiModel.capability == capability)
    rows = q.order_by(AiModel.gateway_id.asc(), AiModel.sort_order.asc(), AiModel.id.asc()).all()
    return ok({"items": [_model_dict(m, g) for m, g in rows]})


@router.post("/models")
def create_model(
    payload: ModelCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    _get_gw(db, payload.gateway_id)
    if not _CODE_RE.match(payload.code):
        raise ApiError(400, "INVALID_CODE", "模型 code 须以字母开头，仅含字母/数字/下划线/中划线")
    if not _CAP_RE.match(payload.capability):
        raise ApiError(400, "INVALID_CAPABILITY", "capability 格式非法")
    dup = db.query(AiModel).filter(AiModel.gateway_id == payload.gateway_id, AiModel.code == payload.code).first()
    if dup is not None:
        raise ApiError(409, "DUPLICATE_CODE", f"该网关下模型 code 已存在：{payload.code}")
    m = AiModel(**payload.model_dump())
    db.add(m)
    db.commit()
    write_audit(
        db, "ai_model.create", request=request, actor_id=user.id, actor_name=user.username,
        target_type="ai_model", target_key=m.code, detail={"gateway_id": m.gateway_id, "model_id": m.model_id, "capability": m.capability},
    )
    db.commit()
    return ok(_model_dict(m))


@router.put("/models/{model_pk}")
def update_model(
    model_pk: int,
    payload: ModelUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    m = _get_model(db, model_pk)
    if payload.capability is not None and not _CAP_RE.match(payload.capability):
        raise ApiError(400, "INVALID_CAPABILITY", "capability 格式非法")
    for f in ("display_name", "model_id", "capability", "is_vision", "is_default", "is_active", "sort_order"):
        v = getattr(payload, f)
        if v is not None:
            setattr(m, f, v)
    m.updated_at = datetime.now(timezone.utc)
    db.commit()
    write_audit(
        db, "ai_model.update", request=request, actor_id=user.id, actor_name=user.username,
        target_type="ai_model", target_key=m.code,
        detail={"changed": list(payload.model_dump(exclude_unset=True).keys()), "model_id": m.model_id},
    )
    db.commit()
    return ok(_model_dict(m))


@router.delete("/models/{model_pk}")
def delete_model(
    model_pk: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    m = _get_model(db, model_pk)
    code = m.code
    db.delete(m)
    db.commit()
    write_audit(
        db, "ai_model.delete", request=request, actor_id=user.id, actor_name=user.username,
        target_type="ai_model", target_key=code,
    )
    db.commit()
    return ok({"deleted": code})


@router.post("/models/{model_pk}/probe")
def model_probe(
    model_pk: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    m = _get_model(db, model_pk)
    return ok(probe_model(db, m, user=user, request=request))


# ── 能力与场景路由 ─────────────────────────────────────────────────────────────

@router.get("/capabilities")
def list_capabilities(db: Session = Depends(get_db), _: CurrentUser = Depends(_READ)) -> dict:
    rows = db.query(AiCapability, AiGateway).outerjoin(AiGateway, AiGateway.id == AiCapability.provider_id).all()
    return ok({
        "items": [_cap_dict(c, g.code if g else "") for c, g in rows],
        "scene_capability": SCENE_CAPABILITY,
    })


@router.put("/capabilities/{capability}")
def upsert_capability(
    capability: str,
    payload: CapabilityIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    if not _CAP_RE.match(capability):
        raise ApiError(400, "INVALID_CAPABILITY", "capability 格式非法")
    if payload.provider_id is not None:
        _get_gw(db, payload.provider_id)
    c = db.get(AiCapability, capability)
    if c is None:
        c = AiCapability(capability=capability, provider_id=payload.provider_id, model=payload.model, params=payload.params, enabled=payload.enabled)
        db.add(c)
    else:
        c.provider_id = payload.provider_id
        c.model = payload.model
        c.params = payload.params
        c.enabled = payload.enabled
    c.updated_at = datetime.now(timezone.utc)
    db.commit()
    write_audit(
        db, "ai_capability.upsert", request=request, actor_id=user.id, actor_name=user.username,
        target_type="ai_capability", target_key=capability, detail={"provider_id": c.provider_id, "model": c.model},
    )
    db.commit()
    return ok(_cap_dict(c))


@router.get("/routes")
def list_routes(
    scene: str | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(_READ),
) -> dict:
    q = db.query(AiRoute, AiGateway).join(AiGateway, AiGateway.id == AiRoute.provider_id)
    if scene:
        q = q.filter(AiRoute.scene == scene)
    rows = q.order_by(AiRoute.scene.asc(), AiRoute.priority.asc(), AiRoute.id.asc()).all()
    return ok({"items": [_route_dict(r, g.code) for r, g in rows]})


@router.post("/routes")
def create_route(
    payload: RouteCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    if not _SCENE_RE.match(payload.scene):
        raise ApiError(400, "INVALID_SCENE", "scene 须为小写字母/数字/下划线且以字母开头")
    _get_gw(db, payload.provider_id)
    r = AiRoute(**payload.model_dump())
    db.add(r)
    db.commit()
    write_audit(
        db, "ai_route.create", request=request, actor_id=user.id, actor_name=user.username,
        target_type="ai_route", target_key=f"{r.scene}:{r.id}", detail={"scene": r.scene, "model": r.model, "priority": r.priority},
    )
    db.commit()
    return ok(_route_dict(r))


@router.put("/routes/{route_id}")
def update_route(
    route_id: int,
    payload: RouteUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    r = db.get(AiRoute, int(route_id))
    if r is None:
        raise ApiError(404, "NOT_FOUND", "路由不存在")
    if payload.provider_id is not None:
        _get_gw(db, payload.provider_id)
    for f in ("provider_id", "model", "priority", "params", "enabled"):
        v = getattr(payload, f)
        if v is not None:
            setattr(r, f, v)
    r.updated_at = datetime.now(timezone.utc)
    db.commit()
    write_audit(
        db, "ai_route.update", request=request, actor_id=user.id, actor_name=user.username,
        target_type="ai_route", target_key=f"{r.scene}:{r.id}", detail={"changed": list(payload.model_dump(exclude_unset=True).keys())},
    )
    db.commit()
    return ok(_route_dict(r))


@router.delete("/routes/{route_id}")
def delete_route(
    route_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    r = db.get(AiRoute, int(route_id))
    if r is None:
        raise ApiError(404, "NOT_FOUND", "路由不存在")
    key = f"{r.scene}:{r.id}"
    db.delete(r)
    db.commit()
    write_audit(
        db, "ai_route.delete", request=request, actor_id=user.id, actor_name=user.username,
        target_type="ai_route", target_key=key,
    )
    db.commit()
    return ok({"deleted": route_id})


# ── 解析链预览与统一对话 ───────────────────────────────────────────────────────

def _resolve_items(db: Session, **kw: Any) -> list[dict[str, Any]]:
    cands = resolve_candidates(
        db,
        scene=kw.get("scene"),
        capability=kw.get("capability"),
        model_code=kw.get("model_code"),
        gateway_id=kw.get("gateway_id"),
        params=kw.get("params"),
    )
    return [
        {
            "model_code": c.model_code,
            "model_id": c.model_id,
            "gateway_code": c.gateway_code,
            "base_url": c.base_url,
            "capability": c.capability,
            "scene": c.scene,
            "params": dict(c.params or {}),
            "timeout_seconds": c.timeout_seconds,
            "max_retries": c.max_retries,
        }
        for c in cands
    ]


@router.get("/resolve")
def resolve_preview(
    scene: str | None = None,
    capability: str | None = None,
    model_code: str | None = None,
    gateway_id: int | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(_READ),
) -> dict:
    items = _resolve_items(db, scene=scene, capability=capability, model_code=model_code, gateway_id=gateway_id)
    return ok({"items": items, "primary": items[0] if items else None})


@router.post("/resolve")
def resolve_preview_post(
    payload: ResolveIn,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(_READ),
) -> dict:
    items = _resolve_items(db, **payload.model_dump())
    return ok({"items": items, "primary": items[0] if items else None})


@router.post("/chat")
def chat_completions(
    payload: ChatIn,
    user: CurrentUser = Depends(_READ),
) -> dict:
    result = ai_chat(
        payload.messages,
        scene=payload.scene,
        model_code=payload.model_code,
        params=payload.params,
        json_mode=payload.json_mode,
        scope="core",
        scope_key=f"user:{user.username}",
        source="api:chat",
    )
    return ok(result)
