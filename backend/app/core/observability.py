"""系统指标采集（C-01）：进程/内存/磁盘/心跳/PG 任务统计/组件探活，输出 Prometheus 文本。"""
from __future__ import annotations

import logging
import os
import shutil
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.config import settings
from app.core.heartbeat import read_heartbeat
from app.core.metrics import REGISTRY, render_gauges

logger = logging.getLogger("datahub.observability")

_PROCESS_START = time.time()


def _section(name: str, help_text: str, samples: list[tuple[dict[str, object], float | int | None]]) -> str:
    return render_gauges(name, help_text, samples)


# ── 进程与系统 ───────────────────────────────────────────────────────────────

def _read_meminfo() -> dict[str, int]:
    values: dict[str, int] = {}
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2 and parts[0].endswith(":"):
                    try:
                        values[parts[0][:-1]] = int(parts[1]) * 1024
                    except ValueError:
                        continue
    except OSError:
        return {}
    return values


def _read_process_rss() -> tuple[int | None, int | None]:
    """返回 (resident_bytes, virtual_bytes)，非 Linux 返回 (None, None)。"""
    try:
        page_size = os.sysconf("SC_PAGE_SIZE")
        with open("/proc/self/statm", "r", encoding="utf-8") as fh:
            parts = fh.read().split()
        virtual = int(parts[0]) * page_size
        resident = int(parts[1]) * page_size
        return resident, virtual
    except (OSError, ValueError, AttributeError):
        return None, None


def _read_process_cpu_seconds() -> float | None:
    try:
        import resource

        usage = resource.getrusage(resource.RUSAGE_SELF)
        return float(usage.ru_utime + usage.ru_stime)
    except Exception:  # noqa: BLE001 - Windows 无 resource
        return None


def _read_open_fds() -> int | None:
    try:
        return len(os.listdir("/proc/self/fd"))
    except OSError:
        return None


def _render_runtime() -> str:
    blocks: list[str] = []
    blocks.append(
        _section(
            "datahub_info",
            "DataHub build info.",
            [
                (
                    {"version": settings.version, "env": settings.APP_ENV},
                    1,
                )
            ],
        )
    )
    blocks.append(_section("datahub_up", "API process is up.", [({}, 1)]))
    blocks.append(
        _section(
            "datahub_uptime_seconds",
            "API process uptime in seconds.",
            [({}, int(max(time.time() - _PROCESS_START, 0)))],
        )
    )

    resident, virtual = _read_process_rss()
    blocks.append(
        _section(
            "datahub_process_resident_memory_bytes",
            "Resident memory size of the API process.",
            [({}, resident)],
        )
    )
    blocks.append(
        _section(
            "datahub_process_virtual_memory_bytes",
            "Virtual memory size of the API process.",
            [({}, virtual)],
        )
    )
    blocks.append(
        _section(
            "datahub_process_cpu_seconds_total",
            "Total user and system CPU time spent in seconds.",
            [({}, _read_process_cpu_seconds())],
        )
    )
    blocks.append(
        _section(
            "datahub_process_open_fds",
            "Number of open file descriptors of the API process.",
            [({}, _read_open_fds())],
        )
    )

    mem = _read_meminfo()
    total = mem.get("MemTotal")
    available = mem.get("MemAvailable")
    avail_pct = None
    if total and available is not None:
        avail_pct = available * 100.0 / total
    blocks.append(
        _section("datahub_memory_total_bytes", "Host total memory in bytes.", [({}, total)])
    )
    blocks.append(
        _section(
            "datahub_memory_available_bytes",
            "Host available memory in bytes (MemAvailable).",
            [({}, available)],
        )
    )
    blocks.append(
        _section(
            "datahub_memory_available_percent",
            "Host available memory percentage.",
            [({}, avail_pct)],
        )
    )

    disk_path = settings.DATA_DIR or "."
    target = disk_path if os.path.isdir(disk_path) else (os.path.dirname(disk_path) or ".")
    try:
        usage = shutil.disk_usage(target)
        disk_samples = [
            ({"path": target}, usage.used),
        ]
        disk_total = usage.total
        disk_pct = usage.used * 100.0 / usage.total if usage.total else None
    except OSError:
        disk_samples = []
        disk_total = None
        disk_pct = None
    blocks.append(
        _section(
            "datahub_disk_used_bytes",
            "Disk used bytes on DATA_DIR filesystem.",
            disk_samples,
        )
    )
    blocks.append(
        _section(
            "datahub_disk_total_bytes",
            "Disk total bytes on DATA_DIR filesystem.",
            [({"path": target}, disk_total)] if disk_total is not None else [],
        )
    )
    blocks.append(
        _section(
            "datahub_disk_used_percent",
            "Disk used percentage on DATA_DIR filesystem.",
            [({"path": target}, disk_pct)] if disk_pct is not None else [],
        )
    )

    heartbeat_rows: list[tuple[dict[str, object], float | int | None]] = []
    queue_value: int | None = None
    for role in ("scheduler", "worker"):
        try:
            age, payload = read_heartbeat(role)
        except Exception:  # noqa: BLE001 - 心跳读失败按缺失输出
            age, payload = None, {}
        heartbeat_rows.append(({"role": role}, -1 if age is None else age))
        if role == "worker" and isinstance(payload.get("queue"), int):
            queue_value = payload["queue"]
    blocks.append(
        _section(
            "datahub_heartbeat_age_seconds",
            "Seconds since last heartbeat (-1 when missing).",
            heartbeat_rows,
        )
    )
    blocks.append(
        _section(
            "datahub_worker_queue",
            "Running sync runs reported by worker heartbeat.",
            [({}, queue_value)],
        )
    )
    return "".join(b for b in blocks if b)


