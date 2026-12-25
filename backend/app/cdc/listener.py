"""实时 CDC 监听进程（P1-6，宝塔 / 原生形态）。

用法：
    python -m app.cdc.listener [--interval 3] [--once] [--no-ads]

职责：
- 每 `CDC_REFRESH_JOBS_SECONDS` 扫描 `sync_job.mode='cdc' AND enabled=true`，每个任务一个守护线程；
- 通过 `connector.stream_cdc()` 持续消费（MySQL binlog / PostgreSQL logical / Kafka Debezium），
  批次写入 ClickHouse ODS 成功后再推进断点 `sync_cursor.meta_json`，断线按指数退避自动重连，
  因 ReplacingMergeTree + FINAL，重放批次天然幂等（不丢不重）；
- 状态、事件计数、重连次数与最近延迟写 `cdc_stream_state`，供 `/api/v1/cdc/streams` 与前端监控；
- 写入成功后通知 `AdsRefresher` 去抖动执行 dbt build + ADS 物化刷新（可在配置中关闭）。
"""
from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
import threading
import time
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import text

from app.config import enforce_prod_secret, settings
from app.connector import registry
from app.connector.base import ColumnSpec, ConnectorError
from app.core.crypto import decrypt_json
from app.core.heartbeat import write_heartbeat
from app.db import SessionLocal, engine as db_engine
from app.models.cdc import CdcStreamState
from app.models.sync import DataConnection, DataSource, SyncJob
from app.worker.sink import OdsSink, resolve_ch_database

from app.cdc import state as cdc_state
from app.cdc.ads_refresh import AdsRefresher, ensure_extension_loaded
from app.cdc.batch import batch_lag_seconds, map_batch_rows, split_batch_rows

logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("datahub.cdc")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def checkpoint_to_text(meta: dict[str, Any] | None) -> str:
    """把断点压缩成可读的单行文本（落 sync_cursor.cursor_value，最长 255）。"""
    if not meta:
        return ""
    if meta.get("file"):
        return f"{meta['file']}:{meta.get('pos', '')}"[:255]
    if meta.get("lsn"):
        return str(meta["lsn"])[:255]
    if meta.get("offsets"):
        return json.dumps(meta["offsets"], sort_keys=True, ensure_ascii=False)[:255]
    return json.dumps(meta, sort_keys=True, ensure_ascii=False, default=str)[:255]


@dataclass
class _JobSpec:
    id: int
    key: str
    source_key: str
    source_type: str
    config: dict[str, Any]
    secret: dict[str, Any]
    connection_id: int
    source_table: str
    target_schema: str
    target_table: str
    field_mapping: dict[str, str]
    batch_size: int

    def fingerprint(self) -> tuple[Any, ...]:
        return (
            self.source_type,
            self.connection_id,
            self.source_table,
            self.target_schema,
            self.target_table,
            int(self.batch_size),
            json.dumps(self.field_mapping or {}, sort_keys=True, ensure_ascii=False),
        )


def _load_spec(job_id: int) -> _JobSpec | None:
    db = SessionLocal()
    try:
        job = db.get(SyncJob, job_id)
        if (
            job is None
            or job.deleted_at is not None
            or not job.enabled
            or job.mode != "cdc"
        ):
            return None
        source = db.get(DataSource, job.source_id)
        if source is None or source.status != "active":
            return None
        conn = db.get(DataConnection, job.connection_id)
        if conn is None:
            return None
        try:
            secret = decrypt_json(conn.secret_json_enc or "")
        except Exception:  # noqa: BLE001
            secret = {}
        return _JobSpec(
            id=int(job.id),
            key=job.key,
            source_key=source.key,
            source_type=source.source_type,
            config=dict(conn.config_json or {}),
            secret=secret or {},
            connection_id=int(conn.id),
            source_table=job.source_table,
            target_schema=job.target_schema or "ods",
            target_table=job.target_table,
            field_mapping=dict(job.field_mapping or {}),
            batch_size=int(job.batch_size or 1000),
        )
    finally:
        db.close()


