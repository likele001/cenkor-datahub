"""数据源、连接与同步任务接口（06 篇第 4 节）。

读：datahub:source:read；写（建源/改源/删源、建连接、建任务、立即执行）：datahub:source:write。
凭据（secret）经 AES-GCM 加密存储，任何读接口都不回显明文。
"""
from __future__ import annotations

import json
import logging
import re
import threading
from datetime import date, datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.connector import registry
from app.connector.base import ConnectorError
from app.core import enterprise as enterprise_hooks
from app.core.audit import write_audit
from app.core.crypto import decrypt_json, encrypt_json
from app.core.deps import CurrentUser, get_db, require_permission
from app.core.errors import ApiError
from app.core.response import ok
from app.models.sync import DataConnection, DataSource, SyncJob, SyncJobDep, SyncRun
from app.worker.cron import next_fire, validate_cron
from app.worker.engine import run_backfill, run_sync_job
from app.worker.schedule import backfill_dates, has_dependency_cycle, parse_iso_date

logger = logging.getLogger("datahub.sources")

router = APIRouter(tags=["sources"])

_READ = require_permission("datahub:source:read")
_WRITE = require_permission("datahub:source:write")

_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,62}$")
_CONN_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_SOURCE_TABLE_RE = re.compile(r"^[A-Za-z0-9_.\-/]{1,128}$")
_TARGET_SCHEMAS = {"ods", "dwd", "dws", "ads"}
_SOURCE_STATUS = {"active", "paused"}
_CONN_ROLES = {"source", "staging", "sink"}

# 补数任务在进程内的占位（防止同一任务重复提交补数）
_BACKFILL_RUNNING: set[str] = set()
_BACKFILL_LOCK = threading.Lock()


# ── 请求模型 ─────────────────────────────────────────────────────────────────

class ConnectionIn(BaseModel):
    name: str = Field(default="default", max_length=64)
    config: dict[str, Any] = Field(default_factory=dict)
    secret: dict[str, Any] = Field(default_factory=dict)
    conn_role: str = "source"


class SourceCreate(BaseModel):
    key: str = Field(min_length=2, max_length=63)
    name: str = Field(min_length=1, max_length=128)
    source_type: str = Field(min_length=1, max_length=32)
    biz_domain: str = Field(default="general", max_length=32)
    description: str = Field(default="", max_length=500)
    max_concurrency: int = Field(default=1, ge=0, le=64)
    connection: ConnectionIn | None = None


class SourceUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=128)
    biz_domain: str | None = Field(default=None, max_length=32)
    description: str | None = Field(default=None, max_length=500)
    status: str | None = None
    max_concurrency: int | None = Field(default=None, ge=0, le=64)


class ConnectionUpdate(BaseModel):
    config: dict[str, Any] | None = None
    secret: dict[str, Any] | None = None
    conn_role: str | None = None


class TestIn(BaseModel):
    name: str | None = None


class JobCreate(BaseModel):
    key: str = Field(min_length=2, max_length=63)
    source_key: str = Field(min_length=1, max_length=64)
    connection_name: str = Field(default="default", max_length=64)
    name: str = Field(min_length=1, max_length=128)
    mode: str = Field(default="full", max_length=16)
    source_table: str = Field(min_length=1, max_length=128)
    target_schema: str = Field(default="ods", max_length=64)
    target_table: str = Field(min_length=1, max_length=128)
    field_mapping: dict[str, str] = Field(default_factory=dict)
    batch_size: int = Field(default=5000, ge=100, le=100000)
    schedule_cron: str = Field(default="0 2 * * *", max_length=64)
    enabled: bool = True
    max_retries: int = Field(default=3, ge=0, le=10)
    retry_backoff_sec: int = Field(default=5, ge=0, le=3600)
    timeout_sec: int = Field(default=3600, ge=0, le=86400)


class JobUpdate(BaseModel):
    connection_name: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, max_length=128)
    mode: str | None = Field(default=None, max_length=16)
    source_table: str | None = Field(default=None, max_length=128)
    target_schema: str | None = Field(default=None, max_length=64)
    target_table: str | None = Field(default=None, max_length=128)
    field_mapping: dict[str, str] | None = None
    batch_size: int | None = Field(default=None, ge=100, le=100000)
    schedule_cron: str | None = Field(default=None, max_length=64)
    enabled: bool | None = None
    max_retries: int | None = Field(default=None, ge=0, le=10)
    retry_backoff_sec: int | None = Field(default=None, ge=0, le=3600)
    timeout_sec: int | None = Field(default=None, ge=0, le=86400)


class DiscoverIn(BaseModel):
    source_table: str | None = Field(default=None, max_length=128)


class BackfillIn(BaseModel):
    start_date: str = Field(min_length=10, max_length=10)
    end_date: str = Field(min_length=10, max_length=10)
    skip_existing: bool = False
    continue_on_error: bool = False


class DepsIn(BaseModel):
    depends_on: list[str] = Field(default_factory=list)


class BatchTestIn(BaseModel):
    keys: list[str] = Field(default_factory=list)


class SourceDiscoverIn(BaseModel):
    table: str | None = Field(default=None, max_length=128)
    connection_name: str | None = Field(default=None, max_length=64)


# ── 序列化与工具 ─────────────────────────────────────────────────────────────

def _local_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(ZoneInfo(settings.TZ)).isoformat()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _validate_key(key: str, label: str = "key") -> None:
    if not _KEY_RE.match(key or ""):
        raise ApiError(
            400,
            "VALIDATION_FAILED",
            f"{label} 须以小写字母开头，仅含小写字母/数字/下划线，长度 2-63：{key}",
        )


def _validate_ident(value: str, label: str) -> None:
    if not _IDENT_RE.match(value or ""):
        raise ApiError(400, "VALIDATION_FAILED", f"{label} 仅允许字母/数字/下划线且不能以数字开头：{value}")


