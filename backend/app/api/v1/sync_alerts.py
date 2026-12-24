"""同步任务告警查询与通知配置（C-02）。"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.core.alerting import (
    SYNC_ALERT_CHANNELS_KEY,
    SYNC_ALERT_ENABLED_KEY,
    SYNC_ALERT_SILENCE_KEY,
    SYNC_ALERT_WEBHOOK_KEY,
    _dispatch,
    get_alert_config,
    resolve_targets,
)
from app.core.audit import write_audit
from app.core.deps import CurrentUser, get_db, require_permission
from app.core.errors import ApiError
from app.core.response import ok
from app.models.rbac import AppSetting
from app.models.sync import SyncAlert

router = APIRouter(prefix="/sync-alerts", tags=["sync-alerts"])
_READ = require_permission("datahub:source:read")
_WRITE = require_permission("datahub:source:write")


class AlertConfigIn(BaseModel):
    enabled: bool | None = None
    silence_min: int | None = Field(default=None, ge=0, le=1440)
    webhook_url: str | None = Field(default=None, max_length=512)
    clear_webhook: bool = False
    channels: list[str] | None = None


def _local_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(ZoneInfo(settings.TZ)).isoformat()


def _mask_url(url: str) -> str:
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        netloc = parts.hostname or ""
        if parts.port:
            netloc = f"{netloc}:{parts.port}"
        query = "***" if parts.query else ""
        return urlunsplit((parts.scheme, netloc, parts.path, query, ""))
    except ValueError:
        return "***"


def _serialize_alert(row: SyncAlert) -> dict[str, Any]:
    return {
        "id": row.id,
        "job_id": row.job_id,
        "job_key": row.job_key,
        "run_id": row.run_id,
        "status": row.status,
        "error_msg": row.error_msg,
        "message": row.message,
        "occurrences": row.occurrences,
        "first_failed_at": _local_iso(row.first_failed_at),
        "last_failed_at": _local_iso(row.last_failed_at),
        "notified_at": _local_iso(row.notified_at),
        "notify_status": row.notify_status,
        "notify_detail": row.notify_detail or {},
        "resolved_at": _local_iso(row.resolved_at),
        "recovery_run_id": row.recovery_run_id,
        "recovery_notified_at": _local_iso(row.recovery_notified_at),
        "recovery_notify_status": row.recovery_notify_status or "",
        "recovery_notify_detail": row.recovery_notify_detail or {},
        "created_at": _local_iso(row.created_at),
        "updated_at": _local_iso(row.updated_at),
    }


def _set_setting(db: Session, key: str, value: Any, user_id: int | None) -> None:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    payload = {"value": value}
    if row is None:
        db.add(AppSetting(key=key, value_json=payload, remark="sync alert", updated_by=user_id))
    else:
        row.value_json = payload
        row.updated_by = user_id
        row.updated_at = datetime.now(timezone.utc)


@router.get("")
def list_sync_alerts(
    job_key: str | None = None,
    status: str | None = Query(default=None, pattern="^(firing|resolved)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    _: CurrentUser = Depends(_READ),
    db: Session = Depends(get_db),
) -> dict:
    query = db.query(SyncAlert)
    if job_key:
        query = query.filter(SyncAlert.job_key == job_key)
    if status:
        query = query.filter(SyncAlert.status == status)
    total = query.count()
    rows = (
        query.order_by(SyncAlert.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return ok(
        {
            "items": [_serialize_alert(row) for row in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@router.get("/config")
def get_sync_alert_config(_: CurrentUser = Depends(_READ), db: Session = Depends(get_db)) -> dict:
    config = get_alert_config(db)
    targets = resolve_targets(db)
    return ok(
        {
            "enabled": config["enabled"],
            "silence_min": config["silence_min"],
            "webhook_url": _mask_url(config["webhook_url"]),
            "webhook_configured": bool(config["webhook_url"]),
            "channels": config["channels"],
            "resolved_channels": [name for name, _ in targets],
            "channel_count": len(targets),
        }
    )


@router.put("/config")
def update_sync_alert_config(
    body: AlertConfigIn,
    request: Request,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    changed: list[str] = []
    if body.enabled is not None:
        _set_setting(db, SYNC_ALERT_ENABLED_KEY, bool(body.enabled), admin.id)
        changed.append("enabled")
    if body.silence_min is not None:
        _set_setting(db, SYNC_ALERT_SILENCE_KEY, int(body.silence_min), admin.id)
        changed.append("silence_min")
    if body.clear_webhook:
        _set_setting(db, SYNC_ALERT_WEBHOOK_KEY, "", admin.id)
        changed.append("webhook_url")
    elif body.webhook_url is not None and body.webhook_url.strip():
        url = body.webhook_url.strip()
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ApiError(422, "VALIDATION_FAILED", "webhook_url 必须是 http/https 地址")
        _set_setting(db, SYNC_ALERT_WEBHOOK_KEY, url, admin.id)
        changed.append("webhook_url")
    if body.channels is not None:
        channels = [str(c).strip() for c in body.channels if str(c).strip()]
        _set_setting(db, SYNC_ALERT_CHANNELS_KEY, channels, admin.id)
        changed.append("channels")
    write_audit(
        db,
        "sync.alert_config",
        request=request,
        actor_id=admin.id,
        actor_name=admin.username,
        target_type="setting",
        target_key="sync.alert",
        detail={"changed": changed},
    )
    db.commit()
    config = get_alert_config(db)
    return ok(
        {
            "enabled": config["enabled"],
            "silence_min": config["silence_min"],
            "webhook_configured": bool(config["webhook_url"]),
            "channels": config["channels"],
        }
    )


@router.post("/test")
def test_sync_alert(
    request: Request,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    payload = {
        "msgtype": "text",
        "text": {"content": "[DataHub 测试] 同步任务告警通道连通性测试"},
        "event": "sync_alert_test",
        "ts": datetime.now(timezone.utc).isoformat(),
    }
    dispatch = _dispatch(db, payload)
    write_audit(
        db,
        "sync.alert_test",
        request=request,
        actor_id=admin.id,
        actor_name=admin.username,
        target_type="setting",
        target_key="sync.alert",
        detail={"status": dispatch["status"], "sent": dispatch["sent"], "failed": dispatch["failed"]},
    )
    db.commit()
    return ok(dispatch)