class _JobWorker(threading.Thread):
    def __init__(self, listener: "CdcListener", job_id: int, job_key: str, fingerprint: tuple[Any, ...]):
        super().__init__(daemon=True, name=f"cdc-job-{job_key}")
        self.listener = listener
        self.job_id = job_id
        self.job_key = job_key
        self.fingerprint = fingerprint
        self.stop_event = threading.Event()
        self.sink_factory: Callable[[], OdsSink] = OdsSink
        self.connector: Any = None
        self.sink: OdsSink | None = None
        self.lock_conn: Any = None
        self.spec: _JobSpec | None = None
        self._session_started_at = 0.0
        self._connected_ok = False
        self._had_error = False

    def stop(self) -> None:
        self.stop_event.set()

    # ---------- 线程主体 ----------

    def run(self) -> None:  # noqa: D401
        try:
            lock_conn = db_engine.connect()
            got = lock_conn.execute(
                text("SELECT pg_try_advisory_lock(hashtext(:k))"), {"k": f"sync_job:{self.job_id}"}
            ).scalar()
            lock_conn.commit()
            if not got:
                cdc_state.update_state(
                    self.job_id, status="stopped", last_error="另一实例正在监听该任务"
                )
                lock_conn.close()
                logger.info("[cdc] job %s 已被其他实例监听，跳过", self.job_key)
                return
            self.lock_conn = lock_conn
            try:
                spec = _load_spec(self.job_id)
            except Exception as exc:  # noqa: BLE001
                cdc_state.update_state(self.job_id, status="error", last_error=f"加载配置失败: {exc}"[:500])
                logger.warning("[cdc] job %s 加载配置失败: %s", self.job_key, exc)
                return
            if spec is None:
                cdc_state.update_state(self.job_id, status="stopped", last_error="任务或数据源不可用")
                return
            self.spec = spec
            with SessionLocal() as db:
                job = db.get(SyncJob, self.job_id)
                if job is not None:
                    cdc_state.ensure_state(db, job, connector_type=spec.source_type)
            cdc_state.update_state(
                self.job_id,
                job_key=spec.key,
                connector_type=spec.source_type,
                transport=cdc_state.transport_for(spec.source_type),
                status="running",
                started_at=_now(),
                last_heartbeat_at=_now(),
                last_error="",
            )
            self._set_job_status("running", touch_run=False)
            logger.info(
                "[cdc] job %s 启动 source=%s(%s) %s -> %s.%s batch=%d",
                spec.key,
                spec.source_key,
                spec.source_type,
                spec.source_table,
                spec.target_schema,
                spec.target_table,
                spec.batch_size,
            )
            base_backoff = max(
                0.2, float(getattr(settings, "CDC_RECONNECT_BACKOFF_SECONDS", 2.0) or 2.0)
            )
            max_backoff = max(
                base_backoff,
                float(getattr(settings, "CDC_RECONNECT_MAX_BACKOFF_SECONDS", 30.0) or 30.0),
            )
            backoff = base_backoff
            while not self.stop_event.is_set():
                self._session_started_at = time.monotonic()
                self._connected_ok = False
                try:
                    self._run_session(spec)
                    break  # 仅在 stop_event 置位后正常返回
                except Exception as exc:  # noqa: BLE001 - 任何连接/协议异常都进入重连
                    if self.stop_event.is_set():
                        break
                    self._had_error = True
                    if isinstance(exc, ConnectorError):
                        err = f"{exc.code}: {exc.message}"
                    else:
                        err = f"{type(exc).__name__}: {exc}"
                    session_age = time.monotonic() - self._session_started_at
                    if self._connected_ok and session_age > 3.0:
                        backoff = base_backoff
                    delay = backoff
                    backoff = min(max_backoff, backoff * 2) if not (
                        self._connected_ok and session_age > 3.0
                    ) else base_backoff
                    self._close_session()
                    reconnects = 1
                    db = SessionLocal()
                    try:
                        row = (
                            db.query(CdcStreamState)
                            .filter(CdcStreamState.job_id == self.job_id)
                            .first()
                        )
                        if row is not None:
                            reconnects = int(row.reconnects or 0) + 1
                    except Exception:  # noqa: BLE001
                        pass
                    finally:
                        db.close()
                    cdc_state.update_state(
                        self.job_id,
                        status="reconnecting",
                        reconnects=reconnects,
                        last_error=err[:1000],
                        last_heartbeat_at=_now(),
                    )
                    self._set_job_status("failed", touch_run=False)
                    logger.warning(
                        "[cdc] job %s 连接中断，%.1fs 后重连（第 %d 次）: %s",
                        spec.key,
                        delay,
                        reconnects,
                        err[:200],
                    )
                    if self.stop_event.wait(delay):
                        break
        finally:
            self._close_session()
            try:
                cdc_state.update_state(
                    self.job_id, status="stopped", last_heartbeat_at=_now()
                )
                if not self._had_error:
                    self._set_job_status("success", touch_run=False)
            except Exception:  # noqa: BLE001
                pass
            if self.lock_conn is not None:
                try:
                    self.lock_conn.execute(
                        text("SELECT pg_advisory_unlock(hashtext(:k))"),
                        {"k": f"sync_job:{self.job_id}"},
                    )
                    self.lock_conn.commit()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    self.lock_conn.close()
                except Exception:  # noqa: BLE001
                    pass
            logger.info("[cdc] job %s 已停止", self.job_key)

    # ---------- 单次监听会话 ----------

    def _run_session(self, spec: _JobSpec) -> None:
        cls = registry.get(spec.source_type)
        if "cdc" not in getattr(cls, "supported_modes", ()):
            raise ConnectorError("E_UNSUPPORTED_MODE", f"{spec.source_type} 不支持 cdc 模式")
        cfg = dict(spec.config or {})
        if spec.source_type == "mysql" and not cfg.get("server_id"):
            base = int(getattr(settings, "CDC_MYSQL_SERVER_ID_BASE", 5400) or 5400)
            cfg["server_id"] = base + (spec.id % 400)
        connector = cls(cfg, spec.secret)
        sink = self.sink_factory()
        self.connector, self.sink = connector, sink
        ch_db = resolve_ch_database(spec.target_schema)
        ch_table = spec.target_table
        field_mapping = spec.field_mapping or {}

        cursor = cdc_state.load_cursor(spec.id, spec.source_table)
        if not (cursor.get("meta_json") or {}):
            initial = connector.cdc_initial_checkpoint(spec.source_table) or {}
            cursor = {
                "cursor_key": "cdc",
                "cursor_value": checkpoint_to_text(initial),
                "meta_json": initial,
            }
            cdc_state.save_cursor(spec.id, spec.source_table, cursor)
            cdc_state.update_state(spec.id, checkpoint=initial)
            logger.info("[cdc] job %s 初始化断点 %s", spec.key, checkpoint_to_text(initial))
        self._connected_ok = True
        # 重连成功后立即恢复 running（不等下一批数据），并清除上次错误
        cdc_state.update_state(
            spec.id, status="running", last_error="", last_heartbeat_at=_now()
        )
        self._set_job_status("running", touch_run=False)
        table_ready = False
        last_hb_write = 0.0

        def on_idle() -> None:
            nonlocal last_hb_write
            mono = time.monotonic()
            if mono - last_hb_write >= 2.0:
                last_hb_write = mono
                cdc_state.update_state(spec.id, last_heartbeat_at=_now())

        stream = connector.stream_cdc(
            spec.source_table,
            cursor,
            max(100, int(spec.batch_size or 1000)),
            stop_event=self.stop_event,
            idle_callback=on_idle,
        )
        try:
            for batch in stream:
                if self.stop_event.is_set():
                    break
                if not batch.rows and not batch.meta:
                    continue
                raw_cols: list[ColumnSpec] = list(batch.columns)
                if not raw_cols:
                    raw_cols = connector.discover_schema(spec.source_table)
                mapped_cols = [
                    replace(c, name=field_mapping.get(c.name, c.name)) for c in raw_cols
                ]
                ops = list(getattr(batch, "ops", []) or [])
                upsert_rows, delete_rows = split_batch_rows(batch.rows, ops)
                upserts = map_batch_rows(upsert_rows, field_mapping)
                deletes = map_batch_rows(delete_rows, field_mapping)

                if not table_ready:
                    drift = sink.ensure_table(ch_db, ch_table, mapped_cols)
                    if isinstance(drift, dict) and (
                        drift.get("added") or drift.get("extra") or drift.get("incompatible")
                    ):
                        logger.info("[cdc] job %s ODS 结构检查: %s", spec.key, drift)
                    table_ready = True

                batch_id = f"cdc:{spec.id}:{uuid.uuid4().hex[:12]}"
                if upserts:
                    self._insert_with_retry(
                        sink, ch_db, ch_table, mapped_cols, upserts, batch_id, spec.source_table
                    )
                if deletes:
                    key_col = field_mapping.get("id", "id")
                    ids = [row.get(key_col) for row in deletes if row.get(key_col) is not None]
                    if ids:
                        sink.delete_by_ids(ch_db, ch_table, key_col, ids)
                    if len(ids) < len(deletes):
                        logger.warning(
                            "[cdc] job %s 有 %d 条删除事件缺少主键列 %s，已忽略",
                            spec.key,
                            len(deletes) - len(ids),
                            key_col,
                        )

                meta = batch.meta or cursor.get("meta_json") or {}
                if batch.meta:
                    cursor["meta_json"] = batch.meta
                cursor["cursor_key"] = "cdc"
                cursor["cursor_value"] = checkpoint_to_text(meta)
                cdc_state.save_cursor(spec.id, spec.source_table, cursor)
                lag = batch_lag_seconds(meta)
                cdc_state.record_batch(
                    spec.id,
                    total=len(batch.rows),
                    applied=len(upserts),
                    deletes=len(deletes),
                    lag_seconds=lag,
                    checkpoint=meta,
                )
                self._set_job_status("running", touch_run=True)
                if self.listener.refresher is not None and (upserts or deletes):
                    self.listener.refresher.notify(spec.id, ch_table)
                logger.info(
                    "[cdc] job %s 批次 upserts=%d deletes=%d checkpoint=%s lag=%ss",
                    spec.key,
                    len(upserts),
                    len(deletes),
                    checkpoint_to_text(meta),
                    lag,
                )
        finally:
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass
            self._close_session()

    def _insert_with_retry(
        self,
        sink: OdsSink,
        db: str,
        table: str,
        columns: list[ColumnSpec],
        rows: list[dict[str, Any]],
        batch_id: str,
        source_table: str,
    ) -> None:
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                sink.insert_batch(db, table, columns, rows, batch_id, source_table)
                return
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt == 0:
                    logger.warning("[cdc] 批次 %s 写入失败，整批重试一次: %s", batch_id, exc)
                    continue
                sink.delete_batch(db, table, batch_id)
                raise ConnectorError(
                    "E_SINK_WRITE_FAILED",
                    f"ClickHouse 写入失败（已重试一次）: {exc}",
                    retryable=True,
                ) from exc
        raise ConnectorError(
            "E_SINK_WRITE_FAILED", f"ClickHouse 写入失败: {last_exc}", retryable=True
        )

    def _close_session(self) -> None:
        connector, self.connector = self.connector, None
        if connector is not None:
            try:
                connector.close()
            except Exception:  # noqa: BLE001
                pass
        sink, self.sink = self.sink, None
        if sink is not None:
            try:
                sink.close()
            except Exception:  # noqa: BLE001
                pass

    def _set_job_status(self, status: str, *, touch_run: bool) -> None:
        db = SessionLocal()
        try:
            job = db.get(SyncJob, self.job_id)
            if job is None or job.deleted_at is not None:
                return
            job.last_status = status
            if touch_run:
                job.last_run_at = _now()
            job.updated_at = _now()
            db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
        finally:
            db.close()


