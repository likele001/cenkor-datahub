"""健康与自检接口。字段与部署自检 16 项（CHK-01~16）一一对应（06 篇第 2 节）。"""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import ssl
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter, Request, Response
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.config import BASE_DIR, settings
from app.core.heartbeat import read_heartbeat
from app.core.response import ok, request_trace_id
from app.extension.loader import manager

router = APIRouter(tags=["health"])
_START_TS = time.time()

#: 尚未实现的检查项统一返回 not_implemented（不允许"跳过"）
PENDING = "not_implemented"

_SCHEDULER_MAX_AGE = 120
_WORKER_MAX_AGE = 60


def _check(ok_flag: bool, detail: str) -> dict:
    return {"ok": ok_flag, "detail": detail}


def _disk_used_pct(path: str) -> int:
    target = path if os.path.isdir(path) else os.path.dirname(path) or "."
    usage = shutil.disk_usage(target)
    return int(usage.used * 100 / usage.total)


def _public_base() -> str:
    return settings.PUBLIC_BASE_URL.rstrip("/")


def _http_get(url: str, timeout: float = 5.0) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": "datahub-health/1.0"})
    try:
        with urllib.request.urlopen(
            req, timeout=timeout, context=ssl._create_unverified_context()
        ) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _safe_heartbeat(role: str) -> tuple[float | None, dict]:
    try:
        return read_heartbeat(role)
    except Exception:  # noqa: BLE001 - 自检需把异常转成未就绪
        return None, {}


def _extension_migration_dirs() -> list[tuple[str, Path]]:
    """扫描磁盘上扩展自带的 migrations/versions 目录，返回 [(扩展 key, versions 目录)]。"""
    ext_root = BASE_DIR / "extensions"
    if not ext_root.is_dir():
        return []
    found: list[tuple[str, Path]] = []
    for ext_dir in sorted(ext_root.iterdir()):
        manifest_file = ext_dir / "manifest.json"
        if not manifest_file.is_file():
            continue
        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        migrations_dir = manifest.get("migrations_dir")
        if not isinstance(migrations_dir, str) or not migrations_dir:
            continue
        versions_dir = ext_dir / migrations_dir / "versions"
        if versions_dir.is_dir() and any(versions_dir.glob("*.py")):
            found.append((str(manifest.get("key") or ext_dir.name), versions_dir))
    return found


def extension_version_table(key: str) -> str:
    """扩展独立迁移版本表：alembic_version_<key>（- 与非法字符转 _）。"""
    safe = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in key.lower())
    return f"alembic_version_{safe}"


def _script_heads(locations: list[str]) -> list[str]:
    cfg = Config(str(BASE_DIR / "migration" / "alembic.ini"))
    cfg.set_main_option("version_path_separator", "os")
    cfg.set_main_option("version_locations", os.pathsep.join(locations))
    return list(ScriptDirectory.from_config(cfg).get_heads())


def _chain_heads(extra_dir: Path | None) -> list[str]:
    """取一条链的 heads：核心 versions 或单个扩展 versions。

    核心链与每个扩展链各自独立、互不共用 head：扩展首条迁移只锚定核心的
    某个历史 revision，因此合并 locations 后会出现「核心 head + 扩展 head」；
    扩展链自己的 head 是合并 heads 去掉核心 heads 后的那一个。
    """
    core_versions = str(BASE_DIR / "migration" / "versions" / "core")
    core_heads = set(_script_heads([core_versions]))
    if extra_dir is None:
        return sorted(core_heads)
    combined = _script_heads([core_versions, str(extra_dir)])
    return sorted(h for h in combined if h not in core_heads)


