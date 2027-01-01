"""同步引擎：任务执行、游标推进、重试、超时、并发上限、DAG 依赖与补数（04 篇第 5 节 / C-05）。"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from typing import Any, Callable

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.config import settings
from app.connector import registry
from app.connector.base import BaseConnector, ColumnSpec, ConnectorError
from app.core.alerting import handle_run_outcome
from app.core.crypto import decrypt_json
from app.db import SessionLocal, engine as db_engine
from app.models.sync import (
    DataConnection,
    DataSource,
    SyncCursor,
    SyncJob,
    SyncJobDep,
    SyncRun,
)
from app.worker.schedule import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_RETRY_BACKOFF_SEC,
    DEFAULT_TIMEOUT_SEC,
    backfill_dates,
    resolve_retry_delays,
)
from app.worker.sink import OdsSink, resolve_ch_database

logger = logging.getLogger("datahub.worker")

DEFAULT_RETRY_DELAYS: tuple[float, ...] = (2.0, 8.0, 30.0)


class _JobAborted(Exception):
    """超时/取消导致的中止信号（内部使用，不落库不告警）。"""


@dataclass
class RunResult:
    run_id: int
    job_key: str
    status: str
    rows_read: int
    rows_written: int
    error_msg: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "job_key": self.job_key,
            "status": self.status,
            "rows_read": self.rows_read,
            "rows_written": self.rows_written,
            "error_msg": self.error_msg,
        }


def _to_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _dep_skip_reason(blocking: list[tuple[str, str, int]]) -> str:
    parts = []
    for job_key, status, run_id in blocking:
        if run_id:
            parts.append(f"{job_key}（{status}，run_id={run_id}）")
        else:
            parts.append(f"{job_key}（{status}）")
    return "依赖任务未成功：" + "、".join(parts) + "，跳过本次执行"


class SyncEngine:
    def __init__(
        self,
        sink_factory: Callable[[], OdsSink] | None = None,
        retry_delays: tuple[float, ...] | None = None,
    ) -> None:
        self.sink_factory = sink_factory or OdsSink
        # None 表示按任务自身的 max_retries / retry_backoff_sec 计算
        self.retry_delays = retry_delays

    # ---------- 对外入口 ----------

    def run_job(
        self,
        job_key: str,
        trigger_type: str = "manual",
        biz_date: str | date | None = None,
        _seen: set[int] | None = None,
    ) -> RunResult:
        """执行任务；timeout_sec > 0 时用看门狗线程强制中止并落 failed。"""
        timeout_sec = self._load_timeout(job_key)
        if timeout_sec is None:
            # 任务不存在：交给内部逻辑抛 E_CONFIG_INVALID（保持原有行为）
            return self._run_job_inner(
                job_key, trigger_type, biz_date, threading.Event(), {}, _seen
            )
        if timeout_sec > 0:
            abort = threading.Event()
            holder: dict[str, Any] = {}
            biz_text = _to_date(biz_date).isoformat() if _to_date(biz_date) else None

            def _target() -> None:
                try:
                    holder["result"] = self._run_job_inner(
                        job_key, trigger_type, biz_date, abort, holder, _seen
                    )
                except BaseException as exc:  # noqa: BLE001 - 传给主线程处理
                    holder["error"] = exc

            thread = threading.Thread(target=_target, daemon=True, name=f"sync-job-{job_key}")
            thread.start()
            thread.join(timeout_sec)
            if thread.is_alive():
                abort.set()
                return self._mark_timeout(job_key, holder, timeout_sec, biz_text, _seen)
            if "result" in holder:
                return holder["result"]
            error = holder.get("error")
            if error is not None:
                raise error
            return RunResult(
                int(holder.get("run_id") or 0), job_key, "failed", 0, 0, "E_JOB_TIMEOUT: 执行线程异常结束"
            )
        return self._run_job_inner(job_key, trigger_type, biz_date, threading.Event(), {}, _seen)

    # ---------- 内部实现 ----------

    @staticmethod
    def _load_timeout(job_key: str) -> int | None:
        db: Session = SessionLocal()
        try:
            job = (
                db.query(SyncJob)
                .filter(SyncJob.key == job_key, SyncJob.deleted_at.is_(None))
                .first()
            )
            if job is None:
                return None
            value = getattr(job, "timeout_sec", None)
            return int(value if value is not None else DEFAULT_TIMEOUT_SEC)
        finally:
            db.close()

    def _resolve_retry_delays(self, job: SyncJob) -> tuple[float, ...]:
        if self.retry_delays is not None:
            return tuple(self.retry_delays)
        return resolve_retry_delays(
            int(getattr(job, "max_retries", DEFAULT_MAX_RETRIES) or 0),
            int(getattr(job, "retry_backoff_sec", DEFAULT_RETRY_BACKOFF_SEC) or 0),
        )

    def _mark_timeout(
        self,
        job_key: str,
        holder: dict[str, Any],
        timeout_sec: int,
        biz_text: str | None,
        seen: set[int] | None,
    ) -> RunResult:
        msg = f"E_JOB_TIMEOUT: 任务执行超过 {timeout_sec} 秒被中止"
        db: Session = SessionLocal()
        try:
            job = (
                db.query(SyncJob)
                .filter(SyncJob.key == job_key, SyncJob.deleted_at.is_(None))
                .first()
            )
            if job is None:
                return RunResult(0, job_key, "failed", 0, 0, msg)
            run = None
            run_id = holder.get("run_id")
            if run_id:
                run = db.get(SyncRun, int(run_id))
            if run is None:
                run = (
                    db.query(SyncRun)
                    .filter(SyncRun.job_id == job.id, SyncRun.status == "running")
                    .order_by(SyncRun.id.desc())
                    .first()
                )
            now = datetime.now(timezone.utc)
            if run is None:
                run = SyncRun(
                    job_id=job.id,
                    trigger_type="timeout",
                    status="running",
                    started_at=now,
                    trace_id=uuid.uuid4().hex[:16],
                    biz_date=_to_date(biz_text),
                    detail_json={},
                )
                db.add(run)
                db.flush()
            if run.status == "running":
                run.status = "failed"
                run.finished_at = now
                run.error_msg = msg[:4000]
                detail = dict(run.detail_json or {})
                detail.update({"timed_out": True, "timeout_sec": timeout_sec})
                run.detail_json = detail
                job.last_run_at = now
                job.last_status = "failed"
                job.updated_at = now
                db.commit()
                handle_run_outcome(db, job, run, "failed", msg)
                logger.warning(
                    "[worker] 任务 %s 超时被中止（%ss），run_id=%s", job_key, timeout_sec, run.id
                )
            self._propagate_dependents(db, job, "failed", biz_text, seen)
            return RunResult(
                int(run.id), job_key, "failed", int(run.rows_read or 0), int(run.rows_written or 0), msg
            )
        except Exception as exc:  # noqa: BLE001
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass
            logger.exception("[worker] 任务 %s 超时落库失败: %s", job_key, exc)
            return RunResult(int(holder.get("run_id") or 0), job_key, "failed", 0, 0, msg)
        finally:
            db.close()

    def _run_job_inner(
        self,
        job_key: str,
        trigger_type: str,
        biz_date: str | date | None,
        abort: threading.Event,
        holder: dict[str, Any],
        seen: set[int] | None,
    ) -> RunResult:
        db: Session = SessionLocal()
        lock_conn = None
        lock_key: str | None = None
        connector: BaseConnector | None = None
        sink: OdsSink | None = None
        run: SyncRun | None = None
        rows_read = 0
        rows_written = 0
        cursor_advanced = False
        job_mode = "full"
        biz_value = _to_date(biz_date)
        biz_text = biz_value.isoformat() if biz_value else None
        holder["biz_date"] = biz_text
        holder["seen"] = seen
        started_mono = time.monotonic()
        detail: dict[str, Any] = {"stages": {}, "attempts": 0, "retries": []}
        try:
            job = (
                db.query(SyncJob)
                .filter(SyncJob.key == job_key, SyncJob.deleted_at.is_(None))
                .first()
            )
            if job is None:
                raise ConnectorError("E_CONFIG_INVALID", f"同步任务不存在: {job_key}")
            job_mode = job.mode

            # 单任务并发度 1：会话级 advisory lock + running 记录双重保护
            lock_key = f"sync_job:{job.id}"
            lock_conn = db_engine.connect()
            got_lock = lock_conn.execute(
                text("SELECT pg_try_advisory_lock(hashtext(:k))"), {"k": lock_key}
            ).scalar()
            lock_conn.commit()
            if not got_lock:
                logger.info("[worker] 任务 %s 正在执行，跳过本次触发", job_key)
                return RunResult(0, job_key, "skipped", 0, 0)
            running = (
                db.query(SyncRun)
                .filter(SyncRun.job_id == job.id, SyncRun.status == "running")
                .first()
            )
            if running is not None:
                logger.info("[worker] 任务 %s 存在 running 记录 run_id=%s，跳过", job_key, running.id)
                return RunResult(running.id, job_key, "skipped", 0, 0)

            source = db.get(DataSource, job.source_id)

            # DAG 依赖：任一上游最近一次运行不是 success（含从未运行/失败/跳过）→ 本次 skipped
            blocking = self._blocking_dependencies(db, job)
            if blocking:
                reason = _dep_skip_reason(blocking)
                run = self._record_skipped_run(
                    db,
                    job,
                    trigger_type,
                    reason,
                    biz_text,
                    {
                        "blocked_by": [
                            {"job_key": k, "status": s, "run_id": rid} for k, s, rid in blocking
                        ]
                    },
                )
                self._propagate_dependents(db, job, "skipped", biz_text, seen)
                logger.info("[worker] 任务 %s 依赖未满足，标记 skipped：%s", job_key, reason)
                return RunResult(run.id, job_key, "skipped", 0, 0, reason)

            # 并发上限：全局 + 按数据源
            blocked_reason = self._concurrency_blocked(db, job, source)
            if blocked_reason:
                logger.info("[worker] 任务 %s 并发受限，跳过本次触发：%s", job_key, blocked_reason)
                return RunResult(0, job_key, "skipped", 0, 0, blocked_reason)

            run = SyncRun(
                job_id=job.id,
                trigger_type=trigger_type,
                status="running",
                started_at=datetime.now(timezone.utc),
                trace_id=uuid.uuid4().hex[:16],
                biz_date=biz_value,
                detail_json={},
            )
            db.add(run)
            db.commit()
            db.refresh(run)
            holder["run_id"] = run.id
            retry_delays = self._resolve_retry_delays(job)

            try:
                connection = db.get(DataConnection, job.connection_id)
                if source is None or connection is None:
                    raise ConnectorError("E_CONFIG_INVALID", "数据源或连接不存在")
                secret = decrypt_json(connection.secret_json_enc or "")
                cls = registry.get(source.source_type)
                if job.mode not in cls.supported_modes:
                    raise ConnectorError(
                        "E_UNSUPPORTED_MODE",
                        f"{source.source_type} 不支持模式 {job.mode}（支持: {', '.join(cls.supported_modes)}）",
                    )
                connector = cls(connection.config_json or {}, secret)
                sink = self.sink_factory()
                ch_db = resolve_ch_database(job.target_schema)
                ch_table = job.target_table
                field_mapping: dict[str, str] = job.field_mapping or {}

                def next_retry(exc: ConnectorError, attempt: int) -> int:
                    if exc.code in ("E_SINK_WRITE_FAILED", "E_JOB_CANCELLED"):
                        raise exc
                    if not exc.retryable or attempt >= len(retry_delays):
                        raise exc
                    delay = retry_delays[attempt]
                    new_attempt = attempt + 1
                    detail["attempts"] = max(int(detail.get("attempts") or 0), new_attempt)
                    detail["retries"].append(
                        {"attempt": new_attempt, "code": exc.code, "delay_sec": delay}
                    )
                    logger.warning(
                        "[worker] 任务 %s 第 %d 次重试（%.1fs 后）：%s: %s",
                        job_key,
                        new_attempt,
                        delay,
                        exc.code,
                        exc.message,
                    )
                    self._check_abort(db, run, abort)
                    if delay > 0:
                        if abort.wait(delay):
                            raise _JobAborted() from exc
                    self._check_abort(db, run, abort)
                    return new_attempt

                t0 = time.monotonic()
                attempt = 0
                while True:
                    try:
                        columns = connector.discover_schema(job.source_table)
                        break
                    except ConnectorError as exc:
                        attempt = next_retry(exc, attempt)
                detail["stages"]["discover_ms"] = int((time.monotonic() - t0) * 1000)
                cursor_state = self._load_cursor(db, job)
                if biz_text:
                    # 补数日期透传给连接器（支持按日过滤的连接器可读取 cursor.biz_date / window_*）
                    cursor_state["biz_date"] = biz_text
                    cursor_state["window_start"] = f"{biz_text} 00:00:00"
                    cursor_state["window_end"] = f"{biz_text} 23:59:59"
                if job.mode in ("incremental", "cdc"):
                    if not cursor_state["cursor_key"]:
                        col_names = {c.name for c in columns}
                        is_cursor_names = {c.name for c in columns if c.is_cursor}
                        cursor_key = ""
                        for cand in connector.cursor_keys():
                            if cand in is_cursor_names:
                                cursor_key = cand
                                break
                        if not cursor_key:
                            cursor_key = next(iter(sorted(is_cursor_names)), "") or (
                                connector.cursor_keys()[0] if connector.cursor_keys() else ""
                            )
                        if cursor_key not in col_names and col_names:
                            cursor_key = next(iter(sorted(col_names)))
                        cursor_state["cursor_key"] = cursor_key
                else:
                    cursor_state["cursor_key"] = cursor_state["cursor_key"] or (
                        connector.cursor_keys()[0] if connector.cursor_keys() else ""
                    )

                def make_iter():
                    if job.mode == "full":
                        return connector.extract_full(job.source_table, job.batch_size)
                    if job.mode == "incremental":
                        return connector.extract_incremental(
                            job.source_table, dict(cursor_state), job.batch_size
                        )
                    return connector.extract_cdc(job.source_table, dict(cursor_state), job.batch_size)

                table_ready = False
                batch_seq = 0
                attempt = 0
                extract_started = time.monotonic()
                while True:
                    try:
                        for batch in make_iter():
                            self._check_abort(db, run, abort)
                            batch_seq += 1
                            raw_cols = list(batch.columns) or columns
                            mapped_cols = [replace(c, name=field_mapping.get(c.name, c.name)) for c in raw_cols]
                            rows = [
                                {field_mapping.get(k, k): v for k, v in row.items()}
                                for row in batch.rows
                            ]
                            rows_read += len(rows)
                            if not table_ready:
                                drift_report = sink.ensure_table(
                                    ch_db, ch_table, mapped_cols, batch_rows=rows
                                )
                                if isinstance(drift_report, dict) and (
                                    drift_report.get("added") or drift_report.get("extra")
                                ):
                                    detail["schema_drift"] = drift_report
                                table_ready = True
                            batch_id = f"{run.trace_id}:{batch_seq:04d}"
                            batch_ops = list(getattr(batch, "ops", []) or [])
                            if batch_ops and any(
                                str(op).lower() in ("delete", "d") for op in batch_ops
                            ):
                                from app.cdc.batch import split_batch_rows

                                raw_upserts, raw_deletes = split_batch_rows(batch.rows, batch_ops)
                                upsert_rows = [
                                    {field_mapping.get(k, k): v for k, v in row.items()}
                                    for row in raw_upserts
                                ]
                                delete_rows = [
                                    {field_mapping.get(k, k): v for k, v in row.items()}
                                    for row in raw_deletes
                                ]
                                if upsert_rows:
                                    self._write_batch(
                                        sink,
                                        ch_db,
                                        ch_table,
                                        mapped_cols,
                                        upsert_rows,
                                        batch_id,
                                        job.source_table,
                                    )
                                    rows_written += len(upsert_rows)
                                if delete_rows:
                                    key_col = field_mapping.get("id", "id")
                                    ids = [
                                        row.get(key_col)
                                        for row in delete_rows
                                        if row.get(key_col) is not None
                                    ]
                                    if ids:
                                        sink.delete_by_ids(ch_db, ch_table, key_col, ids)
                            elif rows:
                                self._write_batch(
                                    sink, ch_db, ch_table, mapped_cols, rows, batch_id, job.source_table
                                )
                                rows_written += len(rows)
                            # 先写 ODS 成功，再推进游标（幂等优先于进度）
                            if job.mode in ("incremental", "cdc"):
                                if batch.cursor_value:
                                    cursor_state["cursor_value"] = batch.cursor_value
                                if batch.meta:
                                    cursor_state["meta_json"] = batch.meta
                                self._upsert_cursor(db, job, cursor_state)
                                cursor_advanced = True
                            attempt = 0
                        break
                    except ConnectorError as exc:
                        attempt = next_retry(exc, attempt)
                self._check_abort(db, run, abort)
                detail["stages"]["extract_ms"] = int((time.monotonic() - extract_started) * 1000)
                detail["batches"] = batch_seq
            except _JobAborted:
                logger.info("[worker] 任务 %s 收到中止信号，退出执行", job_key)
                return RunResult(
                    int(run.id if run else 0), job_key, "failed", rows_read, rows_written, "aborted"
                )
            except Exception as exc:  # noqa: BLE001
                if abort.is_set():
                    logger.info("[worker] 任务 %s 已超时中止，跳过终态写入", job_key)
                    return RunResult(
                        int(run.id if run else 0),
                        job_key,
                        "failed",
                        rows_read,
                        rows_written,
                        "E_JOB_TIMEOUT",
                    )
                if isinstance(exc, ConnectorError):
                    error_msg = f"{exc.code}: {exc.message}"
                else:
                    error_msg = f"{type(exc).__name__}: {exc}"
                cancelled = isinstance(exc, ConnectorError) and exc.code == "E_JOB_CANCELLED"
                if cancelled:
                    status = "cancelled"
                elif rows_written > 0 and (job_mode == "full" or cursor_advanced):
                    status = "partial"
                else:
                    status = "failed"
                detail["stages"]["total_ms"] = int((time.monotonic() - started_mono) * 1000)
                detail["error_type"] = type(exc).__name__
                self._finalize(db, run, job, status, rows_read, rows_written, error_msg, detail=detail)
                handle_run_outcome(db, job, run, status, error_msg)
                logger.warning(
                    "[worker] 任务 %s 结束 status=%s rows=%d error=%s", job_key, status, rows_written, error_msg
                )
                self._propagate_dependents(db, job, status, biz_text, seen)
                return RunResult(run.id, job_key, status, rows_read, rows_written, error_msg)

            detail["stages"]["total_ms"] = int((time.monotonic() - started_mono) * 1000)
            self._finalize(db, run, job, "success", rows_read, rows_written, "", detail=detail)
            handle_run_outcome(db, job, run, "success", "")
            logger.info(
                "[worker] 任务 %s 完成 status=success batches=%d rows=%d", job_key, batch_seq, rows_written
            )
            self._propagate_dependents(db, job, "success", biz_text, seen)
            return RunResult(run.id, job_key, "success", rows_read, rows_written, "")
        finally:
            if connector is not None:
                try:
                    connector.close()
                except Exception:  # noqa: BLE001
                    pass
            if sink is not None:
                sink.close()
            if lock_conn is not None and lock_key is not None:
                try:
                    lock_conn.execute(
                        text("SELECT pg_advisory_unlock(hashtext(:k))"), {"k": lock_key}
                    )
                    lock_conn.commit()
                except Exception:  # noqa: BLE001
                    pass
                lock_conn.close()
            db.close()

    # ---------- 中止/取消/并发/DAG ----------

    @staticmethod
    def _check_abort(db: Session, run: SyncRun | None, abort: threading.Event) -> None:
        if abort.is_set():
            raise _JobAborted()
        if run is None:
            return
        try:
            db.refresh(run, attribute_names=["status"])
        except Exception:  # noqa: BLE001 - 状态刷新失败不阻断执行
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass
            return
        if run.status == "cancelled":
            raise ConnectorError("E_JOB_CANCELLED", "任务已被用户取消")

    @staticmethod
    def _concurrency_blocked(db: Session, job: SyncJob, source: DataSource | None) -> str:
        global_limit = int(getattr(settings, "SYNC_MAX_CONCURRENCY", 0) or 0)
        if global_limit > 0:
            running_global = int(
                db.query(func.count(SyncRun.id)).filter(SyncRun.status == "running").scalar() or 0
            )
            if running_global >= global_limit:
                return f"全局并发已达上限 {global_limit}（运行中 {running_global}）"
        if source is not None:
            source_limit = int(getattr(source, "max_concurrency", 0) or 0)
            if source_limit > 0:
                running_source = int(
                    db.query(func.count(SyncRun.id))
                    .join(SyncJob, SyncRun.job_id == SyncJob.id)
                    .filter(SyncRun.status == "running", SyncJob.source_id == source.id)
                    .scalar()
                    or 0
                )
                if running_source >= source_limit:
                    return f"数据源 {source.key} 并发已达上限 {source_limit}（运行中 {running_source}）"
        return ""

    @staticmethod
    def _blocking_dependencies(db: Session, job: SyncJob) -> list[tuple[str, str, int]]:
        """返回阻止本次执行的上游依赖 [(job_key, 最近状态, 最近 run_id)]。"""
        dep_rows = db.query(SyncJobDep).filter(SyncJobDep.job_id == job.id).all()
        blocking: list[tuple[str, str, int]] = []
        for dep in dep_rows:
            upstream = db.get(SyncJob, dep.depends_on_job_id)
            if upstream is None or upstream.deleted_at is not None:
                continue
            last = (
                db.query(SyncRun)
                .filter(SyncRun.job_id == upstream.id)
                .order_by(SyncRun.id.desc())
                .first()
            )
            if last is None:
                blocking.append((upstream.key, "never", 0))
            elif last.status != "success":
                blocking.append((upstream.key, last.status, int(last.id)))
        return blocking

    @staticmethod
    def _record_skipped_run(
        db: Session,
        job: SyncJob,
        trigger_type: str,
        reason: str,
        biz_date: str | None,
        detail: dict[str, Any] | None = None,
    ) -> SyncRun:
        now = datetime.now(timezone.utc)
        run = SyncRun(
            job_id=job.id,
            trigger_type=trigger_type,
            status="skipped",
            started_at=now,
            finished_at=now,
            rows_read=0,
            rows_written=0,
            error_msg=reason[:4000],
            trace_id=uuid.uuid4().hex[:16],
            biz_date=_to_date(biz_date),
            detail_json=detail or {},
        )
        db.add(run)
        job.last_run_at = now
        job.last_status = "skipped"
        job.updated_at = now
        db.commit()
        db.refresh(run)
        return run

    def _propagate_dependents(
        self,
        db: Session,
        job: SyncJob,
        status: str,
        biz_date: str | None,
        seen: set[int] | None = None,
    ) -> None:
        """上游成功后触发直接下游；上游失败/跳过/取消则把下游标记 skipped 并继续传播。"""
        visited = set(seen or ())
        if job.id in visited:
            return
        visited.add(job.id)
        dependents = (
            db.query(SyncJob)
            .join(SyncJobDep, SyncJobDep.job_id == SyncJob.id)
            .filter(
                SyncJobDep.depends_on_job_id == job.id,
                SyncJob.enabled.is_(True),
                SyncJob.deleted_at.is_(None),
            )
            .order_by(SyncJob.id)
            .all()
        )
        for dep_job in dependents:
            if dep_job.id in visited:
                continue
            if status == "success":
                try:
                    result = run_sync_job(
                        dep_job.key, trigger_type="dep", biz_date=biz_date, _seen=visited
                    )
                    logger.info(
                        "[worker] 依赖触发 %s -> %s status=%s", job.key, dep_job.key, result.status
                    )
                except Exception as exc:  # noqa: BLE001 - 下游异常不影响上游结果
                    logger.exception("[worker] 依赖触发 %s -> %s 异常: %s", job.key, dep_job.key, exc)
            else:
                reason = f"上游任务 {job.key} 执行 {status}，跳过本次执行"
                self._record_skipped_run(
                    db,
                    dep_job,
                    "dep",
                    reason,
                    biz_date,
                    {"skipped_by": job.key, "upstream_status": status},
                )
                self._propagate_dependents(db, dep_job, "skipped", biz_date, visited)

    # ---------- 内部工具 ----------
    @staticmethod
    def _load_cursor(db: Session, job: SyncJob) -> dict[str, Any]:
        row = (
            db.query(SyncCursor)
            .filter(SyncCursor.job_id == job.id, SyncCursor.source_table == job.source_table)
            .first()
        )
        if row is None:
            return {"cursor_key": "", "cursor_value": "", "meta_json": {}}
        return {
            "cursor_key": row.cursor_key,
            "cursor_value": row.cursor_value,
            "meta_json": row.meta_json or {},
        }

    @staticmethod
    def _upsert_cursor(db: Session, job: SyncJob, cursor_state: dict[str, Any]) -> None:
        row = (
            db.query(SyncCursor)
            .filter(SyncCursor.job_id == job.id, SyncCursor.source_table == job.source_table)
            .first()
        )
        now = datetime.now(timezone.utc)
        value = str(cursor_state.get("cursor_value") or "")[:255]
        meta = cursor_state.get("meta_json") or {}
        if row is None:
            db.add(
                SyncCursor(
                    job_id=job.id,
                    source_table=job.source_table,
                    cursor_key=cursor_state.get("cursor_key") or "updated_at",
                    cursor_value=value,
                    meta_json=meta,
                    updated_at=now,
                )
            )
        else:
            row.cursor_key = cursor_state.get("cursor_key") or row.cursor_key
            row.cursor_value = value
            row.meta_json = meta
            row.updated_at = now
        db.commit()

    def _write_batch(
        self,
        sink: OdsSink,
        db: str,
        table: str,
        columns: list[ColumnSpec],
        rows: list[dict[str, Any]],
        batch_id: str,
        source_table: str,
    ) -> None:
        """ClickHouse 写入失败整批重试一次；仍失败则删该 _batch_id 已写部分后终止。"""
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                sink.insert_batch(db, table, columns, rows, batch_id, source_table)
                return
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt == 0:
                    logger.warning("[worker] 批次 %s 写入失败，整批重试一次: %s", batch_id, exc)
                    continue
                sink.delete_batch(db, table, batch_id)
                raise ConnectorError(
                    "E_SINK_WRITE_FAILED",
                    f"ClickHouse 写入失败（已重试一次）: {exc}",
                    retryable=True,
                ) from exc
        raise ConnectorError("E_SINK_WRITE_FAILED", f"ClickHouse 写入失败: {last_exc}", retryable=True)

    @staticmethod
    def _finalize(
        db: Session,
        run: SyncRun,
        job: SyncJob,
        status: str,
        rows_read: int,
        rows_written: int,
        error_msg: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        now = datetime.now(timezone.utc)
        run.status = status
        run.finished_at = now
        run.rows_read = rows_read
        run.rows_written = rows_written
        run.error_msg = error_msg[:4000]
        if detail is not None and hasattr(run, "detail_json"):
            run.detail_json = detail
        job.last_run_at = now
        # sync_job.last_status 允许 never/running/success/failed/skipped/cancelled；partial 归并为 failed
        job.last_status = "failed" if status == "partial" else status
        job.updated_at = now
        db.commit()


def run_sync_job(
    job_key: str,
    trigger_type: str = "manual",
    retry_delays: tuple[float, ...] | None = None,
    biz_date: str | date | None = None,
    _seen: set[int] | None = None,
) -> RunResult:
    return SyncEngine(retry_delays=retry_delays).run_job(
        job_key, trigger_type, biz_date=biz_date, _seen=_seen
    )


def _has_successful_run(job_key: str, day: date) -> bool:
    db: Session = SessionLocal()
    try:
        job = (
            db.query(SyncJob)
            .filter(SyncJob.key == job_key, SyncJob.deleted_at.is_(None))
            .first()
        )
        if job is None:
            return False
        exists = (
            db.query(SyncRun.id)
            .filter(
                SyncRun.job_id == job.id,
                SyncRun.biz_date == day,
                SyncRun.status == "success",
            )
            .first()
        )
        return exists is not None
    finally:
        db.close()


def run_backfill(
    job_key: str,
    start: date,
    end: date,
    skip_existing: bool = False,
    continue_on_error: bool = False,
) -> dict[str, Any]:
    """区间补数：按天逐日顺序执行（每天一条 sync_run，带 biz_date）。"""
    max_days = int(getattr(settings, "SYNC_BACKFILL_MAX_DAYS", 366) or 366)
    results: list[dict[str, Any]] = []
    stopped_early = False
    for day in backfill_dates(start, end, max_days=max_days):
        day_text = day.isoformat()
        if skip_existing and _has_successful_run(job_key, day):
            results.append({"date": day_text, "status": "skipped_existing"})
            continue
        result = run_sync_job(job_key, trigger_type="backfill", biz_date=day_text)
        results.append({"date": day_text, **result.to_dict()})
        if result.status != "success" and not continue_on_error:
            stopped_early = True
            break
    return {
        "job_key": job_key,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "days": len(results),
        "stopped_early": stopped_early,
        "results": results,
    }
