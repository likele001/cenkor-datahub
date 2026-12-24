"""审计日志查询（06 篇第 2 节 / 07 篇第 5.3 节，权限 datahub:admin）。"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.core.audit import write_audit
from app.core.deps import CurrentUser, get_db, require_permission
from app.core.errors import ApiError
from app.core.response import ok
from app.models.rbac import AuditLog

router = APIRouter(prefix="/audit-logs", tags=["audit"])
_ADMIN = require_permission("datahub:admin")


def _local_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(ZoneInfo(settings.TZ)).isoformat()


@router.get("")
def list_audit_logs(
    action: str | None = None,
    target_type: str | None = None,
    target_key: str | None = None,
    actor: str | None = None,
    workspace: str | None = None,
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    admin: CurrentUser = Depends(_ADMIN),
    db: Session = Depends(get_db),
) -> dict:
    query = db.query(AuditLog)
    if workspace:
        query = query.filter(AuditLog.detail_json["workspace_code"].astext == workspace)
    if action:
        query = query.filter(AuditLog.action == action)
    if target_type:
        query = query.filter(AuditLog.target_type == target_type)
    if target_key:
        query = query.filter(AuditLog.target_key == target_key)
    if actor:
        query = query.filter(AuditLog.actor_name == actor)
    if from_:
        try:
            query = query.filter(AuditLog.created_at >= datetime.fromisoformat(from_))
        except ValueError as exc:
            raise ApiError(422, "VALIDATION_FAILED", "from 需为 ISO 时间") from exc
    if to:
        try:
            query = query.filter(AuditLog.created_at <= datetime.fromisoformat(to))
        except ValueError as exc:
            raise ApiError(422, "VALIDATION_FAILED", "to 需为 ISO 时间") from exc
    total = query.count()
    rows = (
        query.order_by(AuditLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    write_audit(
        db,
        "audit.query",
        actor_id=admin.id,
        actor_name=admin.username,
        target_type="audit_log",
        target_key=action or "",
        detail={"filters": {"action": action, "target_type": target_type, "target_key": target_key, "actor": actor}},
    )
    db.commit()
    items = [
        {
            "id": r.id,
            "actor_id": r.actor_id,
            "actor_name": r.actor_name,
            "action": r.action,
            "target_type": r.target_type,
            "target_key": r.target_key,
            "detail": r.detail_json or {},
            "ip": r.ip,
            "user_agent": r.user_agent,
            "trace_id": r.trace_id,
            "created_at": _local_iso(r.created_at),
        }
        for r in rows
    ]
    return ok({"items": items, "total": total, "page": page, "page_size": page_size})