def _check_pg_migration() -> dict:
    """CHK-03：PG 可连 + 每条迁移链各自单 head 且库内版本与 head 一致。

    核心（开源）链写 alembic_version；每个闭源扩展写自己的 alembic_version_<key>。
    两条链只在核心锚点 revision 处交汇，不共享 head。
    """
    ext_dirs = _extension_migration_dirs()
    try:
        engine = create_engine(
            settings.DB_URL,
            poolclass=NullPool,
            connect_args={"connect_timeout": 3},
        )
        try:
            with engine.connect() as conn:

                def rows_of(table: str) -> list[str]:
                    exists = conn.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar()
                    if exists is None:
                        return []
                    return list(conn.execute(text(f'SELECT version_num FROM "{table}"')).scalars().all())

                core_rows = rows_of("alembic_version")
                ext_rows = {key: rows_of(extension_version_table(key)) for key, _ in ext_dirs}
        finally:
            engine.dispose()
    except Exception as exc:  # noqa: BLE001 - 自检需把异常转成明细
        return _check(False, f"pg_error={type(exc).__name__}: {str(exc)[:160]}")

    details: list[str] = []
    try:
        core_heads = _chain_heads(None)
        if len(core_heads) != 1:
            return _check(False, f"core_heads={len(core_heads)} heads={','.join(core_heads) or 'none'}")
        if set(core_rows) != set(core_heads):
            return _check(False, f"core_head={core_heads[0]}, db_version={','.join(core_rows) or 'none'}")
        details.append(f"core={core_heads[0]}")

        for key, versions_dir in ext_dirs:
            heads = _chain_heads(versions_dir)
            if len(heads) != 1:
                return _check(False, f"ext={key} heads={len(heads)} {','.join(heads) or 'none'}")
            rows = ext_rows.get(key, [])
            table = extension_version_table(key)
            if not rows:
                return _check(False, f"ext={key} version_table_missing={table}")
            if set(rows) != set(heads):
                return _check(False, f"ext={key} head={heads[0]} db_version={','.join(rows)}")
            details.append(f"{key}={heads[0]}")
    except Exception as exc:  # noqa: BLE001
        return _check(False, f"alembic_error={type(exc).__name__}: {str(exc)[:160]}")

    return _check(True, "; ".join(details))


def _check_clickhouse() -> dict:
    """CHK-05：ClickHouse 可连且可写（建临时表 → 写入 → 计数 → 删除）。"""
    try:
        import clickhouse_connect

        started = time.perf_counter()
        client = clickhouse_connect.get_client(
            host=settings.CLICKHOUSE_HOST,
            port=settings.CLICKHOUSE_HTTP_PORT,
            username=settings.CLICKHOUSE_USER,
            password=settings.CLICKHOUSE_PASSWORD,
            connect_timeout=3,
            send_receive_timeout=10,
        )
        try:
            client.query("SELECT 1")
            client.command("CREATE TABLE IF NOT EXISTS datahub_ods._chk_tmp (v UInt8) ENGINE = Memory")
            client.insert("_chk_tmp", [[1]], column_names=["v"], database="datahub_ods")
            count = client.query("SELECT count() FROM datahub_ods._chk_tmp").result_rows[0][0]
            client.command("DROP TABLE IF EXISTS datahub_ods._chk_tmp")
        finally:
            client.close()
        if count != 1:
            return _check(False, f"clickhouse write mismatch count={count}")
        return _check(
            True, f"clickhouse write ok, latency_ms={int((time.perf_counter() - started) * 1000)}"
        )
    except Exception as exc:  # noqa: BLE001
        return _check(False, f"clickhouse_error={type(exc).__name__}: {str(exc)[:160]}")


def _check_minio_buckets() -> dict:
    """CHK-06：MinIO 桶 datahub-lake / datahub-backup 存在。"""
    try:
        from minio import Minio

        client = Minio(
            settings.MINIO_ENDPOINT,
            access_key=settings.MINIO_ACCESS_KEY,
            secret_key=settings.MINIO_SECRET_KEY,
            secure=settings.MINIO_SECURE,
        )
        buckets = [settings.MINIO_BUCKET_LAKE, settings.MINIO_BUCKET_BACKUP]
        missing = [b for b in buckets if not client.bucket_exists(b)]
        if missing:
            return _check(False, f"missing_buckets={','.join(missing)}")
        return _check(True, f"buckets={','.join(buckets)}")
    except Exception as exc:  # noqa: BLE001
        return _check(False, f"minio_error={type(exc).__name__}: {str(exc)[:160]}")


def _check_metric_api() -> dict:
    """CHK-07：指标 API 冒烟（output_qty 最小查询）。"""
    try:
        from app.api.v1.metrics import MetricQueryIn, execute_metric_query

        data = execute_metric_query("output_qty", MetricQueryIn(dimensions=["date"], limit=7))
        rows = int(data.get("row_count", 0))
        return _check(rows >= 0, f"metric=output_qty rows={rows}")
    except Exception as exc:  # noqa: BLE001
        return _check(False, f"metric_error={type(exc).__name__}: {str(exc)[:160]}")


def _check_data_dir_owner() -> dict:
    """CHK-09：DATA_DIR 属主与当前运行用户一致（www:www / datahub:datahub）。"""
    target = settings.DATA_DIR or "."
    if not os.path.isdir(target):
        target = os.path.dirname(target) or "."
    try:
        st = os.stat(target)
        import grp
        import pwd

        owner = f"{pwd.getpwuid(st.st_uid).pw_name}:{grp.getgrgid(st.st_gid).gr_name}"
    except Exception as exc:  # noqa: BLE001
        return _check(False, f"stat_error={type(exc).__name__}: {str(exc)[:120]}")
    geteuid = getattr(os, "geteuid", None)
    if geteuid is None:
        return _check(False, f"owner={owner} (unsupported platform)")
    return _check(st.st_uid == geteuid(), f"owner={owner}")


