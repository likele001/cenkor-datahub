"""通用领域事件总线（P1-3）：事件目录、扇出写投递 outbox（不阻塞业务请求、不在 API 进程内发 HTTP）。

投递执行由 `datahub-worker` 的投递泵（`app.services.event_delivery`）轮询认领执行，
进程崩溃后 pending/retrying/超时 delivering 记录均可恢复，避免内存队列丢事件。
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from app.db import SessionLocal
from app.models.event import EventCatalog, EventDelivery, EventSubscription

logger = logging.getLogger("datahub.event_bus")

BUILTIN_EVENTS: list[dict[str, str]] = [
    {"event_type": "metric.published", "name": "指标发布", "category": "metric", "description": "指标版本正式发布后触发"},
    {"event_type": "dataset.pinned", "name": "数据集钉版", "category": "dataset", "description": "数据集钉版配置更新后触发"},
    {"event_type": "dashboard.published", "name": "看板发布", "category": "dashboard", "description": "看板发布后触发"},
    {"event_type": "quality.failed", "name": "质量规则失败", "category": "quality", "description": "质量规则执行结果为 fail 后触发"},
    {"event_type": "sync.completed", "name": "同步完成", "category": "sync", "description": "数据同步任务成功完成后触发"},
    {"event_type": "sync.failed", "name": "同步失败", "category": "sync", "description": "数据同步任务失败或部分失败后触发"},
    {"event_type": "alert.triggered", "name": "告警触发", "category": "alert", "description": "同步告警或看板预警触发并尝试推送时触发"},
    {"event_type": "channel.test", "name": "订阅测试事件", "category": "system", "description": "手动点击测试订阅时发送给指定订阅的测试事件"},
]


def ensure_catalog(db: Any) -> None:
    existing = {r.event_type for r in db.query(EventCatalog.event_type).all()}
    now = datetime.now(timezone.utc)
    for spec in BUILTIN_EVENTS:
        if spec["event_type"] not in existing:
            db.add(
                EventCatalog(
                    event_type=spec["event_type"],
                    name=spec["name"],
                    category=spec["category"],
                    description=spec["description"],
                    payload_schema={},
                    enabled=True,
                    created_at=now,
                    updated_at=now,
                )
            )
    db.flush()


def emit_event(event_type: str, data: dict[str, Any] | None, *, source: str = "core") -> dict[str, Any]:
    """扇出写入投递 outbox。event_type 未登记或目录已停用返回 count=0（不抛错）。"""
    event_type = (event_type or "").strip()
    if not event_type:
        return {"event_id": "", "count": 0, "delivery_ids": []}
    db = SessionLocal()
    try:
        ensure_catalog(db)
        cat = db.get(EventCatalog, event_type)
        if cat is None or not cat.enabled:
            db.rollback()
            logger.warning("[event-bus] 未登记或已停用的事件类型: %s", event_type)
            return {"event_id": "", "count": 0, "delivery_ids": []}
        now = datetime.now(timezone.utc)
        event_id = uuid.uuid4().hex
        envelope = {
            "id": event_id,
            "type": event_type,
            "occurred_at": now.isoformat(),
            "source": source or "core",
            "data": data or {},
        }
        subs = db.query(EventSubscription).filter(EventSubscription.enabled.is_(True)).all()
        matched: list[EventDelivery] = []
        for sub in subs:
            types = [str(t) for t in (sub.event_types or [])]
            if types and event_type not in types and "*" not in types:
                continue
            max_attempts = max(1, 1 + int(sub.max_retries if sub.max_retries is not None else 3))
            row = EventDelivery(
                event_id=event_id,
                event_type=event_type,
                subscription_id=int(sub.id),
                subscription_key=sub.key,
                target_url=sub.target_url,
                payload=envelope,
                status="pending",
                attempts=0,
                max_attempts=max_attempts,
                next_retry_at=now,
                attempt_log=[],
                created_at=now,
                updated_at=now,
            )
            db.add(row)
            matched.append(row)
        db.commit()
        ids = [int(r.id) for r in matched]
        if ids:
            logger.info("[event-bus] 事件 %s (%s) 扇出 %d 条投递", event_type, event_id[:8], len(ids))
        return {"event_id": event_id, "count": len(ids), "delivery_ids": ids}
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def enqueue_for_subscription(sub_id: int, event_type: str, data: dict[str, Any] | None, *, source: str = "manual") -> int:
    """向指定订阅强制入队一条投递（用于「发送测试」按钮，不受订阅事件类型勾选限制）。"""
    db = SessionLocal()
    try:
        sub = db.get(EventSubscription, sub_id)
        if sub is None:
            raise ValueError("订阅不存在")
        now = datetime.now(timezone.utc)
        eid = uuid.uuid4().hex
        row = EventDelivery(
            event_id=eid,
            event_type=event_type,
            subscription_id=int(sub.id),
            subscription_key=sub.key,
            target_url=sub.target_url,
            payload={
                "id": eid,
                "type": event_type,
                "occurred_at": now.isoformat(),
                "source": source,
                "data": data or {},
            },
            status="pending",
            attempts=0,
            max_attempts=max(1, 1 + int(sub.max_retries if sub.max_retries is not None else 3)),
            next_retry_at=now,
            attempt_log=[],
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        db.commit()
        return int(row.id)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def emit_event_safe(event_type: str, data: dict[str, Any] | None, *, source: str = "core") -> None:
    """业务钩子专用：任何异常只记日志，绝不影响发布/同步/告警主流程。"""
    try:
        emit_event(event_type, data, source=source)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[event-bus] 事件发送失败 type=%s err=%s", event_type, str(exc)[:200])