# ── 数据库任务统计 ───────────────────────────────────────────────────────────

def _render_db() -> str:
    engine = None
    try:
        engine = create_engine(
            settings.DB_URL, poolclass=NullPool, connect_args={"connect_timeout": 2}
        )
        with engine.connect() as conn:
            jobs_total = conn.execute(
                text("SELECT count(*) FROM sync_job WHERE deleted_at IS NULL")
            ).scalar() or 0
            jobs_enabled = conn.execute(
                text("SELECT count(*) FROM sync_job WHERE deleted_at IS NULL AND enabled")
            ).scalar() or 0
            last_status_rows = conn.execute(
                text(
                    "SELECT last_status, count(*) FROM sync_job "
                    "WHERE deleted_at IS NULL GROUP BY last_status"
                )
            ).all()
            run_rows = conn.execute(
                text("SELECT status, count(*) FROM sync_run GROUP BY status")
            ).all()
            alerts_open = 0
            has_alert = conn.execute(text("SELECT to_regclass('sync_alert')")).scalar()
            if has_alert:
                alerts_open = conn.execute(
                    text("SELECT count(*) FROM sync_alert WHERE status = 'firing'")
                ).scalar() or 0
            last_success_rows = conn.execute(
                text(
                    "SELECT j.key, max(r.finished_at) FROM sync_job j "
                    "JOIN sync_run r ON r.job_id = j.id AND r.status = 'success' "
                    "WHERE j.deleted_at IS NULL GROUP BY j.key ORDER BY j.key LIMIT 200"
                )
            ).all()
    except Exception as exc:  # noqa: BLE001 - 指标采集失败不影响 /metrics 输出
        logger.debug("metrics db snapshot failed: %s", exc)
        return ""
    finally:
        if engine is not None:
            engine.dispose()

    blocks: list[str] = []
    blocks.append(
        _section(
            "datahub_sync_jobs",
            "Sync jobs by state.",
            [
                ({"state": "total"}, jobs_total),
                ({"state": "enabled"}, jobs_enabled),
                ({"state": "disabled"}, max(int(jobs_total) - int(jobs_enabled), 0)),
            ],
        )
    )
    blocks.append(
        _section(
            "datahub_sync_job_last_status",
            "Sync jobs by last run status.",
            [({"status": str(status)}, count) for status, count in sorted(last_status_rows)],
        )
    )
    blocks.append(
        _section(
            "datahub_sync_runs",
            "Sync runs by status.",
            [({"status": str(status)}, count) for status, count in sorted(run_rows)],
        )
    )
    blocks.append(
        _section(
            "datahub_sync_alerts_open",
            "Open firing sync job alerts.",
            [({}, alerts_open)],
        )
    )
    success_samples: list[tuple[dict[str, object], float | int | None]] = []
    for job_key, finished_at in last_success_rows:
        if finished_at is None:
            continue
        if isinstance(finished_at, datetime):
            if finished_at.tzinfo is None:
                finished_at = finished_at.replace(tzinfo=timezone.utc)
            ts = finished_at.timestamp()
        else:
            continue
        success_samples.append(({"job": str(job_key)}, ts))
    blocks.append(
        _section(
            "datahub_sync_job_last_success_timestamp_seconds",
            "Unix timestamp of the last successful sync run per job.",
            success_samples,
        )
    )
    return "".join(b for b in blocks if b)


