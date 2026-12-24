"""AI 用量、成本归因、月度配额与模型价目接口（P1-7）。

成本口径：ai_usage 按实际命中 model_id 左连接 ai_model_prices（别名不建价目、不取别名价），
按 (day, scope_key, model_code) 聚合，cost = tokens_in/1e6*in_price + tokens_out/1e6*out_price + ok_calls*per_call_price。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Date, cast, func
from sqlalchemy.orm import Session

from app.config import settings
from app.core.audit import write_audit
from app.core.deps import CurrentUser, get_db, require_permission
from app.core.errors import ApiError
from app.core.response import ok
from app.models.ai_model import AiGateway, AiModel, AiModelPrice, AiQuota, AiUsage
from app.services.ai_metering import _month_used, invalidate_quota_cache

router = APIRouter(prefix="/ai", tags=["ai-usage"])
_READ = require_permission("datahub:ai:model:read")
_WRITE = require_permission("datahub:ai:model:write")

_SCOPES = {"global", "core", "extension", "workspace", "tenant", "user", "scene"}


def _iso(v: datetime | None) -> str | None:
    return v.isoformat() if v else None


def _usage_dict(u: AiUsage) -> dict[str, Any]:
    return {
        "id": int(u.id),
        "created_at": _iso(u.created_at),
        "scope": u.scope,
        "scope_key": u.scope_key,
        "source": u.source,
        "model_code": u.model_code,
        "model_id": u.model_id,
        "gateway_code": u.gateway_code,
        "capability": u.capability,
        "scene": u.scene,
        "tokens_in": int(u.tokens_in or 0),
        "tokens_out": int(u.tokens_out or 0),
        "total_tokens": int(u.total_tokens or 0),
        "latency_ms": int(u.latency_ms or 0),
        "ok": bool(u.ok),
        "error": u.error,
        "over_quota": bool(u.over_quota),
        "path": u.path,
    }


def _quota_dict(db: Session, q: AiQuota) -> dict[str, Any]:
    used = _month_used(db, q) if q.enabled and q.month_token_limit else 0
    return {
        "id": int(q.id),
        "scope": q.scope,
        "scope_key": q.scope_key,
        "month_token_limit": int(q.month_token_limit or 0),
        "used_tokens": int(used),
        "policy": q.policy,
        "enabled": bool(q.enabled),
        "created_at": _iso(q.created_at),
        "updated_at": _iso(q.updated_at),
    }


def _price_dict(p: AiModelPrice) -> dict[str, Any]:
    return {
        "id": int(p.id),
        "model_id": p.model_id,
        "input_price_per_1m": float(p.input_price_per_1m or 0),
        "output_price_per_1m": float(p.output_price_per_1m or 0),
        "cached_price_per_1m": float(p.cached_price_per_1m or 0),
        "per_call_price": float(p.per_call_price or 0),
        "note": p.note,
        "updated_at": _iso(p.updated_at),
    }


class QuotaIn(BaseModel):
    scope: str = Field(default="global", max_length=32)
    scope_key: str = Field(default="*", max_length=128)
    month_token_limit: int = Field(default=0, ge=0)
    policy: str = Field(default="block")
    enabled: bool = True


class QuotaUpdate(BaseModel):
    month_token_limit: int | None = Field(default=None, ge=0)
    policy: str | None = None
    enabled: bool | None = None


class PriceIn(BaseModel):
    model_id: str = Field(min_length=1, max_length=128)
    input_price_per_1m: float = Field(default=0.0, ge=0)
    output_price_per_1m: float = Field(default=0.0, ge=0)
    cached_price_per_1m: float = Field(default=0.0, ge=0)
    per_call_price: float = Field(default=0.0, ge=0)
    note: str = Field(default="", max_length=500)


class PriceUpdate(BaseModel):
    input_price_per_1m: float | None = Field(default=None, ge=0)
    output_price_per_1m: float | None = Field(default=None, ge=0)
    cached_price_per_1m: float | None = Field(default=None, ge=0)
    per_call_price: float | None = Field(default=None, ge=0)
    note: str | None = Field(default=None, max_length=500)


def _validate_quota(scope: str, policy: str) -> tuple[str, str]:
    s = (scope or "").strip()
    p = (policy or "").strip()
    if s not in _SCOPES:
        raise ApiError(400, "INVALID_SCOPE", f"scope 须为 {sorted(_SCOPES)} 之一")
    if p not in ("block", "warn"):
        raise ApiError(400, "INVALID_POLICY", "policy 须为 block 或 warn")
    return s, p


def _validate_price(p: AiModelPrice | dict[str, Any]) -> None:
    get = (lambda k: p.get(k)) if isinstance(p, dict) else (lambda k: getattr(p, k))
    values = {k: float(get(k) or 0.0) for k in ("input_price_per_1m", "output_price_per_1m", "cached_price_per_1m", "per_call_price")}
    for k, v in values.items():
        if v < 0:
            raise ApiError(400, "INVALID_PRICE", "单价不能为负数")
    note = str(get("note") or "").strip()
    if (values["input_price_per_1m"] == 0 or values["output_price_per_1m"] == 0) and not note:
        raise ApiError(400, "PRICE_NOTE_REQUIRED", "0 价/免费模型必须填写官方依据或促销恢复条件备注（note）")


# ── 用量与成本 ─────────────────────────────────────────────────────────────────

@router.get("/usage")
def list_usage(
    scope: str | None = None,
    scope_key: str | None = None,
    model_code: str | None = None,
    model_id: str | None = None,
    scene: str | None = None,
    ok_flag: bool | None = Query(default=None, alias="ok"),
    over_quota: bool | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(_READ),
) -> dict:
    q = db.query(AiUsage)
    if scope:
        q = q.filter(AiUsage.scope == scope)
    if scope_key is not None and scope_key != "":
        q = q.filter(AiUsage.scope_key == scope_key)
    if model_code:
        q = q.filter(AiUsage.model_code == model_code)
    if model_id:
        q = q.filter(AiUsage.model_id == model_id)
    if scene:
        q = q.filter(AiUsage.scene == scene)
    if ok_flag is not None:
        q = q.filter(AiUsage.ok.is_(ok_flag))
    if over_quota is not None:
        q = q.filter(AiUsage.over_quota.is_(over_quota))
    total = q.count()
    rows = q.order_by(AiUsage.id.desc()).offset(offset).limit(limit).all()
    return ok({"items": [_usage_dict(u) for u in rows], "total": int(total), "limit": limit, "offset": offset})


@router.get("/usage/cost")
def usage_cost(
    scope_key: str | None = None,
    model_code: str | None = None,
    start: str | None = None,
    end: str | None = None,
    group_by: str = Query(default="day_scope_model", pattern="^(day_scope_model|model|scope)$"),
    limit: int = Query(default=2000, ge=1, le=10000),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(_READ),
) -> dict:
    tz = settings.TZ or "Asia/Shanghai"
    local_ts = func.timezone(tz, AiUsage.created_at)
    day_col = cast(local_ts, Date)
    q = db.query(AiUsage).filter(AiUsage.ok.is_(True))
    if scope_key is not None and scope_key != "":
        q = q.filter(AiUsage.scope_key == scope_key)
    if model_code:
        q = q.filter(AiUsage.model_code == model_code)
    if start:
        q = q.filter(local_ts >= f"{start[:10]} 00:00:00")
    if end:
        q = q.filter(local_ts <= f"{end[:10]} 23:59:59.999999")

    if group_by == "day_scope_model":
        rows = (
            q.with_entities(
                day_col.label("day"),
                AiUsage.scope_key.label("scope_key"),
                AiUsage.model_code.label("model_code"),
                AiUsage.model_id.label("model_id"),
                func.count(AiUsage.id).label("calls"),
                func.coalesce(func.sum(AiUsage.tokens_in), 0).label("tokens_in"),
                func.coalesce(func.sum(AiUsage.tokens_out), 0).label("tokens_out"),
            )
            .group_by(day_col, AiUsage.scope_key, AiUsage.model_code, AiUsage.model_id)
            .order_by(day_col.desc(), AiUsage.scope_key.asc(), AiUsage.model_code.asc())
            .limit(limit)
            .all()
        )
        items = [
            {
                "day": r.day.isoformat() if hasattr(r.day, "isoformat") else str(r.day)[:10],
                "scope_key": r.scope_key,
                "model_code": r.model_code,
                "model_id": r.model_id,
                "calls": int(r.calls or 0),
                "tokens_in": int(r.tokens_in or 0),
                "tokens_out": int(r.tokens_out or 0),
            }
            for r in rows
        ]
    elif group_by == "model":
        rows = (
            q.with_entities(
                AiUsage.model_id.label("model_id"),
                AiUsage.model_code.label("model_code"),
                func.count(AiUsage.id).label("calls"),
                func.coalesce(func.sum(AiUsage.tokens_in), 0).label("tokens_in"),
                func.coalesce(func.sum(AiUsage.tokens_out), 0).label("tokens_out"),
            )
            .group_by(AiUsage.model_id, AiUsage.model_code)
            .limit(limit)
            .all()
        )
        items = [
            {
                "day": "",
                "scope_key": "",
                "model_code": r.model_code,
                "model_id": r.model_id,
                "calls": int(r.calls or 0),
                "tokens_in": int(r.tokens_in or 0),
                "tokens_out": int(r.tokens_out or 0),
            }
            for r in rows
        ]
    else:
        rows = (
            q.with_entities(
                AiUsage.scope_key.label("scope_key"),
                func.count(AiUsage.id).label("calls"),
                func.coalesce(func.sum(AiUsage.tokens_in), 0).label("tokens_in"),
                func.coalesce(func.sum(AiUsage.tokens_out), 0).label("tokens_out"),
            )
            .group_by(AiUsage.scope_key)
            .limit(limit)
            .all()
        )
        items = [
            {
                "day": "",
                "scope_key": r.scope_key,
                "model_code": "*",
                "model_id": "*",
                "calls": int(r.calls or 0),
                "tokens_in": int(r.tokens_in or 0),
                "tokens_out": int(r.tokens_out or 0),
            }
            for r in rows
        ]

    prices = {p.model_id: p for p in db.query(AiModelPrice).all()}
    total_cost = 0.0
    total_tokens = 0
    total_calls = 0
    for it in items:
        p = prices.get(it["model_id"])
        cost = 0.0
        note = ""
        if p is not None:
            cost = (
                it["tokens_in"] / 1_000_000.0 * float(p.input_price_per_1m or 0.0)
                + it["tokens_out"] / 1_000_000.0 * float(p.output_price_per_1m or 0.0)
                + it["calls"] * float(p.per_call_price or 0.0)
            )
            note = p.note or ""
        it["total_tokens"] = it["tokens_in"] + it["tokens_out"]
        it["cost"] = round(cost, 8)
        it["price_note"] = note
        total_cost += it["cost"]
        total_tokens += it["total_tokens"]
        total_calls += it["calls"]
    return ok({
        "items": items,
        "summary": {
            "total_cost": round(total_cost, 8),
            "total_tokens": total_tokens,
            "total_calls": total_calls,
            "tz": tz,
            "group_by": group_by,
        },
    })


# ── 配额 ─────────────────────────────────────────────────────────────────────

@router.get("/quota")
def list_quota(db: Session = Depends(get_db), _: CurrentUser = Depends(_READ)) -> dict:
    rows = db.query(AiQuota).order_by(AiQuota.id.asc()).all()
    return ok({"items": [_quota_dict(db, q) for q in rows]})


@router.post("/quota")
def upsert_quota(
    payload: QuotaIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    scope, policy = _validate_quota(payload.scope, payload.policy)
    key = (payload.scope_key or "*").strip() or "*"
    q = db.query(AiQuota).filter(AiQuota.scope == scope, AiQuota.scope_key == key).first()
    if q is None:
        q = AiQuota(scope=scope, scope_key=key)
        db.add(q)
    q.month_token_limit = int(payload.month_token_limit)
    q.policy = policy
    q.enabled = bool(payload.enabled)
    q.updated_at = datetime.now(timezone.utc)
    db.commit()
    invalidate_quota_cache()
    write_audit(
        db, "ai_quota.upsert", request=request, actor_id=user.id, actor_name=user.username,
        target_type="ai_quota", target_key=f"{scope}:{key}",
        detail={"month_token_limit": q.month_token_limit, "policy": q.policy, "enabled": q.enabled},
    )
    db.commit()
    return ok(_quota_dict(db, q))


@router.put("/quota/{quota_id}")
def update_quota(
    quota_id: int,
    payload: QuotaUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    q = db.get(AiQuota, int(quota_id))
    if q is None:
        raise ApiError(404, "NOT_FOUND", "配额记录不存在")
    if payload.policy is not None:
        _, p = _validate_quota(q.scope, payload.policy)
        q.policy = p
    if payload.month_token_limit is not None:
        q.month_token_limit = int(payload.month_token_limit)
    if payload.enabled is not None:
        q.enabled = bool(payload.enabled)
    db.commit()
    invalidate_quota_cache()
    write_audit(
        db, "ai_quota.update", request=request, actor_id=user.id, actor_name=user.username,
        target_type="ai_quota", target_key=f"{q.scope}:{q.scope_key}",
        detail={"month_token_limit": q.month_token_limit, "policy": q.policy, "enabled": q.enabled},
    )
    db.commit()
    return ok(_quota_dict(db, q))


@router.delete("/quota/{quota_id}")
def delete_quota(
    quota_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    q = db.get(AiQuota, int(quota_id))
    if q is None:
        raise ApiError(404, "NOT_FOUND", "配额记录不存在")
    key = f"{q.scope}:{q.scope_key}"
    db.delete(q)
    db.commit()
    invalidate_quota_cache()
    write_audit(
        db, "ai_quota.delete", request=request, actor_id=user.id, actor_name=user.username,
        target_type="ai_quota", target_key=key,
    )
    db.commit()
    return ok({"deleted": quota_id})


# ── 价目（仅成本归因） ─────────────────────────────────────────────────────────

@router.get("/prices")
def list_prices(db: Session = Depends(get_db), _: CurrentUser = Depends(_READ)) -> dict:
    rows = db.query(AiModelPrice).order_by(AiModelPrice.model_id.asc()).all()
    return ok({"items": [_price_dict(p) for p in rows]})


@router.post("/prices")
def upsert_price(
    payload: PriceIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    mid = payload.model_id.strip()
    _validate_price(payload.model_dump())
    p = db.query(AiModelPrice).filter(AiModelPrice.model_id == mid).first()
    if p is None:
        p = AiModelPrice(model_id=mid)
        db.add(p)
    p.input_price_per_1m = payload.input_price_per_1m
    p.output_price_per_1m = payload.output_price_per_1m
    p.cached_price_per_1m = payload.cached_price_per_1m
    p.per_call_price = payload.per_call_price
    p.note = payload.note
    p.updated_at = datetime.now(timezone.utc)
    db.commit()
    write_audit(
        db, "ai_price.upsert", request=request, actor_id=user.id, actor_name=user.username,
        target_type="ai_model_price", target_key=mid,
        detail={"input_price_per_1m": p.input_price_per_1m, "output_price_per_1m": p.output_price_per_1m},
    )
    db.commit()
    return ok(_price_dict(p))


@router.put("/prices/{price_id}")
def update_price(
    price_id: int,
    payload: PriceUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    p = db.get(AiModelPrice, int(price_id))
    if p is None:
        raise ApiError(404, "NOT_FOUND", "价目不存在")
    for f in ("input_price_per_1m", "output_price_per_1m", "cached_price_per_1m", "per_call_price", "note"):
        v = getattr(payload, f)
        if v is not None:
            setattr(p, f, v)
    _validate_price(p)
    p.updated_at = datetime.now(timezone.utc)
    db.commit()
    write_audit(
        db, "ai_price.update", request=request, actor_id=user.id, actor_name=user.username,
        target_type="ai_model_price", target_key=p.model_id,
    )
    db.commit()
    return ok(_price_dict(p))


@router.delete("/prices/{price_id}")
def delete_price(
    price_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_WRITE),
) -> dict:
    p = db.get(AiModelPrice, int(price_id))
    if p is None:
        raise ApiError(404, "NOT_FOUND", "价目不存在")
    mid = p.model_id
    db.delete(p)
    db.commit()
    write_audit(
        db, "ai_price.delete", request=request, actor_id=user.id, actor_name=user.username,
        target_type="ai_model_price", target_key=mid,
    )
    db.commit()
    return ok({"deleted": price_id})


@router.get("/overview")
def ai_overview(db: Session = Depends(get_db), _: CurrentUser = Depends(_READ)) -> dict:
    tz = ZoneInfo(settings.TZ or "Asia/Shanghai")
    from datetime import datetime as dt, time as dtime

    local_now = dt.now(tz)
    month_start_utc = dt.combine(local_now.date().replace(day=1), dtime.min, tzinfo=tz).astimezone(ZoneInfo("UTC"))
    month_tokens = int(
        db.query(func.coalesce(func.sum(AiUsage.total_tokens), 0)).filter(AiUsage.created_at >= month_start_utc).scalar() or 0
    )
    month_calls = int(db.query(func.count(AiUsage.id)).filter(AiUsage.created_at >= month_start_utc, AiUsage.ok.is_(True)).scalar() or 0)
    gw_total = db.query(func.count(AiGateway.id)).scalar() or 0
    gw_enabled = db.query(func.count(AiGateway.id)).filter(AiGateway.enabled.is_(True)).scalar() or 0
    model_total = db.query(func.count(AiModel.id)).scalar() or 0
    model_active = db.query(func.count(AiModel.id)).filter(AiModel.is_active.is_(True)).scalar() or 0
    return ok({
        "ai_provider": str(getattr(settings, "AI_PROVIDER", "rule") or "rule"),
        "ai_enabled": bool(getattr(settings, "AI_ENABLED", False)),
        "offline": str(getattr(settings, "AI_PROVIDER", "rule") or "rule").strip().lower() != "llm",
        "gateways_total": int(gw_total),
        "gateways_enabled": int(gw_enabled),
        "models_total": int(model_total),
        "models_active": int(model_active),
        "month_tokens": month_tokens,
        "month_calls": month_calls,
    })