def _validate_job_fields(
    *,
    mode: str,
    source_type: str,
    source_table: str,
    target_schema: str,
    target_table: str,
    batch_size: int,
    schedule_cron: str,
    max_retries: int = 3,
    retry_backoff_sec: int = 5,
    timeout_sec: int = 3600,
) -> None:
    try:
        cls = registry.get(source_type)
    except ConnectorError as exc:
        raise ApiError(400, "VALIDATION_FAILED", exc.message) from exc
    if mode not in cls.supported_modes:
        raise ApiError(
            400,
            "VALIDATION_FAILED",
            f"{source_type} 不支持模式 {mode}（支持：{', '.join(cls.supported_modes)}）",
        )
    if not _SOURCE_TABLE_RE.match(source_table or ""):
        raise ApiError(400, "VALIDATION_FAILED", f"源表名非法：{source_table}")
    if target_schema not in _TARGET_SCHEMAS and not _IDENT_RE.match(target_schema or ""):
        raise ApiError(400, "VALIDATION_FAILED", f"目标 schema 非法：{target_schema}")
    _validate_ident(target_table, "目标表名")
    if not (100 <= int(batch_size) <= 100000):
        raise ApiError(400, "VALIDATION_FAILED", "batch_size 需在 100-100000 之间")
    cron_err = validate_cron(schedule_cron)
    if cron_err:
        raise ApiError(400, "VALIDATION_FAILED", cron_err)
    if not (0 <= int(max_retries) <= 10):
        raise ApiError(400, "VALIDATION_FAILED", "max_retries 需在 0-10 之间")
    if not (0 <= int(retry_backoff_sec) <= 3600):
        raise ApiError(400, "VALIDATION_FAILED", "retry_backoff_sec 需在 0-3600 之间")
    if not (0 <= int(timeout_sec) <= 86400):
        raise ApiError(400, "VALIDATION_FAILED", "timeout_sec 需在 0-86400 之间（0 表示不限制）")


def _serialize_source(row: DataSource, jobs: int = 0) -> dict:
    return {
        "key": row.key,
        "name": row.name,
        "source_type": row.source_type,
        "biz_domain": row.biz_domain,
        "description": row.description,
        "status": row.status,
        "max_concurrency": int(getattr(row, "max_concurrency", 1) or 0),
        "job_count": jobs,
        "created_at": _local_iso(row.created_at),
        "updated_at": _local_iso(row.updated_at),
    }


def _serialize_connection(row: DataConnection) -> dict:
    """凭据只返回是否已配置，永不回显明文（07 篇脱敏约定）。"""
    return {
        "name": row.name,
        "config": row.config_json or {},
        "has_secret": bool(row.secret_json_enc),
        "conn_role": row.conn_role,
        "status": row.status,
        "last_tested_at": _local_iso(row.last_tested_at),
        "test_result": row.test_result or {},
    }


def _serialize_job(
    row: SyncJob,
    *,
    source: DataSource | None = None,
    next_run_at: str | None = None,
    last_duration_ms: int | None = None,
    connection_name: str | None = None,
    depends_on: list[str] | None = None,
) -> dict:
    return {
        "key": row.key,
        "name": row.name,
        "mode": row.mode,
        "source_table": row.source_table,
        "target_schema": row.target_schema,
        "target_table": row.target_table,
        "batch_size": row.batch_size,
        "schedule_cron": row.schedule_cron,
        "enabled": row.enabled,
        "max_retries": int(getattr(row, "max_retries", 3) or 0),
        "retry_backoff_sec": int(getattr(row, "retry_backoff_sec", 5) or 0),
        "timeout_sec": int(getattr(row, "timeout_sec", 3600) or 0),
        "depends_on": list(depends_on or []),
        "last_run_at": _local_iso(row.last_run_at),
        "last_status": row.last_status,
        "source_key": source.key if source else None,
        "source_name": source.name if source else None,
        "connection_name": connection_name,
        "next_run_at": next_run_at,
        "last_duration_ms": last_duration_ms,
    }


def _serialize_run(row: SyncRun, job: SyncJob | None = None, source: DataSource | None = None) -> dict:
    duration_ms = None
    if row.finished_at is not None and row.started_at is not None:
        duration_ms = max(int((row.finished_at - row.started_at).total_seconds() * 1000), 0)
    biz_date = getattr(row, "biz_date", None)
    return {
        "id": row.id,
        "trigger_type": row.trigger_type,
        "status": row.status,
        "started_at": _local_iso(row.started_at),
        "finished_at": _local_iso(row.finished_at),
        "rows_read": row.rows_read,
        "rows_written": row.rows_written,
        "error_msg": row.error_msg,
        "trace_id": row.trace_id,
        "biz_date": biz_date.isoformat() if biz_date is not None else None,
        "detail": getattr(row, "detail_json", None) or {},
        "duration_ms": duration_ms,
        "job_key": job.key if job else None,
        "job_name": job.name if job else None,
        "source_key": source.key if source else None,
        "source_name": source.name if source else None,
    }


def _get_source_or_404(db: Session, key: str) -> DataSource:
    row = (
        db.query(DataSource)
        .filter(DataSource.key == key, DataSource.deleted_at.is_(None))
        .first()
    )
    if row is None:
        raise ApiError(404, "NOT_FOUND", f"数据源不存在：{key}")
    return row


def _get_job_or_404(db: Session, key: str) -> SyncJob:
    row = db.query(SyncJob).filter(SyncJob.key == key, SyncJob.deleted_at.is_(None)).first()
    if row is None:
        raise ApiError(404, "NOT_FOUND", f"同步任务不存在：{key}")
    return row


def _get_connection_or_404(db: Session, source: DataSource, name: str) -> DataConnection:
    row = (
        db.query(DataConnection)
        .filter(DataConnection.source_id == source.id, DataConnection.name == name)
        .first()
    )
    if row is None:
        raise ApiError(404, "NOT_FOUND", f"连接不存在：{name}")
    return row


def _last_runs(db: Session, job_ids: list[int]) -> dict[int, SyncRun]:
    """每个任务最近一条运行记录（用于耗时展示）。"""
    if not job_ids:
        return {}
    rows = (
        db.query(SyncRun)
        .filter(SyncRun.job_id.in_(job_ids))
        .order_by(SyncRun.job_id, SyncRun.id.desc())
        .all()
    )
    latest: dict[int, SyncRun] = {}
    for row in rows:
        if row.job_id not in latest:
            latest[row.job_id] = row
    return latest


def _job_extras(db: Session, jobs: list[SyncJob]) -> tuple[dict[int, DataSource], dict[int, SyncRun]]:
    source_ids = sorted({j.source_id for j in jobs})
    sources = (
        {s.id: s for s in db.query(DataSource).filter(DataSource.id.in_(source_ids)).all()}
        if source_ids
        else {}
    )
    latest = _last_runs(db, [j.id for j in jobs])
    return sources, latest


def _job_next_run(job: SyncJob) -> str | None:
    if not job.enabled:
        return None
    local_now = datetime.now(ZoneInfo(settings.TZ))
    nxt = next_fire(job.schedule_cron, local_now)
    return _local_iso(nxt) if nxt else None


def _job_duration(latest: SyncRun | None) -> int | None:
    if latest is None or latest.finished_at is None or latest.started_at is None:
        return None
    return max(int((latest.finished_at - latest.started_at).total_seconds() * 1000), 0)


