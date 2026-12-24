"""AI 用量计量与月度配额门禁（P1-7）：ContextVar 归属、独立事务记账、30s 配额缓存。"""
from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, time as dt_time, timezone
from typing import Any, Iterator
from zoneinfo import ZoneInfo

from sqlalchemy import func

from app.config import settings
from app.core.errors import ApiError
from app.db import SessionLocal
from app.models.ai_model import AiQuota, AiUsage

logger = logging.getLogger(__name__)

_ATTR: ContextVar[dict[str, Any]] = ContextVar("datahub_ai_attr", default={})
_CACHE_TTL = 30.0
_QUOTA_CACHE: dict[tuple[str, str], tuple[float, int]] = {}
_CACHE_LOCK = threading.Lock()


class AiQuotaExceeded(ApiError):
    def __init__(self, message: str = "AI 月度配额已超限", extra: dict[str, Any] | None = None):
        super().__init__(429, "QUOTA_EXCEEDED", message, extra or {})


@contextmanager
def attribution_context(
    *,
    scope: str | None = None,
    scope_key: str | None = None,
    source: str | None = None,
    scene: str | None = None,
    path: str | None = None,
) -> Iterator[dict[str, Any]]:
    cur = dict(_ATTR.get() or {})
    for k, v in (("scope", scope), ("scope_key", scope_key), ("source", source), ("scene", scene), ("path", path)):
        if v is not None:
            cur[k] = v
    token = _ATTR.set(cur)
    try:
        yield cur
    finally:
        _ATTR.reset(token)


def current_attr(
    *,
    scope: str | None = None,
    scope_key: str | None = None,
    source: str | None = None,
    scene: str | None = None,
) -> dict[str, Any]:
    cur = dict(_ATTR.get() or {})
    try:
        from app.core.enterprise import get_workspace_code

        ws_code = (get_workspace_code() or "").strip()
    except Exception:  # noqa: BLE001
        ws_code = ""
    if ws_code:
        cur.setdefault("scope", "workspace")
        cur.setdefault("scope_key", ws_code)
        cur.setdefault("source", f"workspace:{ws_code}")
    for k, v in (("scope", scope), ("scope_key", scope_key), ("source", source), ("scene", scene)):
        if v is not None:
            cur[k] = v
    cur.setdefault("scope", "core")
    cur.setdefault("scope_key", "")
    cur.setdefault("source", "")
    cur.setdefault("scene", "")
    return cur


def _path_attr(path: str) -> dict[str, str]:
    parts = path.split("/")
    if path.startswith("/api/extensions/") and len(parts) > 3:
        key = parts[3]
        return {"scope": "extension", "scope_key": key, "source": f"extension:{key}", "path": path[:255]}
    if path.startswith("/api/v1/ai"):
        return {"scope": "core", "scope_key": "core", "source": "api:ai", "path": path[:255]}
    return {"scope": "core", "scope_key": "api", "source": "http", "path": path[:255]}


class AiMeteringMiddleware:
    """纯 ASGI 中间件（不破坏 ContextVar 传播）：从请求路径推导用量归属。"""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path") or ""
        attr = _path_attr(path)
        attr["scene"] = ""
        token = _ATTR.set(attr)
        try:
            await self.app(scope, receive, send)
        finally:
            _ATTR.reset(token)


def _month_start_utc() -> datetime:
    tz = ZoneInfo(settings.TZ or "Asia/Shanghai")
    local_now = datetime.now(tz)
    local_start = datetime.combine(local_now.date().replace(day=1), dt_time.min, tzinfo=tz)
    return local_start.astimezone(timezone.utc)


def invalidate_quota_cache() -> None:
    with _CACHE_LOCK:
        _QUOTA_CACHE.clear()