# ── 组件探活 ─────────────────────────────────────────────────────────────────

def _probe_pg() -> tuple[int, float]:
    started = time.perf_counter()
    engine = None
    try:
        engine = create_engine(
            settings.DB_URL, poolclass=NullPool, connect_args={"connect_timeout": 2}
        )
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return 1, time.perf_counter() - started
    except Exception:  # noqa: BLE001
        return 0, time.perf_counter() - started
    finally:
        if engine is not None:
            engine.dispose()


def _probe_clickhouse() -> tuple[int, float]:
    started = time.perf_counter()
    try:
        import clickhouse_connect

        client = clickhouse_connect.get_client(
            host=settings.CLICKHOUSE_HOST,
            port=settings.CLICKHOUSE_HTTP_PORT,
            username=settings.CLICKHOUSE_USER,
            password=settings.CLICKHOUSE_PASSWORD,
            connect_timeout=2,
            send_receive_timeout=3,
        )
        try:
            client.query("SELECT 1")
        finally:
            client.close()
        return 1, time.perf_counter() - started
    except Exception:  # noqa: BLE001
        return 0, time.perf_counter() - started


def _probe_minio() -> tuple[int, float]:
    started = time.perf_counter()
    endpoint = settings.MINIO_ENDPOINT or ""
    if endpoint.startswith("http://") or endpoint.startswith("https://"):
        base = endpoint.rstrip("/")
    else:
        scheme = "https" if settings.MINIO_SECURE else "http"
        base = f"{scheme}://{endpoint}"
    url = f"{base}/minio/health/live"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "datahub-metrics/1.0"})
        with urllib.request.urlopen(req, timeout=2) as resp:
            return (1 if 200 <= resp.status < 300 else 0), time.perf_counter() - started
    except Exception:  # noqa: BLE001
        return 0, time.perf_counter() - started


def _render_probes() -> str:
    probes = {
        "postgres": _probe_pg,
        "clickhouse": _probe_clickhouse,
        "minio": _probe_minio,
    }
    results: dict[str, tuple[int, float]] = {}
    with ThreadPoolExecutor(max_workers=len(probes)) as pool:
        futures = {name: pool.submit(fn) for name, fn in probes.items()}
        for name, fut in futures.items():
            try:
                results[name] = fut.result(timeout=5)
            except Exception:  # noqa: BLE001
                results[name] = (0, 0.0)
    blocks = [
        _section(
            "datahub_component_up",
            "Component liveness probe (1=up, 0=down).",
            [({"component": name}, results[name][0]) for name in sorted(results)],
        ),
        _section(
            "datahub_component_probe_duration_seconds",
            "Component liveness probe duration in seconds.",
            [({"component": name}, results[name][1]) for name in sorted(results)],
        ),
    ]
    return "".join(b for b in blocks if b)


def collect_metrics_text() -> str:
    parts = [
        REGISTRY.render(),
        _render_runtime(),
        _render_db(),
        _render_probes(),
    ]
    text = "".join(parts)
    return text if text.endswith("\n") else text + "\n"
