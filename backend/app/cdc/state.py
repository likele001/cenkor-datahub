"""CDC 状态表与断点（sync_cursor）读写辅助（P1-6）。"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal
from app.models.cdc import CdcStreamState
from app.models.sync import DataSource, SyncCursor, SyncJob

TRANSPORT_BY_TYPE = {
    "mysql": "binlog",
    "postgres": "test_decoding",
    "kafka": "debezium",
}

ACTIVE_STATUSES = ("running", "reconnecting")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso_local(value: datetime | None) -> str | None:
    if value is None:
        return None
    tz = ZoneInfo(settings.TZ or "Asia/Shanghai")
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(tz).isoformat()


def transport_for(source_type: str) -> str:
    return TRANSPORT_BY_TYPE.get(source_type, source_type or "")


def ensure_state(db: Session, job: SyncJob, *, connector_type: str = "") -> CdcStreamState:
    row = db.query(CdcStreamState).filter(CdcStreamState.job_id == job.id).first()
    if row is None:
        row = CdcStreamState(
            job_id=job.id,
            job_key=job.key,
            connector_type=connector_type or "",
            transport=transport_for(connector_type),
            status="stopped",
            checkpoint={},
        )
        db.add(row)
        db.commit()
        db.refresh(row)
    elif connector_type and (row.connector_type != connector_type or row.job_key != job.key):
        row.connector_type = connector_type
        row.transport = transport_for(connector_type)
        row.job_key = job.key
        row.updated_at = _now()
        db.commit()
    return row


def update_state(job_id: int, **fields: Any) -> None:
    """短事务更新状态字段；不存在时自动创建（保证 job 删除后不报错）。"""
    db = SessionLocal()
    try:
        row = db.query(CdcStreamState).filter(CdcStreamState.job_id == job_id).first()
        if row is None:
            job = db.get(SyncJob, job_id)
            if job is None:
                return
            row = CdcStreamState(
                job_id=job_id,
                job_key=job.key,
                connector_type="",
                transport="",
                status="stopped",
                checkpoint={},
            )
            db.add(row)
            db.flush()
        allowed = {
            "job_key",
            "connector_type",
            "transport",
            "status",
            "checkpoint",
            "events_total",
            "events_applied",
            "deletes_applied",
            "last_event_at",
            "last_batch_at",
            "last_heartbeat_at",
            "lag_seconds",
            "reconnects",
            "last_error",
            "last_ads_refresh_at",
            "last_ads_refresh_ok",
            "last_ads_refresh_ms",
            "last_ads_refresh_error",
            "started_at",
        }
        for key, value in fields.items():
            if key in allowed:
                setattr(row, key, value)
        row.updated_at = _now()
        db.commit()
    except Exception:  # noqa: BLE001 - 状态写入失败不阻断数据链路
        db.rollback()
    finally:
        db.close()


def record_batch(
    job_id: int,
    *,
    total: int,
    applied: int,
    deletes: int,
    lag_seconds: int,
    checkpoint: dict[str, Any],
    event_at: datetime | None = None,
) -> None:
    """批次写入 ODS 成功后原子累加计数并推进状态（与 sync_cursor 提交分开，崩溃可重放）。"""
    db = SessionLocal()
    try:
        db.execute(
            text(
                "UPDATE cdc_stream_state SET "
                "events_total = events_total + :total, "
                "events_applied = events_applied + :applied, "
                "deletes_applied = deletes_applied + :deletes, "
                "checkpoint = CAST(:checkpoint AS jsonb), "
                "status = 'running', lag_seconds = :lag, "
                "last_event_at = :event_at, last_batch_at = now(), last_heartbeat_at = now(), "
                "last_error = '', updated_at = now() "
                "WHERE job_id = :job_id"
            ),
            {
                "total": int(total),
                "applied": int(applied),
                "deletes": int(deletes),
                "checkpoint": json.dumps(checkpoint or {}, ensure_ascii=False, default=str),
                "lag": max(0, int(lag_seconds)),
                "event_at": event_at or _now(),
                "job_id": job_id,
            },
        )
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
    finally:
        db.close()


def reset_state(job_id: int) -> None:
    update_state(
        job_id,
        status="stopped",
        checkpoint={},
        events_total=0,
        events_applied=0,
        deletes_applied=0,
        last_event_at=None,
        last_batch_at=None,
        last_heartbeat_at=None,
        lag_seconds=0,
        reconnects=0,
        last_error="",
        last_ads_refresh_at=None,
        last_ads_refresh_ok=False,
        last_ads_refresh_ms=0,
        last_ads_refresh_error="",
        started_at=None,
    )


def get_state_row(db: Session, job_id: int) -> CdcStreamState | None:
    return db.query(CdcStreamState).filter(CdcStreamState.job_id == job_id).first()


def serialize_stream(
    job: SyncJob,
    source: DataSource | None,
    state: CdcStreamState | None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or _now()
    stale = int(getattr(settings, "CDC_STREAM_STALE_SECONDS", 15) or 15)
    connector_type = (state.connector_type if state else "") or (
        source.source_type if source is not None else ""
    )
    if state is not None:
        status = state.status
        heartbeat_at = state.last_heartbeat_at
        checkpoint = state.checkpoint or {}
        events_total = int(state.events_total or 0)
        events_applied = int(state.events_applied or 0)
        deletes_applied = int(state.deletes_applied or 0)
        last_event_at = state.last_event_at
        last_batch_at = state.last_batch_at
        lag_seconds = int(state.lag_seconds or 0)
        reconnects = int(state.reconnects or 0)
        last_error = state.last_error or ""
        started_at = state.started_at
        updated_at = state.updated_at
        ads_at = state.last_ads_refresh_at
        ads_ok = bool(state.last_ads_refresh_ok)
        ads_ms = int(state.last_ads_refresh_ms or 0)
        ads_error = state.last_ads_refresh_error or ""
    else:
        status = "pending" if job.enabled else "stopped"
        heartbeat_at = None
        checkpoint = {}
        events_total = events_applied = deletes_applied = 0
        last_event_at = last_batch_at = started_at = updated_at = None
        lag_seconds = reconnects = 0
        last_error = ""
        ads_at = None
        ads_ok = False
        ads_ms = 0
        ads_error = ""

    heartbeat_age: float | None = None
    if heartbeat_at is not None:
        if heartbeat_at.tzinfo is None:
            heartbeat_at = heartbeat_at.replace(tzinfo=timezone.utc)
        heartbeat_age = max(0.0, (now - heartbeat_at).total_seconds())
    healthy = (
        status == "running"
        and job.enabled
        and (heartbeat_age is not None and heartbeat_age <= max(stale, 1))
    )
    return {
        "job_id": job.id,
        "key": job.key,
        "job_key": job.key,
        "name": job.name,
        "source_key": source.key if source is not None else "",
        "source_type": source.source_type if source is not None else "",
        "source_table": job.source_table,
        "target_schema": job.target_schema,
        "target_table": job.target_table,
        "target": f"{job.target_schema}.{job.target_table}",
        "batch_size": int(job.batch_size or 0),
        "enabled": bool(job.enabled),
        "transport": transport_for(connector_type),
        "connector_type": connector_type,
        "last_status": job.last_status,
        "last_run_at": _iso_local(job.last_run_at),
        "state": {
            "status": status,
            "healthy": healthy,
            "checkpoint": checkpoint,
            "has_checkpoint": bool(checkpoint),
            "events_total": events_total,
            "events_applied": events_applied,
            "deletes_applied": deletes_applied,
            "last_event_at": _iso_local(last_event_at),
            "last_batch_at": _iso_local(last_batch_at),
            "last_heartbeat_at": _iso_local(heartbeat_at),
            "heartbeat_age_seconds": round(heartbeat_age, 2) if heartbeat_age is not None else None,
            "lag_seconds": lag_seconds,
            "reconnects": reconnects,
            "last_error": last_error,
            "started_at": _iso_local(started_at),
            "updated_at": _iso_local(updated_at),
            "last_ads_refresh_at": _iso_local(ads_at),
            "last_ads_refresh_ok": ads_ok,
            "last_ads_refresh_ms": ads_ms,
            "last_ads_refresh_error": ads_error,
        },
    }


# ---------- 断点（复用 sync_cursor） ----------

def load_cursor(job_id: int, source_table: str) -> dict[str, Any]:
    db = SessionLocal()
    try:
        row = (
            db.query(SyncCursor)
            .filter(SyncCursor.job_id == job_id, SyncCursor.source_table == source_table)
            .first()
        )
        if row is None:
            return {"cursor_key": "cdc", "cursor_value": "", "meta_json": {}}
        return {
            "cursor_key": row.cursor_key,
            "cursor_value": row.cursor_value or "",
            "meta_json": row.meta_json or {},
        }
    finally:
        db.close()


def save_cursor(job_id: int, source_table: str, cursor: dict[str, Any]) -> None:
    db = SessionLocal()
    try:
        row = (
            db.query(SyncCursor)
            .filter(SyncCursor.job_id == job_id, SyncCursor.source_table == source_table)
            .first()
        )
        now = _now()
        value = str(cursor.get("cursor_value") or "")[:255]
        meta = cursor.get("meta_json") or {}
        if row is None:
            db.add(
                SyncCursor(
                    job_id=job_id,
                    source_table=source_table,
                    cursor_key=cursor.get("cursor_key") or "cdc",
                    cursor_value=value,
                    meta_json=meta,
                    updated_at=now,
                )
            )
        else:
            row.cursor_key = cursor.get("cursor_key") or row.cursor_key
            row.cursor_value = value
            row.meta_json = meta
            row.updated_at = now
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
    finally:
        db.close()


def clear_cursor(job_id: int, source_table: str) -> None:
    db = SessionLocal()
    try:
        (
            db.query(SyncCursor)
            .filter(SyncCursor.job_id == job_id, SyncCursor.source_table == source_table)
            .delete()
        )
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
    finally:
        db.close()
