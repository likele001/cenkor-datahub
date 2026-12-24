"""事件订阅与 Webhook 推送 API（P1-3）：目录、订阅 CRUD、测试发送、投递日志与重放。"""
from __future__ import annotations

import re
import secrets as py_secrets
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.core.audit import write_audit
from app.core.deps import CurrentUser, require_permission
from app.core.errors import ApiError
from app.core.response import ok
from app.core.secrets import encrypt_secret
from app.db import SessionLocal
from app.models.event import EventCatalog, EventDelivery, EventSubscription
from app.services.event_bus import enqueue_for_subscription, ensure_catalog
from app.services.event_delivery import new_secret

router = APIRouter(prefix="/events", tags=["events"])

_READ = require_permission("datahub:event:read")
_WRITE = require_permission("datahub:event:write")

_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{3,64}$")
_HEADER_KEY_RE = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]{1,80}$")
_FORBIDDEN_HEADER_KEYS = {
    "content-type", "content-length", "host",
    "x-datahub-signature", "x-datahub-event", "x-datahub-delivery",
    "x-datahub-event-id", "x-datahub-timestamp", "user-agent",
}


class SubscriptionIn(BaseModel):
    key: str | None = None
    name: str = ""
    target_url: str
    event_types: list[str] = Field(default_factory=list)
    secret: str | None = None
    clear_secret: bool = False
    headers: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    timeout_seconds: int = 10
    max_retries: int = 3
    retry_base_seconds: int = 2


class SubscriptionUpdateIn(BaseModel):
    name: str | None = None
    target_url: str | None = None
    event_types: list[str] | None = None
    secret: str | None = None
    clear_secret: bool = False
    headers: dict[str, str] | None = None
    enabled: bool | None = None
    timeout_seconds: int | None = None
    max_retries: int | None = None
    retry_base_seconds: int | None = None


def _iso(v: Any) -> str | None:
    return v.isoformat() if isinstance(v, datetime) else None


def _validate_url(url: str) -> str:
    u = (url or "").strip()
    if len(u) > 1024:
        raise ApiError(422, "INVALID_WEBHOOK_URL", "Webhook URL 长度不能超过 1024")
    parsed = urlparse(u)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ApiError(422, "INVALID_WEBHOOK_URL", "Webhook URL 仅支持 http:// 或 https:// 地址")
    if parsed.username or parsed.password:
        raise ApiError(422, "INVALID_WEBHOOK_URL", "Webhook URL 不允许内嵌用户名/密码凭据")
    return u


def _validate_event_types(db: Any, types: list[str] | None) -> list[str]:
    ensure_catalog(db)
    clean = list(dict.fromkeys(str(t).strip() for t in (types or []) if str(t).strip()))
    if len(clean) > 32:
        raise ApiError(422, "INVALID_EVENT_TYPE", "单个订阅最多选择 32 种事件类型")
    if not clean:
        return []
    valid = {r.event_type for r in db.query(EventCatalog).filter(EventCatalog.enabled.is_(True)).all()}
    bad = [t for t in clean if t not in valid]
    if bad:
        raise ApiError(422, "INVALID_EVENT_TYPE", f"未登记或已停用的事件类型：{', '.join(bad)}", {"invalid": bad})
    return clean