def _job_deps_map(db: Session, jobs: list[SyncJob]) -> dict[int, list[str]]:
    job_ids = [j.id for j in jobs]
    if not job_ids:
        return {}
    rows = (
        db.query(SyncJobDep.job_id, SyncJob.key)
        .join(SyncJob, SyncJob.id == SyncJobDep.depends_on_job_id)
        .filter(SyncJobDep.job_id.in_(job_ids))
        .order_by(SyncJobDep.job_id, SyncJob.id)
        .all()
    )
    mapping: dict[int, list[str]] = {}
    for job_id, upstream_key in rows:
        mapping.setdefault(int(job_id), []).append(upstream_key)
    return mapping


def _serialize_jobs(db: Session, jobs: list[SyncJob]) -> list[dict]:
    sources, latest = _job_extras(db, jobs)
    conn_ids = sorted({j.connection_id for j in jobs})
    conn_names = (
        {c.id: c.name for c in db.query(DataConnection).filter(DataConnection.id.in_(conn_ids)).all()}
        if conn_ids
        else {}
    )
    deps_map = _job_deps_map(db, jobs)
    return [
        _serialize_job(
            j,
            source=sources.get(j.source_id),
            next_run_at=_job_next_run(j),
            last_duration_ms=_job_duration(latest.get(j.id)),
            connection_name=conn_names.get(j.connection_id),
            depends_on=deps_map.get(j.id, []),
        )
        for j in jobs
    ]


def _audit(
    db: Session,
    action: str,
    request: Request,
    admin: CurrentUser,
    target_type: str,
    target_key: str,
    detail: dict[str, Any] | None = None,
) -> None:
    write_audit(
        db,
        action,
        request=request,
        actor_id=admin.id,
        actor_name=admin.username,
        target_type=target_type,
        target_key=target_key,
        detail=detail or {},
    )
    db.commit()


# ── 数据源 ───────────────────────────────────────────────────────────────────

@router.get("/sources/connectors")
def list_connectors(_: CurrentUser = Depends(_READ)) -> dict:
    return ok({"items": list(registry.list_all().values())})


def _run_connection_tests(source: DataSource, conns: list[DataConnection]) -> list[dict[str, Any]]:
    """逐个连接做连通性测试并回写状态（test_source / test-batch 共用）。"""
    try:
        cls = registry.get(source.source_type)
    except ConnectorError as exc:
        raise ApiError(400, "VALIDATION_FAILED", exc.message) from exc
    results: list[dict[str, Any]] = []
    for conn in conns:
        item: dict[str, Any] = {"connection": conn.name, "ok": False}
        connector = None
        try:
            secret = decrypt_json(conn.secret_json_enc or "")
            connector = cls(conn.config_json or {}, secret)
            res = connector.test_connection()
            item.update({"ok": bool(res.get("ok", True)), **res})
        except ConnectorError as exc:
            item.update({"code": exc.code, "message": exc.message})
        except Exception as exc:  # noqa: BLE001
            item.update({"code": "E_UNKNOWN", "message": f"{type(exc).__name__}: {exc}"})
        finally:
            if connector is not None:
                try:
                    connector.close()
                except Exception:  # noqa: BLE001
                    pass
        conn.status = "ok" if item["ok"] else "failed"
        conn.last_tested_at = _now()
        conn.test_result = {
            "ok": item["ok"],
            "message": item.get("message", ""),
            "latency_ms": item.get("latency_ms"),
            "server_version": item.get("server_version", ""),
            "code": item.get("code", ""),
        }
        results.append(item)
    return results