class CdcListener:
    """CDC 监听进程管理器：维护每个启用 CDC 任务的守护线程。"""

    def __init__(
        self,
        *,
        enable_ads: bool | None = None,
        refresh_interval: float | None = None,
        sink_factory: Callable[[], OdsSink] | None = None,
    ) -> None:
        if enable_ads is None:
            enable_ads = bool(getattr(settings, "CDC_ADS_REFRESH_ENABLED", True))
        self.enable_ads = enable_ads
        self.refresh_interval = max(
            0.5,
            float(
                refresh_interval
                if refresh_interval is not None
                else getattr(settings, "CDC_REFRESH_JOBS_SECONDS", 3.0)
            ),
        )
        self.sink_factory = sink_factory or OdsSink
        self._workers: dict[int, _JobWorker] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.refresher: AdsRefresher | None = AdsRefresher(enabled=enable_ads)
        self._extensions_ready = False

    # ---------- 生命周期 ----------

    def start(self) -> None:
        if self.enable_ads and not self._extensions_ready:
            try:
                ensure_extension_loaded()
                self._extensions_ready = True
            except Exception as exc:  # noqa: BLE001 - 扩展加载失败不阻断 CDC
                logger.warning("[cdc] 扩展宿主加载失败，ADS 刷新将降级: %s", exc)
        if self.refresher is not None and self.refresher.enabled:
            if not self._extensions_ready:
                self.refresher.enabled = False
            else:
                self.refresher.start()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            workers = list(self._workers.values())
            self._workers.clear()
        for worker in workers:
            worker.stop()
        for worker in workers:
            worker.join(timeout=3.0)
        if self.refresher is not None:
            self.refresher.stop()
            if self.refresher.is_alive():
                self.refresher.join(timeout=2.0)

    def run_forever(self) -> None:
        self.start()
        stop_heartbeat = 0.0
        while not self._stop.is_set():
            try:
                self.reconcile_once()
            except Exception as exc:  # noqa: BLE001 - 扫描失败不退出
                logger.warning("[cdc] 扫描 CDC 任务失败: %s", str(exc)[:200])
            now_mono = time.monotonic()
            if now_mono - stop_heartbeat >= 5.0:
                stop_heartbeat = now_mono
                try:
                    with self._lock:
                        active = sum(1 for w in self._workers.values() if w.is_alive())
                    write_heartbeat(
                        "cdc_listener",
                        jobs=len(self._workers),
                        active=active,
                        ads_refresh=self.enable_ads,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[cdc] 写心跳失败: %s", exc)
            self._stop.wait(min(0.5, self.refresh_interval))

    # ---------- 任务编排 ----------

    def _enabled_cdc_jobs(self) -> list[tuple[int, str, tuple[Any, ...]]]:
        db = SessionLocal()
        try:
            jobs = (
                db.query(SyncJob)
                .filter(
                    SyncJob.deleted_at.is_(None),
                    SyncJob.enabled.is_(True),
                    SyncJob.mode == "cdc",
                )
                .order_by(SyncJob.id)
                .all()
            )
            result: list[tuple[int, str, tuple[Any, ...]]] = []
            for job in jobs:
                source = db.get(DataSource, job.source_id)
                if source is None or source.status != "active":
                    continue
                try:
                    cls = registry.get(source.source_type)
                except ConnectorError:
                    continue
                if "cdc" not in getattr(cls, "supported_modes", ()):
                    continue
                fp = (
                    source.source_type,
                    job.connection_id,
                    job.source_table,
                    job.target_schema,
                    job.target_table,
                    int(job.batch_size or 0),
                    json.dumps(job.field_mapping or {}, sort_keys=True, ensure_ascii=False),
                )
                result.append((int(job.id), job.key, fp))
            return result
        finally:
            db.close()

    def reconcile_once(self) -> None:
        desired = {job_id: (key, fp) for job_id, key, fp in self._enabled_cdc_jobs()}
        with self._lock:
            # 停掉已删除/停用/配置变更的任务线程
            for job_id, worker in list(self._workers.items()):
                target = desired.get(job_id)
                if target is None or target[1] != worker.fingerprint:
                    worker.stop()
                    self._workers.pop(job_id, None)
                    logger.info("[cdc] job %s 停止（停用/删除/配置变更）", worker.job_key)
            # 启动新任务线程
            for job_id, (job_key, fp) in desired.items():
                worker = self._workers.get(job_id)
                if worker is not None and worker.is_alive():
                    continue
                if worker is not None and not worker.is_alive():
                    self._workers.pop(job_id, None)
                new_worker = _JobWorker(self, job_id, job_key, fp)
                new_worker.sink_factory = self.sink_factory
                self._workers[job_id] = new_worker
                new_worker.start()
                logger.info("[cdc] 启动监听线程 job=%s", job_key)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            workers = {job_id: w.job_key for job_id, w in self._workers.items()}
        return {
            "workers": workers,
            "ads_refresher": (self.refresher.last_run if self.refresher is not None else {}),
        }


def main(argv: list[str] | None = None) -> int:
    enforce_prod_secret()
    parser = argparse.ArgumentParser(description="Cenkor DataHub CDC Listener")
    parser.add_argument(
        "--interval",
        type=float,
        default=None,
        help="扫描启用 CDC 任务的间隔秒（默认 CDC_REFRESH_JOBS_SECONDS）",
    )
    parser.add_argument("--no-ads", action="store_true", help="关闭写入后的 dbt/ADS 自动刷新")
    parser.add_argument(
        "--once",
        action="store_true",
        help="仅扫描并启动一轮任务，运行约 3 秒后打印状态并退出（调试用）",
    )
    args = parser.parse_args(argv)

    listener = CdcListener(enable_ads=not args.no_ads, refresh_interval=args.interval)

    def _stop(signum, frame):  # noqa: ANN001
        logger.info("[cdc] 收到停止信号 %s", signum)
        listener._stop.set()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    if args.once:
        listener.start()
        listener.reconcile_once()
        time.sleep(3.0)
        print(json.dumps(listener.snapshot(), ensure_ascii=False, default=str))
        listener.stop()
        return 0

    logger.info(
        "[cdc] CDC Listener 启动 interval=%.1fs ads_refresh=%s",
        listener.refresh_interval,
        listener.enable_ads,
    )
    try:
        listener.run_forever()
    finally:
        listener.stop()
    logger.info("[cdc] CDC Listener 已退出")
    return 0


if __name__ == "__main__":
    sys.exit(main())
