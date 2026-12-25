"""CDC 写入后的 ADS 近实时刷新（P1-6）。

CDC 批次写入 ODS 后，去抖动合并短时间内的事件，依次执行：
1) `dbt run`（仅模型，4 线程并行）重建 DWD → DWS → ADS 模型，跳过数据测试以压缩延迟
   （数据测试仍由 Dagster 定时任务执行 ``dbt build``）；
2) 调用闭源 metric-engine `refresh_all_materialized_datasets()` 刷新物化数据集。
刷新失败只记录状态与日志，不阻断 CDC 数据入 ODS。
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import text

from app.config import settings
from app.db import engine as db_engine
from app.cdc import state as cdc_state

logger = logging.getLogger("datahub.cdc.ads")

_REPO_ROOT = Path(__file__).resolve().parents[3]
_LOCK_NAME = "cdc_ads_refresh"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_extension_loaded() -> Any:
    """在独立进程（cdc_listener）里加载扩展宿主，供 ADS 刷新调用 metric-engine。"""
    from app.extension.loader import manager

    if manager.records:
        return manager
    from fastapi import FastAPI

    manager.startup(FastAPI())
    return manager


def _dbt_project_dir() -> Path:
    return _REPO_ROOT / "dbt"


def _dbt_bin() -> str:
    found = shutil.which("dbt")
    if found:
        return found
    candidate = Path(sys.executable).parent / "dbt"
    if candidate.is_file():
        return str(candidate)
    raise RuntimeError("未找到 dbt 可执行文件，请确认已安装 dbt-core 与 dbt-clickhouse")


def _dbt_env() -> dict[str, str]:
    profiles = Path(settings.DBT_PROFILES_DIR or "./data/dbt")
    if not profiles.is_absolute():
        cand = _REPO_ROOT / profiles
        profiles = cand if cand.exists() else (_REPO_ROOT / "backend" / profiles)
    env = os.environ.copy()
    env.update(
        {
            "CLICKHOUSE_HOST": settings.CLICKHOUSE_HOST,
            "CLICKHOUSE_HTTP_PORT": str(settings.CLICKHOUSE_HTTP_PORT),
            "CLICKHOUSE_USER": settings.CLICKHOUSE_USER,
            "CLICKHOUSE_PASSWORD": settings.CLICKHOUSE_PASSWORD,
            "DBT_PROFILES_DIR": str(profiles),
            "DBT_TARGET": settings.DBT_TARGET,
            "TZ": settings.TZ,
        }
    )
    return env


def run_dbt_build(timeout: int | None = None) -> dict[str, Any]:
    project_dir = _dbt_project_dir()
    if not project_dir.is_dir():
        raise RuntimeError(f"dbt 项目目录不存在: {project_dir}")
    limit = int(timeout or getattr(settings, "CDC_DBT_TIMEOUT_SECONDS", 120) or 120)
    proc = subprocess.run(
        [_dbt_bin(), "run", "--threads", "4", "--no-use-colors"],
        cwd=str(project_dir),
        env=_dbt_env(),
        capture_output=True,
        text=True,
        timeout=limit,
    )
    tail = "\n".join(proc.stdout.strip().splitlines()[-6:])
    return {"returncode": proc.returncode, "tail": tail, "stderr": proc.stderr[-1000:]}


def _metric_engine_ready() -> bool:
    from app.extension.loader import manager

    rec = manager.records.get("metric-engine")
    return bool(rec is not None and rec.status == "enabled" and rec.loaded)


class AdsRefresher(threading.Thread):
    """后台 ADS 刷新线程：去抖动 + 最小间隔 + PG advisory lock 单实例执行。"""

    def __init__(self, *, enabled: bool = True) -> None:
        super().__init__(daemon=True, name="cdc-ads-refresh")
        self.enabled = enabled
        self._cond = threading.Condition()
        self._dirty_jobs: set[int] = set()
        self._dirty_tables: set[str] = set()
        self._seq = 0
        self._stop = threading.Event()
        self._last_finished = 0.0
        self.last_run: dict[str, Any] = {}

    def notify(self, job_id: int, source_table: str = "") -> None:
        if not self.enabled:
            return
        with self._cond:
            self._dirty_jobs.add(int(job_id))
            if source_table:
                self._dirty_tables.add(str(source_table))
            self._seq += 1
            self._cond.notify_all()

    def stop(self) -> None:
        self._stop.set()
        with self._cond:
            self._cond.notify_all()

    def run(self) -> None:  # noqa: D401
        if not self.enabled:
            return
        while not self._stop.is_set():
            with self._cond:
                while not self._dirty_jobs and not self._stop.is_set():
                    self._cond.wait(0.5)
                if self._stop.is_set():
                    break
                debounce = max(0.05, float(getattr(settings, "CDC_ADS_DEBOUNCE_SECONDS", 0.3) or 0.3))
                # 去抖动：以 _seq 判断等待期间是否又有新批次通知，有则顺延窗口
                seen_seq = self._seq
                deadline = time.monotonic() + debounce
                while not self._stop.is_set():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._cond.wait(remaining)
                    if self._seq != seen_seq:
                        seen_seq = self._seq
                        deadline = time.monotonic() + debounce
                jobs = sorted(self._dirty_jobs)
                tables = sorted(self._dirty_tables)
                self._dirty_jobs.clear()
                self._dirty_tables.clear()
            min_interval = max(
                0.0, float(getattr(settings, "CDC_ADS_MIN_INTERVAL_SECONDS", 1.0) or 0.0)
            )
            wait = self._last_finished + min_interval - time.monotonic()
            if wait > 0 and self._stop.wait(wait):
                break
            self._run_once(jobs, tables)

    def _requeue(self, jobs: list[int], tables: list[str]) -> None:
        with self._cond:
            self._dirty_jobs.update(jobs)
            self._dirty_tables.update(tables)
            self._cond.notify_all()

    def _mark(self, jobs: list[int], *, ok: bool, ms: int, error: str) -> None:
        for jid in jobs:
            cdc_state.update_state(
                jid,
                last_ads_refresh_at=_now(),
                last_ads_refresh_ok=ok,
                last_ads_refresh_ms=ms,
                last_ads_refresh_error=error[:500],
            )

    def _run_once(self, jobs: list[int], tables: list[str]) -> None:
        started = time.monotonic()
        lock_conn = None
        acquired = False
        try:
            if not _metric_engine_ready():
                ms = int((time.monotonic() - started) * 1000)
                self._mark(jobs, ok=False, ms=ms, error="metric-engine 未启用，跳过 ADS 刷新")
                self.last_run = {"at": _now().isoformat(), "ok": False, "error": "metric-engine disabled"}
                logger.warning("[cdc] metric-engine 未启用，跳过 ADS 刷新（仅 ODS 实时）")
                return
            lock_conn = db_engine.connect()
            got = lock_conn.execute(
                text("SELECT pg_try_advisory_lock(hashtext(:k))"), {"k": _LOCK_NAME}
            ).scalar()
            lock_conn.commit()
            if not got:
                self._requeue(jobs, tables)
                return
            acquired = True
            dbt_result = run_dbt_build()
            if dbt_result["returncode"] != 0:
                raise RuntimeError(
                    f"dbt build 失败(exit={dbt_result['returncode']}): {dbt_result['stderr'] or dbt_result['tail']}"
                )
            from app.api.v1.datasets import execute_ads_refresh_all

            ads = execute_ads_refresh_all()
            failed = ads.get("failed") or []
            ok = not failed
            error = "" if ok else json.dumps(failed, ensure_ascii=False)[:500]
            ms = int((time.monotonic() - started) * 1000)
            self._mark(jobs, ok=ok, ms=ms, error=error)
            self.last_run = {
                "at": _now().isoformat(),
                "ok": ok,
                "ms": ms,
                "tables": tables,
                "refreshed": ads.get("refreshed"),
                "failed": failed,
                "error": error,
            }
            logger.info(
                "[cdc] ADS 刷新完成 ok=%s refreshed=%s ms=%d tables=%s",
                ok,
                ads.get("refreshed"),
                ms,
                tables,
            )
        except Exception as exc:  # noqa: BLE001 - 刷新失败不影响 CDC 写入
            ms = int((time.monotonic() - started) * 1000)
            err = f"{type(exc).__name__}: {exc}"
            self._mark(jobs, ok=False, ms=ms, error=err)
            self.last_run = {"at": _now().isoformat(), "ok": False, "ms": ms, "error": err}
            logger.warning("[cdc] ADS 刷新异常: %s", err[:300])
        finally:
            self._last_finished = time.monotonic()
            if acquired and lock_conn is not None:
                try:
                    lock_conn.execute(
                        text("SELECT pg_advisory_unlock(hashtext(:k))"), {"k": _LOCK_NAME}
                    )
                    lock_conn.commit()
                except Exception:  # noqa: BLE001
                    pass
            if lock_conn is not None:
                try:
                    lock_conn.close()
                except Exception:  # noqa: BLE001
                    pass