@router.post("/sources/test-batch")
def test_sources_batch(
    payload: BatchTestIn | None = None,
    request: Request = None,  # type: ignore[assignment]
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    """批量连通性测试：不传 keys 表示全部数据源。"""
    query = db.query(DataSource).filter(DataSource.deleted_at.is_(None))
    if payload is not None and payload.keys:
        query = query.filter(DataSource.key.in_(payload.keys))
    sources = query.order_by(DataSource.id).all()
    items: list[dict[str, Any]] = []
    for source in sources:
        conns = (
            db.query(DataConnection)
            .filter(DataConnection.source_id == source.id)
            .order_by(DataConnection.id)
            .all()
        )
        base = {
            "source_key": source.key,
            "source_name": source.name,
            "source_type": source.source_type,
        }
        if not conns:
            items.append({**base, "ok": False, "code": "E_NO_CONNECTION", "message": "未配置连接", "results": []})
            continue
        try:
            results = _run_connection_tests(source, conns)
        except ApiError as exc:
            items.append({**base, "ok": False, "code": exc.code, "message": exc.message, "results": []})
            continue
        items.append({**base, "ok": all(item["ok"] for item in results), "results": results})
    db.commit()
    ok_count = sum(1 for item in items if item["ok"])
    if request is not None:
        _audit(
            db,
            "source.test_batch",
            request,
            admin,
            "source",
            ",".join(i["source_key"] for i in items)[:200],
            {"total": len(items), "ok": ok_count},
        )
    return ok({"total": len(items), "ok_count": ok_count, "failed_count": len(items) - ok_count, "items": items})


@router.post("/sources/{key}/discover")
def discover_source(
    key: str,
    payload: SourceDiscoverIn | None = None,
    _: CurrentUser = Depends(_READ),
    db: Session = Depends(get_db),
) -> dict:
    """令牌级探测：列出源的表/对象/topic 或指定表的列（任务向导用，无需先建任务）。"""
    source = _get_source_or_404(db, key)
    query = db.query(DataConnection).filter(DataConnection.source_id == source.id)
    conn_name = payload.connection_name if payload else None
    if conn_name:
        query = query.filter(DataConnection.name == conn_name)
    conn = query.order_by(DataConnection.id).first()
    if conn is None:
        raise ApiError(400, "VALIDATION_FAILED", f"数据源 {key} 未配置连接")
    table = (payload.table.strip() if payload and payload.table else "") or None
    connector = None
    try:
        cls = registry.get(source.source_type)
        connector = cls(conn.config_json or {}, decrypt_json(conn.secret_json_enc or ""))
        if table is None:
            specs = connector.discover_schema(None)
            return ok({"table": None, "tables": [s.name for s in specs], "columns": []})
        specs = connector.discover_schema(table)
    except ConnectorError as exc:
        raise ApiError(400, "DISCOVER_FAILED", f"{exc.code}: {exc.message}") from exc
    except Exception as exc:  # noqa: BLE001
        raise ApiError(400, "DISCOVER_FAILED", f"{type(exc).__name__}: {exc}") from exc
    finally:
        if connector is not None:
            try:
                connector.close()
            except Exception:  # noqa: BLE001
                pass
    return ok(
        {
            "table": table,
            "tables": [],
            "columns": [
                {
                    "name": c.name,
                    "source_type": c.source_type,
                    "target_type": c.target_type,
                    "nullable": c.nullable,
                    "is_cursor": c.is_cursor,
                }
                for c in specs
            ],
        }
    )


@router.get("/sources")
def list_sources(
    domain: str | None = Query(default=None),
    type: str | None = Query(default=None),  # noqa: A002 - 契约字段名
    status: str | None = Query(default=None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    _: CurrentUser = Depends(_READ),
    db: Session = Depends(get_db),
) -> dict:
    query = db.query(DataSource).filter(DataSource.deleted_at.is_(None))
    if domain:
        query = query.filter(DataSource.biz_domain == domain)
    if type:
        query = query.filter(DataSource.source_type == type)
    if status:
        query = query.filter(DataSource.status == status)
    total = query.count()
    rows = query.order_by(DataSource.id).offset((page - 1) * page_size).limit(page_size).all()

    job_counts = dict(
        db.query(SyncJob.source_id, func.count(SyncJob.id))
        .filter(SyncJob.deleted_at.is_(None))
        .group_by(SyncJob.source_id)
        .all()
    )
    data = {
        "items": [_serialize_source(r, int(job_counts.get(r.id, 0))) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }
    return ok(enterprise_hooks.filter_list(_, "source", data))


@router.post("/sources")
def create_source(
    payload: SourceCreate,
    request: Request,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    key = payload.key.strip()
    _validate_key(key, "数据源 key")
    try:
        registry.get(payload.source_type)
    except ConnectorError as exc:
        raise ApiError(400, "VALIDATION_FAILED", exc.message) from exc
    exists = (
        db.query(DataSource)
        .filter(DataSource.key == key, DataSource.deleted_at.is_(None))
        .first()
    )
    if exists is not None:
        raise ApiError(409, "CONFLICT", f"数据源 key 已存在：{key}")

    row = DataSource(
        key=key,
        name=payload.name.strip(),
        source_type=payload.source_type,
        biz_domain=(payload.biz_domain or "general").strip() or "general",
        description=(payload.description or "").strip(),
        status="active",
        max_concurrency=int(payload.max_concurrency),
        owner_id=admin.id,
        created_by=admin.id,
    )
    db.add(row)
    db.flush()

    if payload.connection is not None:
        conn = payload.connection
        name = (conn.name or "default").strip() or "default"
        if not _CONN_NAME_RE.match(name):
            raise ApiError(400, "VALIDATION_FAILED", f"连接名非法：{name}")
        if conn.conn_role not in _CONN_ROLES:
            raise ApiError(400, "VALIDATION_FAILED", f"conn_role 非法：{conn.conn_role}")
        db.add(
            DataConnection(
                source_id=row.id,
                name=name,
                config_json=conn.config or {},
                secret_json_enc=encrypt_json(conn.secret or {}),
                conn_role=conn.conn_role,
            )
        )
    db.commit()
    db.refresh(row)
    _audit(db, "source.create", request, admin, "source", row.key, {"source_type": row.source_type})
    enterprise_hooks.assign_resource(admin, "source", row.key)
    return ok({**_serialize_source(row, 0), "connections": []})


@router.get("/sources/{key}")
def get_source(
    key: str,
    _: CurrentUser = Depends(_READ),
    db: Session = Depends(get_db),
) -> dict:
    row = _get_source_or_404(db, key)
    enterprise_hooks.check_resource(_, "source", row.key)
    connections = db.query(DataConnection).filter(DataConnection.source_id == row.id).order_by(DataConnection.id).all()
    jobs = (
        db.query(SyncJob)
        .filter(SyncJob.source_id == row.id, SyncJob.deleted_at.is_(None))
        .order_by(SyncJob.id)
        .all()
    )
    return ok(
        {
            **_serialize_source(row, len(jobs)),
            "connections": [_serialize_connection(c) for c in connections],
            "jobs": _serialize_jobs(db, jobs),
        }
    )


@router.put("/sources/{key}")
def update_source(
    key: str,
    payload: SourceUpdate,
    request: Request,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    row = _get_source_or_404(db, key)
    enterprise_hooks.check_resource(admin, "source", row.key)
    if payload.name is not None:
        if not payload.name.strip():
            raise ApiError(400, "VALIDATION_FAILED", "名称不能为空")
        row.name = payload.name.strip()
    if payload.biz_domain is not None:
        row.biz_domain = payload.biz_domain.strip() or "general"
    if payload.description is not None:
        row.description = payload.description.strip()
    if payload.status is not None:
        if payload.status not in _SOURCE_STATUS:
            raise ApiError(400, "VALIDATION_FAILED", f"状态非法：{payload.status}（可选 active/paused）")
        row.status = payload.status
    if payload.max_concurrency is not None:
        row.max_concurrency = int(payload.max_concurrency)
    row.updated_at = _now()
    db.commit()
    _audit(db, "source.update", request, admin, "source", row.key, {"fields": list(payload.model_dump(exclude_none=True))})
    return ok(_serialize_source(row, 0))


@router.delete("/sources/{key}")
def delete_source(
    key: str,
    request: Request,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    row = _get_source_or_404(db, key)
    enterprise_hooks.check_resource(admin, "source", row.key)
    job_count = (
        db.query(func.count(SyncJob.id))
        .filter(SyncJob.source_id == row.id, SyncJob.deleted_at.is_(None))
        .scalar()
        or 0
    )
    if job_count:
        raise ApiError(409, "CONFLICT", f"该数据源下仍有 {job_count} 个同步任务，请先删除任务后再删除数据源")
    row.deleted_at = _now()
    row.updated_at = _now()
    db.commit()
    _audit(db, "source.delete", request, admin, "source", row.key, {})
    return ok({"deleted": True, "key": row.key})


@router.post("/sources/{key}/test")
def test_source(
    key: str,
    request: Request,
    payload: TestIn | None = None,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    source = _get_source_or_404(db, key)
    enterprise_hooks.check_resource(admin, "source", source.key)
    query = db.query(DataConnection).filter(DataConnection.source_id == source.id)
    if payload is not None and payload.name:
        query = query.filter(DataConnection.name == payload.name)
    conns = query.order_by(DataConnection.id).all()
    if not conns:
        raise ApiError(404, "NOT_FOUND", f"数据源 {key} 没有可测试的连接")

    results = _run_connection_tests(source, conns)
    db.commit()
    _audit(db, "source.test", request, admin, "source", source.key, {"ok": all(r["ok"] for r in results)})
    return ok({"ok": all(r["ok"] for r in results), "results": results})


# ── 连接 ─────────────────────────────────────────────────────────────────────

@router.get("/sources/{key}/connections")
def list_connections(
    key: str,
    _: CurrentUser = Depends(_READ),
    db: Session = Depends(get_db),
) -> dict:
    source = _get_source_or_404(db, key)
    enterprise_hooks.check_resource(_, "source", source.key)
    rows = (
        db.query(DataConnection)
        .filter(DataConnection.source_id == source.id)
        .order_by(DataConnection.id)
        .all()
    )
    return ok({"items": [_serialize_connection(c) for c in rows]})


@router.post("/sources/{key}/connections")
def create_connection(
    key: str,
    payload: ConnectionIn,
    request: Request,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    source = _get_source_or_404(db, key)
    enterprise_hooks.check_resource(admin, "source", source.key)
    name = (payload.name or "default").strip() or "default"
    if not _CONN_NAME_RE.match(name):
        raise ApiError(400, "VALIDATION_FAILED", f"连接名仅允许字母/数字/下划线/短横线：{name}")
    if payload.conn_role not in _CONN_ROLES:
        raise ApiError(400, "VALIDATION_FAILED", f"conn_role 非法：{payload.conn_role}")
    exists = (
        db.query(DataConnection)
        .filter(DataConnection.source_id == source.id, DataConnection.name == name)
        .first()
    )
    if exists is not None:
        raise ApiError(409, "CONFLICT", f"连接名已存在：{name}")
    row = DataConnection(
        source_id=source.id,
        name=name,
        config_json=payload.config or {},
        secret_json_enc=encrypt_json(payload.secret or {}),
        conn_role=payload.conn_role,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    _audit(db, "connection.create", request, admin, "connection", f"{source.key}/{name}", {})
    return ok(_serialize_connection(row))


@router.put("/sources/{key}/connections/{name}")
def update_connection(
    key: str,
    name: str,
    payload: ConnectionUpdate,
    request: Request,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    source = _get_source_or_404(db, key)
    enterprise_hooks.check_resource(admin, "source", source.key)
    row = _get_connection_or_404(db, source, name)
    changed = False
    if payload.config is not None:
        row.config_json = payload.config
        changed = True
    if payload.secret:  # 空对象/未传 = 保持不变（不覆盖已有凭据）
        row.secret_json_enc = encrypt_json(payload.secret)
        changed = True
    if payload.conn_role is not None:
        if payload.conn_role not in _CONN_ROLES:
            raise ApiError(400, "VALIDATION_FAILED", f"conn_role 非法：{payload.conn_role}")
        row.conn_role = payload.conn_role
        changed = True
    if changed:
        row.status = "unknown"
        row.test_result = {}
        row.updated_at = _now()
    db.commit()
    _audit(db, "connection.update", request, admin, "connection", f"{source.key}/{name}", {})
    return ok(_serialize_connection(row))


@router.delete("/sources/{key}/connections/{name}")
def delete_connection(
    key: str,
    name: str,
    request: Request,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    source = _get_source_or_404(db, key)
    enterprise_hooks.check_resource(admin, "source", source.key)
    row = _get_connection_or_404(db, source, name)
    used = (
        db.query(func.count(SyncJob.id))
        .filter(
            SyncJob.connection_id == row.id,
            SyncJob.deleted_at.is_(None),
        )
        .scalar()
        or 0
    )
    if used:
        raise ApiError(409, "CONFLICT", f"该连接仍被 {used} 个同步任务使用，请先调整或删除任务")
    db.delete(row)
    db.commit()
    _audit(db, "connection.delete", request, admin, "connection", f"{source.key}/{name}", {})
    return ok({"deleted": True, "name": name})


# ── 同步任务 ─────────────────────────────────────────────────────────────────

@router.get("/sync-jobs")
def list_sync_jobs(
    source_key: str | None = Query(default=None),
    status: str | None = Query(default=None),
    enabled: bool | None = Query(default=None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    _: CurrentUser = Depends(_READ),
    db: Session = Depends(get_db),
) -> dict:
    query = db.query(SyncJob).filter(SyncJob.deleted_at.is_(None))
    if source_key:
        source = _get_source_or_404(db, source_key)
        query = query.filter(SyncJob.source_id == source.id)
    if status:
        query = query.filter(SyncJob.last_status == status)
    if enabled is not None:
        query = query.filter(SyncJob.enabled.is_(enabled))
    total = query.count()
    rows = query.order_by(SyncJob.id).offset((page - 1) * page_size).limit(page_size).all()
    data = {
        "items": _serialize_jobs(db, rows),
        "total": total,
        "page": page,
        "page_size": page_size,
    }
    return ok(enterprise_hooks.filter_list(_, "sync_job", data))


@router.post("/sync-jobs")
def create_sync_job(
    payload: JobCreate,
    request: Request,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    key = payload.key.strip()
    _validate_key(key, "任务 key")
    enterprise_hooks.check_quota(admin, "sync_job")
    source = _get_source_or_404(db, payload.source_key)
    conn_name = (payload.connection_name or "default").strip() or "default"
    conn = _get_connection_or_404(db, source, conn_name)
    exists = db.query(SyncJob).filter(SyncJob.key == key, SyncJob.deleted_at.is_(None)).first()
    if exists is not None:
        raise ApiError(409, "CONFLICT", f"同步任务 key 已存在：{key}")
    _validate_job_fields(
        mode=payload.mode,
        source_type=source.source_type,
        source_table=payload.source_table.strip(),
        target_schema=payload.target_schema.strip(),
        target_table=payload.target_table.strip(),
        batch_size=payload.batch_size,
        schedule_cron=payload.schedule_cron.strip(),
        max_retries=payload.max_retries,
        retry_backoff_sec=payload.retry_backoff_sec,
        timeout_sec=payload.timeout_sec,
    )
    row = SyncJob(
        key=key,
        source_id=source.id,
        connection_id=conn.id,
        name=payload.name.strip(),
        mode=payload.mode,
        source_table=payload.source_table.strip(),
        target_schema=payload.target_schema.strip(),
        target_table=payload.target_table.strip(),
        field_mapping=payload.field_mapping or {},
        batch_size=payload.batch_size,
        schedule_cron=payload.schedule_cron.strip(),
        enabled=payload.enabled,
        max_retries=int(payload.max_retries),
        retry_backoff_sec=int(payload.retry_backoff_sec),
        timeout_sec=int(payload.timeout_sec),
        created_by=admin.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    _audit(db, "job.create", request, admin, "sync_job", row.key, {"source": source.key, "mode": row.mode})
    enterprise_hooks.assign_resource(admin, "sync_job", row.key)
    return ok(_serialize_jobs(db, [row])[0])


@router.put("/sync-jobs/{key}")
def update_sync_job(
    key: str,
    payload: JobUpdate,
    request: Request,
    confirm: bool = Query(default=False),
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    row = _get_job_or_404(db, key)
    enterprise_hooks.check_resource(admin, "sync_job", row.key)
    source = db.get(DataSource, row.source_id)
    if source is None:
        raise ApiError(404, "NOT_FOUND", "数据源不存在")

    new_mode = payload.mode if payload.mode is not None else row.mode
    new_source_table = payload.source_table.strip() if payload.source_table is not None else row.source_table
    new_target_schema = payload.target_schema.strip() if payload.target_schema is not None else row.target_schema
    new_target_table = payload.target_table.strip() if payload.target_table is not None else row.target_table
    new_batch = payload.batch_size if payload.batch_size is not None else row.batch_size
    new_cron = payload.schedule_cron.strip() if payload.schedule_cron is not None else row.schedule_cron
    new_max_retries = payload.max_retries if payload.max_retries is not None else int(row.max_retries or 0)
    new_backoff = (
        payload.retry_backoff_sec if payload.retry_backoff_sec is not None else int(row.retry_backoff_sec or 0)
    )
    new_timeout = payload.timeout_sec if payload.timeout_sec is not None else int(row.timeout_sec or 0)
    _validate_job_fields(
        mode=new_mode,
        source_type=source.source_type,
        source_table=new_source_table,
        target_schema=new_target_schema,
        target_table=new_target_table,
        batch_size=new_batch,
        schedule_cron=new_cron,
        max_retries=new_max_retries,
        retry_backoff_sec=new_backoff,
        timeout_sec=new_timeout,
    )
    target_changed = (new_target_schema, new_target_table) != (row.target_schema, row.target_table)
    if target_changed and not confirm:
        raise ApiError(
            409,
            "TARGET_CHANGED",
            "修改目标 schema/表会导致按新结构重建 ODS 表；确认请携带 confirm=true 重新提交",
            {"old_target": f"{row.target_schema}.{row.target_table}", "new_target": f"{new_target_schema}.{new_target_table}"},
        )
    if payload.connection_name is not None:
        conn = _get_connection_or_404(db, source, payload.connection_name.strip() or "default")
        row.connection_id = conn.id
    if payload.name is not None:
        if not payload.name.strip():
            raise ApiError(400, "VALIDATION_FAILED", "任务名称不能为空")
        row.name = payload.name.strip()
    if payload.field_mapping is not None:
        row.field_mapping = payload.field_mapping
    if payload.enabled is not None:
        row.enabled = payload.enabled
    row.mode = new_mode
    row.source_table = new_source_table
    row.target_schema = new_target_schema
    row.target_table = new_target_table
    row.batch_size = new_batch
    row.schedule_cron = new_cron
    row.max_retries = int(new_max_retries)
    row.retry_backoff_sec = int(new_backoff)
    row.timeout_sec = int(new_timeout)
    row.updated_at = _now()
    db.commit()
    db.refresh(row)
    _audit(
        db,
        "job.update",
        request,
        admin,
        "sync_job",
        row.key,
        {"fields": list(payload.model_dump(exclude_none=True)), "target_changed": target_changed},
    )
    return ok(_serialize_jobs(db, [row])[0])


@router.delete("/sync-jobs/{key}")
def delete_sync_job(
    key: str,
    request: Request,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    row = _get_job_or_404(db, key)
    enterprise_hooks.check_resource(admin, "sync_job", row.key)
    running = (
        db.query(SyncRun)
        .filter(SyncRun.job_id == row.id, SyncRun.status == "running")
        .first()
    )
    if running is not None:
        raise ApiError(409, "JOB_RUNNING", f"任务正在运行（run_id={running.id}），请等待结束后再删除")
    row.deleted_at = _now()
    row.updated_at = _now()
    db.commit()
    _audit(db, "job.delete", request, admin, "sync_job", row.key, {})
    return ok({"deleted": True, "key": row.key})


def _run_job_background(job_key: str) -> None:
    try:
        result = run_sync_job(job_key, trigger_type="manual")
        logger.info("[api] 手动任务 %s 完成 result=%s", job_key, result.to_dict())
    except Exception as exc:  # noqa: BLE001
        logger.exception("[api] 手动任务 %s 执行异常: %s", job_key, exc)


@router.post("/sync-jobs/{key}/run")
def run_sync_job_now(
    key: str,
    request: Request,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    job = _get_job_or_404(db, key)
    enterprise_hooks.check_resource(admin, "sync_job", job.key)
    running = (
        db.query(SyncRun)
        .filter(SyncRun.job_id == job.id, SyncRun.status == "running")
        .first()
    )
    if running is not None:
        raise ApiError(409, "JOB_RUNNING", f"任务正在运行（run_id={running.id}），请稍后再试")
    threading.Thread(
        target=_run_job_background,
        args=(job.key,),
        daemon=True,
        name=f"sync-run-{job.key}",
    ).start()
    _audit(db, "job.run", request, admin, "sync_job", job.key, {"trigger_type": "manual"})
    return ok(
        {
            "submitted": True,
            "job_key": job.key,
            "message": "已提交后台执行，请稍后刷新运行历史查看结果",
        }
    )


def _run_backfill_background(
    job_key: str,
    start,
    end,
    skip_existing: bool,
    continue_on_error: bool,
) -> None:
    try:
        summary = run_backfill(
            job_key,
            start,
            end,
            skip_existing=skip_existing,
            continue_on_error=continue_on_error,
        )
        logger.info(
            "[api] 补数任务 %s 完成 days=%s stopped_early=%s",
            job_key,
            summary.get("days"),
            summary.get("stopped_early"),
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("[api] 补数任务 %s 执行异常: %s", job_key, exc)
    finally:
        with _BACKFILL_LOCK:
            _BACKFILL_RUNNING.discard(job_key)


@router.post("/sync-jobs/{key}/backfill")
def backfill_sync_job(
    key: str,
    payload: BackfillIn,
    request: Request,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    job = _get_job_or_404(db, key)
    enterprise_hooks.check_resource(admin, "sync_job", job.key)
    start = parse_iso_date(payload.start_date)
    end = parse_iso_date(payload.end_date)
    if start is None or end is None:
        raise ApiError(400, "VALIDATION_FAILED", "start_date / end_date 需为 YYYY-MM-DD 格式")
    try:
        days = backfill_dates(
            start, end, max_days=int(getattr(settings, "SYNC_BACKFILL_MAX_DAYS", 366) or 366)
        )
    except ValueError as exc:
        raise ApiError(400, "VALIDATION_FAILED", str(exc)) from exc
    running = (
        db.query(SyncRun)
        .filter(SyncRun.job_id == job.id, SyncRun.status == "running")
        .first()
    )
    if running is not None:
        raise ApiError(409, "JOB_RUNNING", f"任务正在运行（run_id={running.id}），请稍后再补数")
    with _BACKFILL_LOCK:
        if job.key in _BACKFILL_RUNNING:
            raise ApiError(409, "BACKFILL_RUNNING", f"任务 {job.key} 已有补数在执行")
        _BACKFILL_RUNNING.add(job.key)
    _audit(
        db,
        "job.backfill",
        request,
        admin,
        "sync_job",
        job.key,
        {
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "days": len(days),
            "skip_existing": payload.skip_existing,
            "continue_on_error": payload.continue_on_error,
        },
    )
    threading.Thread(
        target=_run_backfill_background,
        args=(job.key, start, end, payload.skip_existing, payload.continue_on_error),
        daemon=True,
        name=f"sync-backfill-{job.key}",
    ).start()
    return ok(
        {
            "submitted": True,
            "job_key": job.key,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "days": len(days),
            "message": f"已提交补数任务，共 {len(days)} 天，逐日执行",
        }
    )


def _deps_payload(db: Session, job: SyncJob) -> dict:
    up_rows = (
        db.query(SyncJob.key)
        .join(SyncJobDep, SyncJobDep.depends_on_job_id == SyncJob.id)
        .filter(SyncJobDep.job_id == job.id, SyncJob.deleted_at.is_(None))
        .order_by(SyncJob.id)
        .all()
    )
    down_rows = (
        db.query(SyncJob.key)
        .join(SyncJobDep, SyncJobDep.job_id == SyncJob.id)
        .filter(
            SyncJobDep.depends_on_job_id == job.id,
            SyncJob.deleted_at.is_(None),
        )
        .order_by(SyncJob.id)
        .all()
    )
    return {
        "job_key": job.key,
        "depends_on": [r[0] for r in up_rows],
        "dependents": [r[0] for r in down_rows],
    }


def _dep_edges(
    db: Session,
    exclude_job_id: int | None = None,
    replacement: set[int] | None = None,
) -> dict[int, set[int]]:
    edges: dict[int, set[int]] = {}
    for row in db.query(SyncJobDep).all():
        if exclude_job_id is not None and row.job_id == exclude_job_id:
            continue
        edges.setdefault(int(row.job_id), set()).add(int(row.depends_on_job_id))
    if exclude_job_id is not None and replacement is not None:
        edges[exclude_job_id] = set(replacement)
    return edges


@router.get("/sync-jobs/{key}/deps")
def get_sync_job_deps(
    key: str,
    _: CurrentUser = Depends(_READ),
    db: Session = Depends(get_db),
) -> dict:
    job = _get_job_or_404(db, key)
    enterprise_hooks.check_resource(_, "sync_job", job.key)
    return ok(_deps_payload(db, job))


@router.put("/sync-jobs/{key}/deps")
def update_sync_job_deps(
    key: str,
    payload: DepsIn,
    request: Request,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    job = _get_job_or_404(db, key)
    enterprise_hooks.check_resource(admin, "sync_job", job.key)
    keys: list[str] = []
    for raw in payload.depends_on:
        dep_key = (raw or "").strip()
        if not dep_key:
            continue
        if dep_key == job.key:
            raise ApiError(400, "VALIDATION_FAILED", "任务不能依赖自身")
        if dep_key in keys:
            raise ApiError(400, "VALIDATION_FAILED", f"依赖重复：{dep_key}")
        keys.append(dep_key)
    upstreams: list[SyncJob] = []
    for dep_key in keys:
        upstream = (
            db.query(SyncJob)
            .filter(SyncJob.key == dep_key, SyncJob.deleted_at.is_(None))
            .first()
        )
        if upstream is None:
            raise ApiError(404, "NOT_FOUND", f"依赖任务不存在：{dep_key}")
        upstreams.append(upstream)
    edges = _dep_edges(db, exclude_job_id=job.id, replacement={u.id for u in upstreams})
    if has_dependency_cycle(edges):
        raise ApiError(400, "DEPENDENCY_CYCLE", "依赖关系存在环，请检查上下游任务配置")
    db.query(SyncJobDep).filter(SyncJobDep.job_id == job.id).delete()
    for upstream in upstreams:
        db.add(SyncJobDep(job_id=job.id, depends_on_job_id=upstream.id))
    db.commit()
    _audit(db, "job.deps.update", request, admin, "sync_job", job.key, {"depends_on": keys})
    return ok(_deps_payload(db, job))


@router.post("/sync-jobs/{key}/discover")
def discover_sync_job(
    key: str,
    payload: DiscoverIn | None = None,
    _: CurrentUser = Depends(_READ),
    db: Session = Depends(get_db),
) -> dict:
    job = _get_job_or_404(db, key)
    enterprise_hooks.check_resource(_, "sync_job", job.key)
    source = db.get(DataSource, job.source_id)
    conn = db.get(DataConnection, job.connection_id)
    if source is None or conn is None:
        raise ApiError(404, "NOT_FOUND", "数据源或连接不存在")
    table = (payload.source_table.strip() if payload and payload.source_table else job.source_table) or None
    connector = None
    try:
        cls = registry.get(source.source_type)
        connector = cls(conn.config_json or {}, decrypt_json(conn.secret_json_enc or ""))
        if table is None:
            specs = connector.discover_schema(None)
            return ok({"table": None, "tables": [s.name for s in specs], "columns": []})
        specs = connector.discover_schema(table)
    except ConnectorError as exc:
        raise ApiError(400, "DISCOVER_FAILED", f"{exc.code}: {exc.message}") from exc
    except Exception as exc:  # noqa: BLE001
        raise ApiError(400, "DISCOVER_FAILED", f"{type(exc).__name__}: {exc}") from exc
    finally:
        if connector is not None:
            try:
                connector.close()
            except Exception:  # noqa: BLE001
                pass
    return ok(
        {
            "table": table,
            "tables": [],
            "columns": [
                {
                    "name": c.name,
                    "source_type": c.source_type,
                    "target_type": c.target_type,
                    "nullable": c.nullable,
                    "is_cursor": c.is_cursor,
                }
                for c in specs
            ],
        }
    )


@router.get("/sync-jobs/{key}/runs")
def list_sync_runs(
    key: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    _: CurrentUser = Depends(_READ),
    db: Session = Depends(get_db),
) -> dict:
    job = _get_job_or_404(db, key)
    enterprise_hooks.check_resource(_, "sync_job", job.key)
    source = db.get(DataSource, job.source_id)
    query = db.query(SyncRun).filter(SyncRun.job_id == job.id)
    total = query.count()
    rows = (
        query.order_by(SyncRun.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    )
    return ok(
        {
            "items": [_serialize_run(r, job, source) for r in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


# ── 任务中心：全局运行记录 ───────────────────────────────────────────────────

def _parse_time_bound(value: str | None, end: bool = False) -> datetime | None:
    """解析筛选时间：支持 YYYY-MM-DD（按本地时区当天起止）与 ISO 时间。"""
    if not value or not value.strip():
        return None
    raw = value.strip()
    tz = ZoneInfo(settings.TZ)
    try:
        if len(raw) == 10:
            day = date.fromisoformat(raw)
            clock = time(23, 59, 59, 999999) if end else time(0, 0, 0)
            return datetime.combine(day, clock, tzinfo=tz).astimezone(timezone.utc)
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=tz)
        return parsed.astimezone(timezone.utc)
    except ValueError as exc:
        raise ApiError(400, "VALIDATION_FAILED", f"时间格式非法：{value}") from exc


@router.get("/sync-runs")
def list_all_sync_runs(
    status: str | None = Query(default=None),
    job_key: str | None = Query(default=None),
    source_key: str | None = Query(default=None),
    trigger_type: str | None = Query(default=None),
    min_duration_ms: int | None = Query(default=None, ge=0),
    max_duration_ms: int | None = Query(default=None, ge=0),
    started_from: str | None = Query(default=None),
    started_to: str | None = Query(default=None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    _: CurrentUser = Depends(_READ),
    db: Session = Depends(get_db),
) -> dict:
    query = (
        db.query(SyncRun, SyncJob, DataSource)
        .join(SyncJob, SyncRun.job_id == SyncJob.id)
        .join(DataSource, SyncJob.source_id == DataSource.id)
        .filter(SyncJob.deleted_at.is_(None), DataSource.deleted_at.is_(None))
    )
    if status:
        query = query.filter(SyncRun.status == status)
    if job_key:
        query = query.filter(SyncJob.key == job_key)
    if source_key:
        query = query.filter(DataSource.key == source_key)
    if trigger_type:
        query = query.filter(SyncRun.trigger_type == trigger_type)
    if min_duration_ms is not None or max_duration_ms is not None:
        query = query.filter(SyncRun.finished_at.isnot(None))
        duration_ms = func.extract("epoch", SyncRun.finished_at - SyncRun.started_at) * 1000
        if min_duration_ms is not None:
            query = query.filter(duration_ms >= min_duration_ms)
        if max_duration_ms is not None:
            query = query.filter(duration_ms <= max_duration_ms)
    if started_from:
        query = query.filter(SyncRun.started_at >= _parse_time_bound(started_from))
    if started_to:
        query = query.filter(SyncRun.started_at <= _parse_time_bound(started_to, end=True))
    total = query.count()
    rows = (
        query.order_by(SyncRun.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    )
    return ok(
        {
            "items": [_serialize_run(run, job, source) for run, job, source in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@router.get("/sync-runs/{run_id}")
def get_sync_run(
    run_id: int,
    _: CurrentUser = Depends(_READ),
    db: Session = Depends(get_db),
) -> dict:
    run = db.get(SyncRun, run_id)
    if run is None:
        raise ApiError(404, "NOT_FOUND", f"运行记录不存在：{run_id}")
    job = db.get(SyncJob, run.job_id)
    source = db.get(DataSource, job.source_id) if job is not None else None
    return ok(_serialize_run(run, job, source))


@router.post("/sync-runs/{run_id}/cancel")
def cancel_sync_run(
    run_id: int,
    request: Request,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    run = db.get(SyncRun, run_id)
    if run is None:
        raise ApiError(404, "NOT_FOUND", f"运行记录不存在：{run_id}")
    if run.status != "running":
        raise ApiError(409, "RUN_NOT_RUNNING", f"运行记录当前状态为 {run.status}，无法取消")
    now = _now()
    run.status = "cancelled"
    run.finished_at = now
    run.error_msg = "E_JOB_CANCELLED: 任务已被用户取消"
    detail = dict(run.detail_json or {})
    detail.update({"cancelled_by": admin.username, "cancelled_at": now.isoformat()})
    run.detail_json = detail
    job = db.get(SyncJob, run.job_id)
    if job is not None:
        job.last_status = "cancelled"
        job.last_run_at = now
        job.updated_at = now
    db.commit()
    db.refresh(run)
    _audit(
        db,
        "sync_run.cancel",
        request,
        admin,
        "sync_run",
        str(run.id),
        {"job_key": job.key if job else ""},
    )
    return ok(_serialize_run(run, job))


@router.get("/sync-runs/{run_id}/log")
def download_sync_run_log(
    run_id: int,
    _: CurrentUser = Depends(_READ),
    db: Session = Depends(get_db),
) -> PlainTextResponse:
    run = db.get(SyncRun, run_id)
    if run is None:
        raise ApiError(404, "NOT_FOUND", f"运行记录不存在：{run_id}")
    job = db.get(SyncJob, run.job_id)
    source = db.get(DataSource, job.source_id) if job is not None else None
    data = _serialize_run(run, job, source)
    detail = data.get("detail") or {}
    lines = [
        "===== Cenkor DataHub 同步运行日志 =====",
        f"run_id      : {data['id']}",
        f"job         : {data.get('job_key') or '-'} ({data.get('job_name') or '-'})",
        f"source      : {data.get('source_key') or '-'} ({data.get('source_name') or '-'})",
        f"trigger     : {data.get('trigger_type')}",
        f"status      : {data.get('status')}",
        f"biz_date    : {data.get('biz_date') or '-'}",
        f"started_at  : {data.get('started_at') or '-'}",
        f"finished_at : {data.get('finished_at') or '-'}",
        f"duration_ms : {data.get('duration_ms') if data.get('duration_ms') is not None else '-'}",
        f"rows_read   : {data.get('rows_read')}",
        f"rows_written: {data.get('rows_written')}",
        f"trace_id    : {data.get('trace_id') or '-'}",
        "",
        "----- 错误信息 -----",
        data.get("error_msg") or "(无)",
        "",
        "----- 阶段耗时 / 重试明细 -----",
        json.dumps(detail, ensure_ascii=False, indent=2) if detail else "{}",
        "",
    ]
    filename = f"sync-run-{run.id}.log"
    return PlainTextResponse(
        "\n".join(lines),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
