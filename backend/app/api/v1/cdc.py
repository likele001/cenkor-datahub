"""实时 CDC 链路状态与运维接口（P1-6）：前缀 /api/v1/cdc。

权限沿用采集域：查询 `datahub:source:read`，重置断点 `datahub:source:write`。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.v1.sources import _READ, _WRITE, _audit, _get_job_or_404
from app.cdc import state as cdc_state
from app.core import enterprise as enterprise_hooks
from app.core.deps import CurrentUser, get_db
from app.core.response import ok
from app.models.sync import DataSource, SyncJob

router = APIRouter(prefix="/cdc", tags=["cdc"])


def _summary(items: list[dict[str, Any]]) -> dict[str, int]:
    counts = {
        "total": len(items),
        "running": 0,
        "reconnecting": 0,
        "stopped": 0,
        "pending": 0,
        "error": 0,
        "healthy": 0,
    }
    for item in items:
        status = str((item.get("state") or {}).get("status") or "stopped")
        if status not in counts:
            counts[status] = 0
        counts[status] += 1
        if (item.get("state") or {}).get("healthy"):
            counts["healthy"] += 1
    return counts


@router.get("/streams")
def list_cdc_streams(
    source_key: str | None = Query(default=None),
    status: str | None = Query(default=None),
    user: CurrentUser = Depends(_READ),
    db: Session = Depends(get_db),
) -> dict:
    """列出所有 mode=cdc 的任务及其实时状态（含尚未启动的 pending/stopped）。"""
    query = db.query(SyncJob).filter(
        SyncJob.deleted_at.is_(None),
        SyncJob.mode == "cdc",
    )
    if source_key:
        source = (
            db.query(DataSource).filter(DataSource.key == source_key, DataSource.deleted_at.is_(None)).first()
        )
        if source is None:
            data: dict[str, Any] = {"items": [], "total": 0, "summary": _summary([])}
            return ok(data)
        query = query.filter(SyncJob.source_id == source.id)
    jobs = query.order_by(SyncJob.id).all()
    source_ids = {j.source_id for j in jobs}
    sources = (
        {s.id: s for s in db.query(DataSource).filter(DataSource.id.in_(source_ids)).all()}
        if source_ids
        else {}
    )
    job_ids = [j.id for j in jobs]
    states = (
        {
            s.job_id: s
            for s in db.query(cdc_state.CdcStreamState)
            .filter(cdc_state.CdcStreamState.job_id.in_(job_ids))
            .all()
        }
        if job_ids
        else {}
    )
    now = datetime.now(timezone.utc)
    items = [
        cdc_state.serialize_stream(job, sources.get(job.source_id), states.get(job.id), now=now)
        for job in jobs
    ]
    if status:
        items = [item for item in items if (item.get("state") or {}).get("status") == status]
    data = {"items": items, "total": len(items), "summary": _summary(items)}
    return ok(enterprise_hooks.filter_list(user, "sync_job", data))


@router.get("/streams/{job_key}")
def get_cdc_stream(
    job_key: str,
    user: CurrentUser = Depends(_READ),
    db: Session = Depends(get_db),
) -> dict:
    job = _get_job_or_404(db, job_key)
    enterprise_hooks.check_resource(user, "sync_job", job.key)
    if job.mode != "cdc":
        return ok({"key": job.key, "mode": job.mode, "is_cdc": False, "state": None})
    source = db.get(DataSource, job.source_id)
    state = cdc_state.get_state_row(db, job.id)
    data = cdc_state.serialize_stream(job, source, state)
    data["is_cdc"] = True
    return ok(data)


@router.post("/streams/{job_key}/reset-checkpoint")
def reset_cdc_checkpoint(
    job_key: str,
    request: Request,
    user: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    """清空断点并重置状态（仅允许在任务停用 / 未运行时操作，避免与监听线程竞态）。"""
    job = _get_job_or_404(db, job_key)
    enterprise_hooks.check_resource(user, "sync_job", job.key)
    if job.mode != "cdc":
        from app.core.errors import ApiError

        raise ApiError(422, "CDC_JOB_INVALID", f"任务 {job_key} 不是 mode=cdc")
    state = cdc_state.get_state_row(db, job.id)
    if job.enabled or (state is not None and state.status in cdc_state.ACTIVE_STATUSES):
        from app.core.errors import ApiError

        raise ApiError(409, "CDC_RUNNING", "任务处于启用/运行状态，请先停用并等待监听线程退出后再重置断点")
    cdc_state.clear_cursor(job.id, job.source_table)
    cdc_state.reset_state(job.id)
    _audit(db, "job.cdc.reset_checkpoint", request, user, "sync_job", job.key, {})
    db.refresh(job)
    source = db.get(DataSource, job.source_id)
    return ok(
        {
            "reset": True,
            "job_key": job.key,
            "stream": cdc_state.serialize_stream(job, source, cdc_state.get_state_row(db, job.id)),
        }
    )
