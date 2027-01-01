"""datahub-worker 入口：python -m app.worker.main [--once JOB_KEY]。

默认模式：每 5s 扫描启用中的 sync_job，按 schedule_cron（Asia/Shanghai）触发执行；
按 SYNC_MAX_CONCURRENCY 建线程池并发执行，按数据源 max_concurrency 限流（C-05）。
--once 模式：立即执行指定任务并退出（Dagster op / 脚本 / 测试使用）。
"""
from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func

from app.config import enforce_prod_secret, settings
from app.core.heartbeat import write_heartbeat
from app.db import SessionLocal
from app.models.sync import DataSource, SyncJob, SyncRun
from app.worker.cron import cron_matches
from app.worker.engine import run_sync_job

logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("datahub.worker")

_TZ = ZoneInfo(settings.TZ or "Asia/Shanghai")
_source_semaphores: dict[int, threading.Semaphore] = {}
_source_sem_lock = threading.Lock()


def _due_jobs(now: datetime, already_fired: set[tuple[int, str]]) -> list[tuple[int, str, int, int]]:
    db = SessionLocal()
    try:
        jobs = (
            db.query(SyncJob)
            .filter(
                SyncJob.enabled.is_(True),
                SyncJob.deleted_at.is_(None),
                # mode=cdc 为常驻流任务，由独立 cdc_listener 进程监听，不走 cron 轮询
                SyncJob.mode != "cdc",
            )
            .all()
        )
        source_ids = {j.source_id for j in jobs}
        source_limits = (
            {
                s.id: int(s.max_concurrency or 0)
                for s in db.query(DataSource).filter(DataSource.id.in_(source_ids)).all()
            }
            if source_ids
            else {}
        )
        minute_key = now.strftime("%Y%m%d%H%M")
        due: list[tuple[int, str, int, int]] = []
        for job in jobs:
            if (job.id, minute_key) in already_fired:
                continue
            if cron_matches(job.schedule_cron, now):
                due.append((job.id, job.key, job.source_id, source_limits.get(job.source_id, 1)))
        return due
    finally:
        db.close()


def _source_semaphore(source_id: int, limit: int) -> threading.Semaphore:
    with _source_sem_lock:
        sem = _source_semaphores.get(source_id)
        if sem is None:
            sem = threading.Semaphore(max(1, int(limit or 1)))
            _source_semaphores[source_id] = sem
        return sem


def _run_scheduled(job_id: int, job_key: str, source_id: int, source_limit: int) -> None:
    sem = _source_semaphore(source_id, source_limit)
    if not sem.acquire(blocking=False):
        logger.info("[worker] 数据源并发已满，跳过本次触发 job=%s", job_key)
        return
    try:
        result = run_sync_job(job_key, trigger_type="schedule")
        logger.info("[worker] scheduled job=%s result=%s", job_key, result.to_dict())
    except Exception as exc:  # noqa: BLE001 - 单任务异常不影响 worker 循环
        logger.exception("[worker] scheduled job=%s 执行异常: %s", job_key, exc)
    finally:
        sem.release()


def _beat() -> None:
    """写入 worker 心跳（CHK-14），附带运行中队列数。"""
    queue = 0
    db = SessionLocal()
    try:
        queue = int(
            db.query(func.count(SyncRun.id)).filter(SyncRun.status == "running").scalar() or 0
        )
    finally:
        db.close()
    write_heartbeat("worker", queue=queue)


def _load_worker_extensions() -> None:
    """Worker 不挂 HTTP 路由，仅加载已启用扩展的 on_startup 钩子（例如注册连接器）。

    分两遍走：先把**所有**已启用扩展的 backend 目录塞进 sys.path，再逐个跑钩子。
    governance / manufacturing-metrics / dashboard-studio 会跨扩展 import
    metric-engine 的模块，扩展路径没提前就位就会 No module named 'metric_engine_models'。
    """
    try:
        from pathlib import Path
        from types import SimpleNamespace

        from app.config import settings as _settings
        from app.extension.loader import _load_module
        from app.extension.manifest import load_manifest
        from app.models.extension import ExtRegistry

        db = SessionLocal()
        try:
            keys = [r.key for r in db.query(ExtRegistry).filter(ExtRegistry.status == "enabled").all()]
        finally:
            db.close()
        base = Path(_settings.extensions_path)

        candidates: list = []
        for key in keys:
            ext_dir = base / key
            if not ext_dir.is_dir():
                continue
            try:
                manifest = load_manifest(ext_dir, check_dir_name=True, core_version=_settings.version)
            except Exception as exc:  # noqa: BLE001 - 单个扩展 manifest 异常不影响 worker 启动
                logger.warning("[worker] 扩展 %s manifest 读取失败: %s", key, exc)
                continue
            backend_dir = ext_dir / "backend"
            if backend_dir.is_dir() and str(backend_dir) not in sys.path:
                sys.path.append(str(backend_dir))
            hooks_file = backend_dir / "hooks.py"
            if "on_startup" in (manifest.hooks or []) and hooks_file.is_file():
                candidates.append((key, manifest, backend_dir))

        for key, manifest, backend_dir in candidates:
            try:
                mod = _load_module(backend_dir / "hooks.py", f"datahub_worker_ext_{key.replace('-', '_')}_hooks")
                fn = getattr(mod, "on_startup", None)
                if callable(fn):
                    ctx = SimpleNamespace(
                        key=key,
                        version=manifest.version,
                        core_version=_settings.version,
                        data_dir=Path(_settings.DATA_DIR),
                        settings=_settings,
                        logger=logging.getLogger(f"[worker:extension:{key}]"),
                    )
                    fn(ctx)
                    logger.info("[worker] 已加载扩展 %s 的 on_startup 钩子", key)
            except Exception as exc:  # noqa: BLE001 - 单个扩展失败不影响 worker 启动
                logger.warning("[worker] 扩展 %s 加载失败: %s", key, exc)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[worker] 扩展钩子加载异常: %s", exc)