def _check_reverse_proxy() -> dict:
    """CHK-10：经 Nginx 反代访问 /api/v1/health 返回 200。"""
    url = f"{_public_base()}/api/v1/health"
    try:
        status, body = _http_get(url)
        payload = json.loads(body.decode("utf-8"))
        ok_flag = status == 200 and payload.get("data", {}).get("status") == "ok"
        if ok_flag:
            return _check(True, f"via nginx {status}")
        return _check(False, f"via nginx {status} body={body[:100]!r}")
    except Exception as exc:  # noqa: BLE001
        return _check(False, f"proxy_error={type(exc).__name__}: {str(exc)[:160]}")


def _check_plugin_assets() -> dict:
    """CHK-11：经 Nginx 访问 /.app-assets/<key>/plugin.js，200 且首行含版本注释。"""
    keys = sorted(k for k, r in manager.records.items() if r.status == "enabled" and r.loaded)
    if not keys:
        keys = ["core"]
    base = _public_base()
    errors: list[str] = []
    for key in keys:
        try:
            status, body = _http_get(f"{base}/.app-assets/{key}/plugin.js")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{key}:{type(exc).__name__}")
            continue
        if status != 200:
            errors.append(f"{key}:http{status}")
            continue
        first = body.decode("utf-8", "replace").splitlines()[0] if body else ""
        if not first.startswith(f"// plugin:{key}@"):
            errors.append(f"{key}:bad_header")
    if errors:
        return _check(False, "plugin.js failed: " + ",".join(errors))
    return _check(True, f"plugin.js 200, keys={','.join(keys)}")


def _ws_token() -> str | None:
    from app.core.security import create_access_token
    from app.db import SessionLocal
    from app.models.rbac import AppUser

    db = SessionLocal()
    try:
        user = (
            db.query(AppUser)
            .filter(AppUser.status == "active", AppUser.is_superuser.is_(True))
            .order_by(AppUser.id)
            .first()
        )
        if user is None:
            return None
        token, _ = create_access_token(user.id, user.username, user.is_superuser)
        return token
    finally:
        db.close()


def _check_ws_upgrade() -> dict:
    """CHK-12：经 Nginx 对 /api/ws 发起 WebSocket 升级握手，期望 101。"""
    try:
        token = _ws_token()
        if not token:
            return _check(False, "ws_token=missing_admin")
        parts = urlsplit(_public_base())
        secure = parts.scheme == "https"
        host = parts.hostname or "127.0.0.1"
        port = parts.port or (443 if secure else 80)
        base_path = parts.path.rstrip("/") if parts.path else ""
        path = f"{base_path}/api/ws?token={token}"
        key = base64.b64encode(os.urandom(16)).decode()
        host_header = host if parts.port is None else f"{host}:{port}"
        request_text = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host_header}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock = socket.create_connection((host, port), timeout=5)
        try:
            if secure:
                sock = ssl._create_unverified_context().wrap_socket(sock, server_hostname=host)
            sock.sendall(request_text.encode())
            data = sock.recv(1024).decode("latin-1", "replace")
        finally:
            sock.close()
        status_line = data.splitlines()[0] if data else ""
        if " 101 " in status_line:
            return _check(True, "ws upgrade ok")
        return _check(False, f"ws_upgrade_failed={status_line[:100]!r}")
    except Exception as exc:  # noqa: BLE001
        return _check(False, f"ws_error={type(exc).__name__}: {str(exc)[:160]}")


def _check_processes(sched_age: float | None, worker_age: float | None) -> dict:
    """CHK-01：API 在跑（本进程）+ scheduler/worker 心跳在阈值内。"""
    sched_ok = sched_age is not None and sched_age < _SCHEDULER_MAX_AGE
    worker_ok = worker_age is not None and worker_age < _WORKER_MAX_AGE
    return _check(
        sched_ok and worker_ok,
        f"api=running,scheduler={'running' if sched_ok else 'down'},worker={'running' if worker_ok else 'down'}",
    )


def _check_scheduler_heartbeat(age: float | None) -> dict:
    if age is None:
        return _check(False, "scheduler_heartbeat=missing")
    return _check(age < _SCHEDULER_MAX_AGE, f"scheduler_heartbeat_age_s={int(age)}")