def _validate_headers(headers: dict[str, str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in (headers or {}).items():
        ks = str(k).strip()
        if not _HEADER_KEY_RE.match(ks):
            raise ApiError(422, "INVALID_HEADER", f"HTTP 头名称非法：{ks}")
        if ks.lower() in _FORBIDDEN_HEADER_KEYS:
            raise ApiError(422, "INVALID_HEADER", f"HTTP 头 {ks} 为 DataHub 保留签名/协议头，不可覆盖")
        if len(str(v)) > 512:
            raise ApiError(422, "INVALID_HEADER", f"HTTP 头 {ks} 的值超长（≤512）")
        out[ks] = str(v)
    if len(out) > 20:
        raise ApiError(422, "INVALID_HEADER", "自定义请求头最多 20 个")
    return out


def _validate_nums(timeout: Any, retries: Any, base: Any) -> tuple[int, int, int]:
    t = int(timeout if timeout is not None else 10)
    r = int(retries if retries is not None else 3)
    b = int(base if base is not None else 2)
    if not (1 <= t <= 60):
        raise ApiError(422, "VALIDATION_FAILED", "timeout_seconds 需在 1~60 之间")
    if not (0 <= r <= 10):
        raise ApiError(422, "VALIDATION_FAILED", "max_retries 需在 0~10 之间")
    if not (1 <= b <= 60):
        raise ApiError(422, "VALIDATION_FAILED", "retry_base_seconds 需在 1~60 之间")
    return t, r, b


def _sub_dict(row: EventSubscription) -> dict[str, Any]:
    # 绝不返回 secret_enc 或任何明文 secret
    return {
        "id": int(row.id),
        "key": row.key,
        "name": row.name or row.key,
        "event_types": list(row.event_types or []),
        "target_url": row.target_url,
        "has_secret": bool(row.secret_enc),
        "secret_hint": row.secret_hint or "",
        "headers": dict(row.headers_json or {}),
        "enabled": bool(row.enabled),
        "timeout_seconds": int(row.timeout_seconds or 10),
        "max_retries": int(row.max_retries if row.max_retries is not None else 3),
        "retry_base_seconds": int(row.retry_base_seconds or 2),
        "last_delivery_at": _iso(row.last_delivery_at),
        "last_status": row.last_status or "",
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _delivery_dict(row: EventDelivery, *, with_payload: bool = False) -> dict[str, Any]:
    out = {
        "id": int(row.id),
        "event_id": row.event_id,
        "event_type": row.event_type,
        "subscription_id": int(row.subscription_id),
        "subscription_key": row.subscription_key or "",
        "target_url": row.target_url,
        "status": row.status,
        "attempts": int(row.attempts or 0),
        "max_attempts": int(row.max_attempts or 4),
        "next_retry_at": _iso(row.next_retry_at),
        "last_http_status": row.last_http_status,
        "last_error": row.last_error or "",
        "response_snippet": row.response_snippet or "",
        "signature": row.signature or "",
        "attempt_log": list(row.attempt_log or []),
        "replay_of_id": row.replay_of_id,
        "delivered_at": _iso(row.delivered_at),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }
    if with_payload:
        out["payload"] = row.payload or {}
    return out


def _actor(user: CurrentUser) -> tuple[int | None, str]:
    return int(user.id), str(getattr(user, "username", "") or "system")


@router.get("/catalog")
def list_catalog(user: CurrentUser = Depends(_READ)) -> dict:
    db = SessionLocal()
    try:
        ensure_catalog(db)
        db.commit()
        rows = db.query(EventCatalog).order_by(EventCatalog.category.asc(), EventCatalog.event_type.asc()).all()
        return ok({
            "items": [
                {
                    "event_type": r.event_type, "name": r.name, "category": r.category,
                    "description": r.description, "payload_schema": r.payload_schema or {}, "enabled": bool(r.enabled),
                }
                for r in rows
            ]
        })
    finally:
        db.close()


@router.get("/subscriptions")
def list_subscriptions(user: CurrentUser = Depends(_READ)) -> dict:
    db = SessionLocal()
    try:
        rows = db.query(EventSubscription).order_by(EventSubscription.id.desc()).all()
        return ok({"items": [_sub_dict(r) for r in rows], "total": len(rows)})
    finally:
        db.close()


@router.post("/subscriptions")
def create_subscription(payload: SubscriptionIn, user: CurrentUser = Depends(_WRITE)) -> dict:
    url = _validate_url(payload.target_url)
    headers = _validate_headers(payload.headers)
    t, r, b = _validate_nums(payload.timeout_seconds, payload.max_retries, payload.retry_base_seconds)
    key = (payload.key or "").strip() or f"sub_{py_secrets.token_hex(8)}"
    if not _KEY_RE.match(key):
        raise ApiError(422, "VALIDATION_FAILED", "key 需满足 ^[A-Za-z0-9_-]{3,64}$")
    db = SessionLocal()
    try:
        if db.query(EventSubscription).filter(EventSubscription.key == key).first() is not None:
            raise ApiError(409, "CONFLICT", f"订阅 key 已存在：{key}")
        types = _validate_event_types(db, payload.event_types)
        plain_secret = (payload.secret or "").strip() or new_secret()
        now = datetime.now(timezone.utc)
        row = EventSubscription(
            key=key, name=(payload.name or key)[:128], event_types=types, target_url=url,
            secret_enc=encrypt_secret(plain_secret), secret_hint="****" + plain_secret[-4:],
            headers_json=headers, enabled=bool(payload.enabled), timeout_seconds=t, max_retries=r,
            retry_base_seconds=b, created_by=int(user.id), created_at=now, updated_at=now,
        )
        db.add(row)
        db.flush()
        actor_id, actor_name = _actor(user)
        write_audit(db, "event.subscription_create", actor_id=actor_id, actor_name=actor_name,
                    target_type="event_subscription", target_key=row.key, detail={"event_types": types, "target_url": url})
        db.commit()
        data = _sub_dict(row)
        # 仅创建响应返回一次明文 secret 供订阅方配置验签；后续查询只回掩码
        data["secret"] = plain_secret
        return ok(data)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@router.get("/subscriptions/{sub_id}")
def get_subscription(sub_id: int, user: CurrentUser = Depends(_READ)) -> dict:
    db = SessionLocal()
    try:
        row = db.get(EventSubscription, sub_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND", "订阅不存在")
        return ok(_sub_dict(row))
    finally:
        db.close()


@router.put("/subscriptions/{sub_id}")
def update_subscription(sub_id: int, payload: SubscriptionUpdateIn, user: CurrentUser = Depends(_WRITE)) -> dict:
    patch = payload.model_dump(exclude_unset=True)
    db = SessionLocal()
    try:
        row = db.get(EventSubscription, sub_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND", "订阅不存在")
        if "target_url" in patch and patch["target_url"] is not None:
            row.target_url = _validate_url(str(patch["target_url"]))
        if "event_types" in patch and patch["event_types"] is not None:
            row.event_types = _validate_event_types(db, list(patch["event_types"]))
        if "headers" in patch and patch["headers"] is not None:
            row.headers_json = _validate_headers(dict(patch["headers"]))
        if "name" in patch and patch["name"] is not None:
            row.name = str(patch["name"])[:128]
        if "enabled" in patch and patch["enabled"] is not None:
            row.enabled = bool(patch["enabled"])
        if any(k in patch for k in ("timeout_seconds", "max_retries", "retry_base_seconds")):
            t, r, b = _validate_nums(
                patch.get("timeout_seconds", row.timeout_seconds),
                patch.get("max_retries", row.max_retries),
                patch.get("retry_base_seconds", row.retry_base_seconds),
            )
            row.timeout_seconds, row.max_retries, row.retry_base_seconds = t, r, b
        new_plain = ""
        if payload.clear_secret:
            new_plain = new_secret()
            row.secret_enc = encrypt_secret(new_plain)
            row.secret_hint = "****" + new_plain[-4:]
        elif patch.get("secret"):
            new_plain = str(patch["secret"]).strip()
            row.secret_enc = encrypt_secret(new_plain)
            row.secret_hint = "****" + new_plain[-4:]
        row.updated_at = datetime.now(timezone.utc)
        actor_id, actor_name = _actor(user)
        write_audit(db, "event.subscription_update", actor_id=actor_id, actor_name=actor_name,
                    target_type="event_subscription", target_key=row.key, detail={"fields": sorted(patch.keys()), "secret_rotated": bool(new_plain)})
        db.commit()
        data = _sub_dict(row)
        if new_plain:
            data["secret"] = new_plain
        return ok(data)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@router.delete("/subscriptions/{sub_id}")
def delete_subscription(sub_id: int, user: CurrentUser = Depends(_WRITE)) -> dict:
    db = SessionLocal()
    try:
        row = db.get(EventSubscription, sub_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND", "订阅不存在")
        key = row.key
        db.query(EventDelivery).filter(EventDelivery.subscription_id == sub_id).delete(synchronize_session=False)
        db.delete(row)
        actor_id, actor_name = _actor(user)
        write_audit(db, "event.subscription_delete", actor_id=actor_id, actor_name=actor_name,
                    target_type="event_subscription", target_key=key, detail={})
        db.commit()
        return ok({"deleted": True, "key": key})
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@router.post("/subscriptions/{sub_id}/test")
def test_subscription(sub_id: int, user: CurrentUser = Depends(_WRITE)) -> dict:
    try:
        did = enqueue_for_subscription(
            sub_id, "channel.test",
            {"message": "DataHub 事件订阅测试", "operator": user.username, "ts": datetime.now(timezone.utc).isoformat()},
            source="manual.test",
        )
    except ValueError as exc:
        raise ApiError(404, "NOT_FOUND", str(exc)) from exc
    db = SessionLocal()
    try:
        return ok(_delivery_dict(db.get(EventDelivery, did), with_payload=True))
    finally:
        db.close()


@router.get("/deliveries")
def list_deliveries(
    status: str | None = None,
    event_type: str | None = None,
    subscription_id: int | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    user: CurrentUser = Depends(_READ),
) -> dict:
    db = SessionLocal()
    try:
        q = db.query(EventDelivery)
        if status:
            q = q.filter(EventDelivery.status == status)
        if event_type:
            q = q.filter(EventDelivery.event_type == event_type)
        if subscription_id is not None:
            q = q.filter(EventDelivery.subscription_id == subscription_id)
        total = q.count()
        rows = q.order_by(EventDelivery.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
        return ok({"items": [_delivery_dict(r) for r in rows], "total": total, "page": page, "page_size": page_size})
    finally:
        db.close()


@router.get("/deliveries/{delivery_id}")
def get_delivery(delivery_id: int, user: CurrentUser = Depends(_READ)) -> dict:
    db = SessionLocal()
    try:
        row = db.get(EventDelivery, delivery_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND", "投递记录不存在")
        return ok(_delivery_dict(row, with_payload=True))
    finally:
        db.close()


def _replay(delivery_id: int, user: CurrentUser) -> dict:
    db = SessionLocal()
    try:
        old = db.get(EventDelivery, delivery_id)
        if old is None:
            raise ApiError(404, "NOT_FOUND", "投递记录不存在")
        sub = db.get(EventSubscription, int(old.subscription_id))
        if sub is None:
            raise ApiError(422, "SUBSCRIPTION_DELETED", "原订阅已删除，无法重放")
        if not sub.enabled:
            raise ApiError(422, "SUBSCRIPTION_DISABLED", "订阅已停用，请启用后再重放")
        now = datetime.now(timezone.utc)
        payload = dict(old.payload or {})
        row = EventDelivery(
            event_id=str(payload.get("id") or old.event_id),
            event_type=old.event_type,
            subscription_id=int(sub.id),
            subscription_key=sub.key,
            target_url=sub.target_url,
            payload=payload,
            status="pending",
            attempts=0,
            max_attempts=max(1, 1 + int(sub.max_retries if sub.max_retries is not None else 3)),
            next_retry_at=now,
            attempt_log=[],
            replay_of_id=int(old.id),
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        db.flush()
        actor_id, actor_name = _actor(user)
        write_audit(db, "event.delivery_replay", actor_id=actor_id, actor_name=actor_name,
                    target_type="event_delivery", target_key=str(row.id), detail={"replay_of_id": int(old.id)})
        db.commit()
        return ok(_delivery_dict(row, with_payload=True))
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@router.post("/deliveries/{delivery_id}/replay")
def replay_delivery(delivery_id: int, user: CurrentUser = Depends(_WRITE)) -> dict:
    return _replay(delivery_id, user)


@router.post("/deliveries/{delivery_id}/retry")
def retry_delivery(delivery_id: int, user: CurrentUser = Depends(_WRITE)) -> dict:
    return _replay(delivery_id, user)