def main() -> int:
    enforce_prod_secret()
    _load_worker_extensions()
    parser = argparse.ArgumentParser(description="Cenkor DataHub worker")
    parser.add_argument("--once", default=None, metavar="JOB_KEY", help="立即执行单个任务并退出")
    parser.add_argument(
        "--trigger", default="manual", choices=["manual", "schedule", "retry", "dep", "backfill"]
    )
    parser.add_argument("--interval", type=float, default=5.0, help="轮询间隔秒")
    args = parser.parse_args()

    if args.once:
        result = run_sync_job(args.once, trigger_type=args.trigger)
        print(json.dumps(result.to_dict(), ensure_ascii=False))
        return 0 if result.status in ("success", "skipped") else 1

    running = True

    def _stop(signum, frame):  # noqa: ANN001
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    max_workers = max(1, int(getattr(settings, "SYNC_MAX_CONCURRENCY", 1) or 1))
    executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="sync-sched")
    logger.info(
        "[worker] started, poll_interval=%.1fs max_concurrency=%d", args.interval, max_workers
    )
    fired: set[tuple[int, str]] = set()

    def _event_pump() -> None:
        from app.services.event_delivery import dispatch_due_deliveries

        interval = max(0.3, float(getattr(settings, "EVENT_WORKER_POLL_SECONDS", 1.0) or 1.0))
        batch = max(1, min(int(getattr(settings, "EVENT_DISPATCH_BATCH", 20) or 20), 200))
        logger.info("[worker] 事件投递泵启动 interval=%.1fs batch=%d", interval, batch)
        while running:
            try:
                dispatch_due_deliveries(limit=batch)
            except Exception as exc:  # noqa: BLE001 - 泵异常不退出，持续自愈
                logger.warning("[worker] 事件投递泵异常: %s", str(exc)[:200])
            time.sleep(interval)

    pump_thread = threading.Thread(target=_event_pump, name="event-delivery-pump", daemon=True)
    pump_thread.start()

    def _export_pump() -> None:
        from app.services import export_runner

        interval = max(0.5, float(getattr(settings, "EXPORT_POLL_SECONDS", 2.0) or 2.0))
        logger.info("[worker] 异步导出泵启动 interval=%.1fs batch_rows=%d", interval, getattr(settings, "EXPORT_BATCH_ROWS", 5000))
        last_housekeep = 0.0
        while running:
            try:
                now_ts = time.time()
                if now_ts - last_housekeep >= 60.0:
                    export_runner.recover_stale_exports()
                    export_runner.cleanup_expired_exports()
                    last_housekeep = now_ts
                jid = export_runner.claim_next_export()
                if jid is not None:
                    export_runner.execute_export_job(jid)
                else:
                    time.sleep(interval)
            except Exception as exc:  # noqa: BLE001 - 导出泵异常不退出
                logger.warning("[worker] 异步导出泵异常: %s", str(exc)[:200])
                time.sleep(interval)

    export_thread = threading.Thread(target=_export_pump, name="export-job-pump", daemon=True)
    export_thread.start()
    try:
        while running:
            now = datetime.now(_TZ)
            try:
                _beat()
            except Exception as exc:  # noqa: BLE001 - 心跳失败不阻塞任务循环
                logger.warning("[worker] 心跳写入失败: %s", exc)
            try:
                due = _due_jobs(now, fired)
                minute_key = now.strftime("%Y%m%d%H%M")
                for job_id, job_key, source_id, source_limit in due:
                    fired.add((job_id, minute_key))
                    executor.submit(_run_scheduled, job_id, job_key, source_id, source_limit)
                # 清理过期的分钟去重键
                fired = {item for item in fired if item[1] >= now.strftime("%Y%m%d%H%M")}
            except Exception as exc:  # noqa: BLE001
                logger.exception("[worker] 轮询异常: %s", exc)
            time.sleep(max(args.interval, 0.5))
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
    logger.info("[worker] stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
