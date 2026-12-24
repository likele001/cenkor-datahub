"""审计写入：只插入，敏感值不落库（07 篇第 5.2 节）。"""
from __future__ import annotations

from contextvars import ContextVar
from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from app.models.rbac import AuditLog

_trace_var: ContextVar[str] = ContextVar("datahub_trace_id", default="")


def set_trace_id(value: str | None) -> None:
    """在请求中间件写入当前上下文 trace_id，供扩展/服务层审计复用。"""
    _trace_var.set(value or "")


def write_audit(
    db: Session,
    action: str,
    *,
    request: Request | None = None,
    actor_id: int | None = None,
    actor_name: str = "system",
    target_type: str = "",
    target_key: str = "",
    detail: dict[str, Any] | None = None,
) -> None:
    trace_id = _trace_var.get()
    ip = ""
    user_agent = ""
    if request is not None:
        trace_id = getattr(request.state, "trace_id", "") or trace_id
        ip = request.client.host if request.client else ""
        user_agent = (request.headers.get("user-agent") or "")[:255]
    merged_detail = dict(detail or {})
    try:
        from app.core.enterprise import get_workspace_code

        ws_code = (get_workspace_code() or "").strip()
        if ws_code:
            merged_detail.setdefault("workspace_code", ws_code)
    except Exception:  # noqa: BLE001 - 审计上下文注入失败不影响主流程
        pass
    db.add(
        AuditLog(
            actor_id=actor_id,
            actor_name=actor_name,
            action=action,
            target_type=target_type,
            target_key=target_key[:128],
            detail_json=merged_detail,
            ip=ip,
            user_agent=user_agent,
            trace_id=trace_id,
        )
    )