def _check_worker_heartbeat(age: float | None, payload: dict) -> dict:
    if age is None:
        return _check(False, "worker_heartbeat=missing")
    queue = payload.get("queue")
    ok_flag = age < _WORKER_MAX_AGE and isinstance(queue, int)
    return _check(ok_flag, f"worker_heartbeat_age_s={int(age)}, queue={queue}")


def _check_version() -> dict:
    """CHK-15：仓库 VERSION、API 版本、前端 dist/VERSION 三者一致。"""
    root = BASE_DIR.parent
    try:
        file_ver = (root / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        file_ver = "missing"
    front_ver = "missing"
    for candidate in (
        root / "frontend" / "dist" / "VERSION",
        Path("/app/frontend/dist/VERSION"),
        Path("/usr/share/nginx/html/VERSION"),
    ):
        try:
            front_ver = candidate.read_text(encoding="utf-8").strip()
            break
        except OSError:
            continue
    ok_flag = file_ver == settings.version == front_ver
    return _check(ok_flag, f"VERSION={file_ver} api={settings.version} frontend={front_ver}")


def _check_timezone() -> dict:
    """CHK-16：进程 TZ、PG timezone、ClickHouse timezone 均为 Asia/Shanghai。"""
    tz = os.environ.get("TZ", settings.TZ)
    db_tz = "unknown"
    try:
        engine = create_engine(
            settings.DB_URL, poolclass=NullPool, connect_args={"connect_timeout": 3}
        )
        try:
            with engine.connect() as conn:
                db_tz = str(conn.execute(text("SHOW timezone")).scalar() or "unknown")
        finally:
            engine.dispose()
    except Exception as exc:  # noqa: BLE001
        db_tz = f"error:{type(exc).__name__}"

    ch_tz = "unknown"
    try:
        import clickhouse_connect

        client = clickhouse_connect.get_client(
            host=settings.CLICKHOUSE_HOST,
            port=settings.CLICKHOUSE_HTTP_PORT,
            username=settings.CLICKHOUSE_USER,
            password=settings.CLICKHOUSE_PASSWORD,
            connect_timeout=3,
            send_receive_timeout=5,
        )
        try:
            ch_tz = str(client.query("SELECT timezone()").result_rows[0][0])
        finally:
            client.close()
    except Exception as exc:  # noqa: BLE001
        ch_tz = f"error:{type(exc).__name__}"

    ok_flag = tz == db_tz == ch_tz == "Asia/Shanghai"
    return _check(ok_flag, f"tz={tz} db_tz={db_tz} ch_tz={ch_tz}")


@router.get("/health")
def health() -> dict:
    return ok(
        {
            "status": "ok",
            "version": settings.version,
            "uptime_seconds": int(time.time() - _START_TS),
            "env": settings.APP_ENV,
        }
    )


@router.get("/health/deep")
def health_deep(request: Request, response: Response) -> dict:
    trace_id = request_trace_id(request)
    tz = os.environ.get("TZ", settings.TZ)
    sched_age, _ = _safe_heartbeat("scheduler")
    worker_age, worker_payload = _safe_heartbeat("worker")
    disk_pct = _disk_used_pct(settings.DATA_DIR or ".")
    checks: dict[str, dict] = {
        "CHK-01": _check_processes(sched_age, worker_age),
        "CHK-02": _check(True, "health 200"),
        "CHK-03": _check_pg_migration(),  # PG 连接 + alembic 单 head
        "CHK-04": _check(*manager.chk04()),  # 扩展加载数 vs 登记数
        "CHK-05": _check_clickhouse(),  # ClickHouse 可写
        "CHK-06": _check_minio_buckets(),  # MinIO 桶存在
        "CHK-07": _check_metric_api(),  # 指标 API 冒烟
        "CHK-08": _check(disk_pct < 85, f"disk_used_pct={disk_pct}"),
        "CHK-09": _check_data_dir_owner(),  # 目录属主
        "CHK-10": _check_reverse_proxy(),  # 经 Nginx 反代可达
        "CHK-11": _check_plugin_assets(),  # /.app-assets 可达
        "CHK-12": _check_ws_upgrade(),  # WebSocket 升级
        "CHK-13": _check_scheduler_heartbeat(sched_age),  # 调度心跳
        "CHK-14": _check_worker_heartbeat(worker_age, worker_payload),  # worker 心跳
        "CHK-15": _check_version(),  # 版本一致
        "CHK-16": _check_timezone(),  # 时区一致
    }
    all_ok = all(c["ok"] for c in checks.values())
    if not all_ok:
        response.status_code = 503
    return ok({"version": settings.version, "checks": checks, "all_ok": all_ok}, trace_id=trace_id)