def _find_quota(db, attr: dict[str, Any]) -> AiQuota | None:
    rows = db.query(AiQuota).filter(AiQuota.enabled.is_(True)).all()
    by_key = {(r.scope, r.scope_key): r for r in rows}
    scope, scope_key, scene = attr.get("scope") or "", attr.get("scope_key") or "", attr.get("scene") or ""
    order: list[tuple[str, str]] = []
    if scope in ("extension", "workspace", "tenant", "user") and scope_key:
        order.append((scope, scope_key))
    if scene:
        order.append(("scene", scene))
    if scope_key and scope != "global":
        order.append((scope, scope_key))
    order.append(("global", "*"))
    for pair in order:
        if pair in by_key:
            return by_key[pair]
    return None


def _month_used(db, q: AiQuota) -> int:
    ck = (q.scope, q.scope_key)
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _QUOTA_CACHE.get(ck)
        if hit and hit[0] > now:
            return hit[1]
    query = db.query(func.coalesce(func.sum(AiUsage.total_tokens), 0)).filter(AiUsage.created_at >= _month_start_utc())
    if q.scope != "global":
        query = query.filter(AiUsage.scope == q.scope, AiUsage.scope_key == q.scope_key)
    used = int(query.scalar() or 0)
    with _CACHE_LOCK:
        _QUOTA_CACHE[ck] = (now + _CACHE_TTL, used)
    return used


def check_quota(attr: dict[str, Any], candidate: Any = None) -> bool:
    """预检月度配额。返回 True 表示已超 warn 配额但放行；block 超限抛 AiQuotaExceeded（并记 over_quota 流水）。"""
    db = SessionLocal()
    try:
        q = _find_quota(db, attr)
        if q is None or int(q.month_token_limit or 0) <= 0:
            return False
        used = _month_used(db, q)
        limit = int(q.month_token_limit)
        if used < limit:
            return False
        if q.policy == "warn":
            return True
        info = {
            "scope": q.scope,
            "scope_key": q.scope_key,
            "limit": limit,
            "used": used,
            "policy": q.policy,
        }
    finally:
        db.close()

    # block：写一条 over_quota=True 的拒绝流水（独立事务），再抛 429
    record_usage(
        attr,
        tokens_in=0,
        tokens_out=0,
        latency_ms=0,
        ok=False,
        error="quota_exceeded",
        over_quota=True,
        model_code=getattr(candidate, "model_code", "") or "",
        model_id=getattr(candidate, "model_id", "") or "",
        gateway_code=getattr(candidate, "gateway_code", "") or "",
        capability=getattr(candidate, "capability", "") or "",
    )
    raise AiQuotaExceeded(f"AI 月度配额已超限（上限 {info['limit']} tokens，已用 {info['used']}）", info)


def record_usage(
    attr: dict[str, Any],
    *,
    tokens_in: int = 0,
    tokens_out: int = 0,
    latency_ms: int = 0,
    ok: bool = True,
    error: str = "",
    over_quota: bool = False,
    model_code: str = "",
    model_id: str = "",
    gateway_code: str = "",
    capability: str = "",
) -> None:
    """独立 SessionLocal 事务记账：业务回滚不影响成本归属，记账异常不外溢。"""
    total = max(0, int(tokens_in)) + max(0, int(tokens_out))
    db = SessionLocal()
    try:
        row = AiUsage(
            scope=str(attr.get("scope") or "core")[:32],
            scope_key=str(attr.get("scope_key") or "")[:128],
            source=str(attr.get("source") or "")[:64],
            model_code=str(model_code or "")[:64],
            model_id=str(model_id or "")[:128],
            gateway_code=str(gateway_code or "")[:64],
            capability=str(capability or "")[:32],
            scene=str(attr.get("scene") or "")[:64],
            tokens_in=max(0, int(tokens_in)),
            tokens_out=max(0, int(tokens_out)),
            total_tokens=total,
            latency_ms=max(0, int(latency_ms)),
            ok=bool(ok),
            error=str(error or "")[:500],
            over_quota=bool(over_quota),
            request_id=str(attr.get("request_id") or "")[:64],
            path=str(attr.get("path") or "")[:255],
        )
        db.add(row)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("[ai-metering] 记账失败（不影响主流程）: %s", exc)
    finally:
        db.close()
    invalidate_quota_cache()
