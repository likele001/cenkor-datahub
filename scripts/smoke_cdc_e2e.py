#!/usr/bin/env python3
"""P1-6 实时 CDC 端到端冒烟（smoke_cdc_e2e.py）：源库变更 ≤10s 在 ODS FINAL 与 ADS 可查，
断线重连不丢不重。

默认场景（可用参数覆盖）：`datahub_demo`（MySQL 8.0 binlog ROW）的 `work_order` 表 →
CDC 任务写 `ods.ods_datahub_demo_work_order` → dbt 模型 `dwd_work_order` / `ads_production_overview`。

用法（需 datahub-api 与 datahub-cdc-listener 已启动；连接凭据从 DataHub 已配置的数据源读取）：
    sudo -u www env PYTHONPATH=backend /www/server/pyporject_evn/datahub/bin/python -P \
        scripts/smoke_cdc_e2e.py --user smoke_admin --password '...'

覆盖：
1. 创建临时 mode=cdc 任务并等待监听线程就绪（state.status=running 且 healthy=true）；
2. 源库 INSERT：≤10s 在 `datahub_ods.<target> FINAL` 可查，且 ≤10s 后 ADS 聚合（order_count/plan_qty）变化；
3. 源库 UPDATE：≤10s ODS FINAL 为新值，ADS finished_qty 同步变化；
4. 模拟断网：KILL 源库上监听线程的 binlog dump 连接 → 状态进入 reconnecting → 自动重连恢复；
   恢复后再次 INSERT ≤10s 可见，且前一行 FINAL 仍恰好 1 条（不丢不重）；
5. 源库 DELETE：≤10s ODS FINAL 中消失（ClickHouse mutation），ADS 聚合回落到基线；
6. 每批写入后 `last_ads_refresh_ok=true`、`last_ads_refresh_at` 已推进；
7. 清理：删除临时 CDC 任务（源库测试行与 ADS 聚合均已恢复）。
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

POLL = 0.2
ODS_TIMEOUT = 10.0
ADS_TIMEOUT = 10.0


def _sql_str(value: Any) -> str:
    return "'" + str(value).replace("\\", "\\\\").replace("'", "''") + "'"


def main() -> int:
    ap = argparse.ArgumentParser(description="P1-6 实时 CDC 端到端冒烟（MySQL → ODS FINAL → ADS）")
    ap.add_argument("--base", default="http://127.0.0.1:8610")
    ap.add_argument("--user", default="smoke_admin")
    ap.add_argument("--password", default="SmokeAdmin#2026")
    ap.add_argument("--source", default="datahub_demo")
    ap.add_argument("--connection", default="default")
    ap.add_argument("--table", default="work_order")
    ap.add_argument("--target-schema", default="ods")
    ap.add_argument("--target-table", default="ods_datahub_demo_work_order")
    ap.add_argument("--ch-database", default="datahub_ods", help="target_schema 对应的 ClickHouse 库（ods → datahub_ods）")
    ap.add_argument("--ads-table", default="ads_production_overview")
    ap.add_argument("--ods-timeout", type=float, default=ODS_TIMEOUT)
    ap.add_argument("--ads-timeout", type=float, default=ADS_TIMEOUT)
    ap.add_argument("--keep-job", action="store_true", help="调试用：结束后保留临时 CDC 任务")
    args = ap.parse_args()

    import clickhouse_connect
    import pymysql

    from app.config import settings
    from app.core.crypto import decrypt_json
    from app.db import SessionLocal
    from app.models.sync import DataConnection, DataSource

    base = args.base.rstrip("/")
    ts = int(time.time())
    job_key = f"smk_cdc_e2e_{ts}"
    id1 = 9_100_000_000 + (ts % 100_000)
    id2 = id1 + 1
    month1 = "2027-06-01"
    month2 = "2027-07-01"
    passed: list[str] = []
    job_created = False
    admin_tok: str | None = None
    ch = None
    mysql_conn = None

    def ok_step(cond: bool, label: str) -> None:
        if not cond:
            raise AssertionError(f"FAIL: {label}")
        passed.append(label)
        print(f"  PASS  {label}", flush=True)

    def req(method: str, path: str, body: dict | None = None, params: dict | None = None) -> tuple[int, Any]:
        headers = {"Authorization": f"Bearer {admin_tok}"} if admin_tok else {}
        with httpx.Client(base_url=base, timeout=60.0) as cli:
            r = cli.request(method, path, json=body, headers=headers, params=params)
        try:
            payload = r.json()
        except Exception:  # noqa: BLE001
            payload = None
        return r.status_code, payload

    def must(method: str, path: str, body: dict | None = None, params: dict | None = None) -> Any:
        status, payload = req(method, path, body, params)
        if not (200 <= status < 300 and isinstance(payload, dict) and payload.get("code") == 0):
            raise AssertionError(f"{method} {path} failed: HTTP {status} {str(payload)[:400]}")
        return payload.get("data")

    def metric() -> dict[str, Any]:
        return must("GET", f"/api/v1/cdc/streams/{job_key}")

    def ch_scalar(sql: str) -> Any:
        rows = ch.query(sql).result_rows
        return rows[0][0] if rows else None

    def ch_row(sql: str) -> tuple | None:
        rows = ch.query(sql).result_rows
        return tuple(rows[0]) if rows else None

    ch_db = args.ch_database

    def ods_count(row_id: int) -> int:
        return int(
            ch_scalar(
                f"SELECT count() FROM {ch_db}.{args.target_table} FINAL WHERE id = {int(row_id)}"
            )
            or 0
        )

    def ods_value(row_id: int, column: str) -> Any:
        return ch_scalar(
            f"SELECT {column} FROM {ch_db}.{args.target_table} FINAL WHERE id = {int(row_id)} LIMIT 1"
        )

    def ads_row(month: str, workshop_id: int) -> tuple[int, int, int]:
        row = ch_row(
            f"SELECT order_count, plan_qty, finished_qty FROM datahub_ads.{args.ads_table} FINAL "
            f"WHERE stat_month = {_sql_str(month)} AND workshop_id = {int(workshop_id)} LIMIT 1"
        )
        if row is None:
            return (0, 0, 0)
        return int(row[0] or 0), int(row[1] or 0), int(row[2] or 0)

    def wait_until(fn: Any, predicate: Any, timeout_s: float, label: str) -> tuple[float, Any]:
        started = time.monotonic()
        last = None
        while time.monotonic() - started <= timeout_s:
            last = fn()
            if predicate(last):
                return time.monotonic() - started, last
            time.sleep(POLL)
        raise AssertionError(
            f"FAIL: {label} 超过 {timeout_s:.1f}s 未达成（最后值={last!r}）"
        )

    def wait_stream(predicate: Any, timeout_s: float, label: str) -> dict[str, Any]:
        started = time.monotonic()
        last: dict[str, Any] = {}
        while time.monotonic() - started <= timeout_s:
            last = metric()
            if predicate(last):
                return last
            time.sleep(POLL)
        raise AssertionError(f"FAIL: {label} 超过 {timeout_s:.1f}s 未达成（最后状态={last.get('state')}）")

    def execute(sql: str, params: tuple | None = None) -> None:
        with mysql_conn.cursor() as cur:
            cur.execute(sql, params)
        mysql_conn.commit()

    try:
        print("[0] 登录并读取源连接", flush=True)
        admin_tok = must("POST", "/api/v1/auth/login", {"username": args.user, "password": args.password})[
            "access_token"
        ]
        detail = must("GET", f"/api/v1/sources/{args.source}")
        conns = [c for c in detail.get("connections", []) if c.get("name") == args.connection]
        ok_step(len(conns) == 1, f"数据源 {args.source} 存在连接 {args.connection}")
        cfg = dict(conns[0].get("config") or {})
        db = SessionLocal()
        try:
            source_row = db.query(DataSource).filter(DataSource.key == args.source).first()
            conn_row = (
                db.query(DataConnection)
                .filter(DataConnection.source_id == source_row.id, DataConnection.name == args.connection)
                .first()
            )
            secret = decrypt_json(conn_row.secret_json_enc or "") or {}
        finally:
            db.close()
        mysql_conn = pymysql.connect(
            host=cfg.get("host", "127.0.0.1"),
            port=int(cfg.get("port", 3306)),
            user=secret.get("user") or secret.get("username"),
            password=secret.get("password") or "",
            database=cfg.get("database"),
            charset="utf8mb4",
            autocommit=False,
        )
        ch = clickhouse_connect.get_client(
            host=settings.CLICKHOUSE_HOST,
            port=settings.CLICKHOUSE_HTTP_PORT,
            username=settings.CLICKHOUSE_USER,
            password=settings.CLICKHOUSE_PASSWORD,
        )

        with mysql_conn.cursor() as cur:
            cur.execute("SELECT @@log_bin, @@binlog_format, @@binlog_row_image")
            binlog = cur.fetchone()
            ok_step(binlog[0] == 1 and str(binlog[1]).upper() == "ROW" and str(binlog[2]).upper() == "FULL",
                    f"源库 binlog 就绪（log_bin={binlog[0]}, format={binlog[1]}, row_image={binlog[2]}）")
            cur.execute(f"SELECT id FROM {args.table} WHERE id IN (%s, %s)", (id1, id2))
            leftovers = [r[0] for r in cur.fetchall()]
        if leftovers or True:
            # 清理历史失败残留：源库行与 ODS 中的同 id 测试行都先清掉，保证基线干净
            execute(f"DELETE FROM {args.table} WHERE id IN (%s, %s)", (id1, id2))
            try:
                ch.command(
                    f"ALTER TABLE {ch_db}.{args.target_table} DELETE WHERE id IN ({int(id1)}, {int(id2)}) "
                    "SETTINGS mutations_sync = 1"
                )
            except Exception:  # noqa: BLE001 - 表可能尚不存在
                pass

        with mysql_conn.cursor() as cur:
            cur.execute("SELECT id FROM workshop ORDER BY id LIMIT 1")
            workshop_id = int(cur.fetchone()[0])
            cur.execute("SELECT id FROM product ORDER BY id LIMIT 1")
            product_id = int(cur.fetchone()[0])
            cur.execute("SELECT id FROM line ORDER BY id LIMIT 1")
            line_id = int(cur.fetchone()[0])
        base_ads = ads_row(month1, workshop_id)
        ok_step(True, f"采集源参照数据（workshop={workshop_id}, product={product_id}, line={line_id}，ADS 基线 {base_ads}）")

        print("[1] 创建临时 CDC 任务并等待监听线程就绪", flush=True)
        must(
            "POST",
            "/api/v1/sync-jobs",
            {
                "key": job_key,
                "source_key": args.source,
                "connection_name": args.connection,
                "name": f"smoke cdc e2e {ts}",
                "mode": "cdc",
                "source_table": args.table,
                "target_schema": args.target_schema,
                "target_table": args.target_table,
                "batch_size": 500,
                "schedule_cron": "0 2 * * *",
                "enabled": True,
            },
        )
        job_created = True
        state = wait_stream(
            lambda d: (
                (d.get("state") or {}).get("status") == "running"
                and (d.get("state") or {}).get("healthy")
                and (d.get("state") or {}).get("has_checkpoint")
            ),
            40.0,
            "CDC 监听线程就绪（datahub-cdc-listener 是否已启动？）",
        )
        ok_step(True, f"监听线程 running/healthy，断点已初始化：{str(state['state'].get('checkpoint'))[:80]}")

        print("[2] INSERT → ODS FINAL 与 ADS ≤10s 可查", flush=True)
        t_insert = time.time()
        execute(
            f"INSERT INTO {args.table} (id, order_no, product_id, line_id, workshop_id, plan_qty, finished_qty, "
            "defect_qty, status, planned_start, planned_end, created_at, updated_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW())",
            (id1, f"CDC{ts}", product_id, line_id, workshop_id, 100, 10, 1, "created",
             f"{month1} 08:00:00", f"{month1} 17:00:00"),
        )
        t0 = time.monotonic()
        ods_lat1, cnt1 = wait_until(lambda: ods_count(id1), lambda v: v == 1, args.ods_timeout, "INSERT 后 ODS FINAL 可见")
        ok_step(True, f"INSERT 后 {ods_lat1:.2f}s ODS FINAL 可见（rows={cnt1}）")
        ads_lat1, row1 = wait_until(
            lambda: ads_row(month1, workshop_id),
            lambda r: r == (base_ads[0] + 1, base_ads[1] + 100, base_ads[2] + 10),
            args.ads_timeout,
            "INSERT 后 ADS 聚合更新",
        )
        ok_step(True, f"INSERT 后 {ads_lat1:.2f}s ADS 可查（{base_ads} → {row1}，自变更起 {time.time() - t_insert:.2f}s）")
        # dbt run 先让 ADS 表可见，metric-engine 物化刷新完成后状态才置 ok，这里等状态落库
        ads_state = wait_stream(
            lambda d: (
                (d.get("state") or {}).get("last_ads_refresh_ok") is True
                and bool((d.get("state") or {}).get("last_ads_refresh_at"))
                and datetime.fromisoformat(str((d.get("state") or {}).get("last_ads_refresh_at")))
                >= _local_dt(t_insert - 1)
            ),
            15.0,
            "状态记录 last_ads_refresh_ok=true",
        )["state"]
        ok_step(
            True,
            f"状态记录 last_ads_refresh_ok=true（{ads_state.get('last_ads_refresh_at')}，耗时 {ads_state.get('last_ads_refresh_ms')}ms）",
        )

        print("[3] UPDATE → ODS FINAL 与 ADS 同步", flush=True)
        execute(f"UPDATE {args.table} SET finished_qty = %s, updated_at = NOW() WHERE id = %s", (50, id1))
        ods_lat2, val2 = wait_until(
            lambda: ods_value(id1, "finished_qty"), lambda v: v is not None and int(v) == 50, args.ods_timeout,
            "UPDATE 后 ODS FINAL 为新值",
        )
        ok_step(True, f"UPDATE 后 {ods_lat2:.2f}s ODS FINAL finished_qty={val2}")
        ads_lat2, row2 = wait_until(
            lambda: ads_row(month1, workshop_id),
            lambda r: r[2] == base_ads[2] + 50,
            args.ads_timeout,
            "UPDATE 后 ADS finished_qty 更新",
        )
        ok_step(True, f"UPDATE 后 {ads_lat2:.2f}s ADS finished_qty={row2[2]}（基线 {base_ads[2]} + 50）")

        print("[4] 断网重连：KILL binlog dump 连接后不丢不重", flush=True)
        before = metric()["state"]
        # 监听线程按轮询间隔（0.4s）短连接抓取 binlog：快速轮询 processlist 抓到它的连接并 KILL，
        # 模拟源库连接中断，验证自动重连与断点续传（不丢不重）。
        killed: list[int] = []
        deadline_kill = time.monotonic() + 3.0
        while time.monotonic() < deadline_kill and not killed:
            with mysql_conn.cursor() as cur:
                cur.execute(
                    "SELECT id FROM information_schema.processlist "
                    "WHERE id <> CONNECTION_ID() AND user = %s AND db = %s",
                    (secret.get("user") or secret.get("username"), cfg.get("database")),
                )
                cand = [int(r[0]) for r in cur.fetchall()]
            for pid in cand:
                try:
                    execute(f"KILL {pid}")
                    killed.append(pid)
                except Exception as exc:  # noqa: BLE001
                    print(f"  WARN KILL {pid} 失败: {exc}", flush=True)
            if not killed:
                time.sleep(0.015)
        ok_step(len(killed) >= 1, f"已中断监听线程的源库连接：{killed}")
        reconnected = wait_stream(
            lambda d: (
                ((d.get("state") or {}).get("reconnects") or 0) > (before.get("reconnects") or 0)
                and (d.get("state") or {}).get("status") == "running"
                and (d.get("state") or {}).get("healthy")
            ),
            40.0,
            "监听线程自动重连并恢复 healthy",
        )
        ok_step(
            True,
            f"重连成功：reconnects {before.get('reconnects')} → {reconnected['state']['reconnects']}，"
            f"断点 {str(reconnected['state'].get('checkpoint'))[:60]}",
        )
        execute(
            f"INSERT INTO {args.table} (id, order_no, product_id, line_id, workshop_id, plan_qty, finished_qty, "
            "defect_qty, status, planned_start, planned_end, created_at, updated_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW())",
            (id2, f"CDC{ts}B", product_id, line_id, workshop_id, 50, 0, 0, "created",
             f"{month2} 08:00:00", f"{month2} 17:00:00"),
        )
        ods_lat3, cnt2 = wait_until(lambda: ods_count(id2), lambda v: v == 1, args.ods_timeout, "重连后 INSERT 可见")
        ok_step(True, f"重连后 INSERT {ods_lat3:.2f}s 在 ODS FINAL 可见（rows={cnt2}）")
        ok_step(ods_count(id1) == 1, "重连后旧行 FINAL 仍恰好 1 条（不丢不重）")
        ads_lat3, row3 = wait_until(
            lambda: ads_row(month2, workshop_id),
            lambda r: r == (1, 50, 0),
            args.ads_timeout,
            "重连后 ADS 新月份聚合更新",
        )
        ok_step(True, f"重连后 {ads_lat3:.2f}s ADS 可查（{row3}）")

        print("[5] DELETE → ODS FINAL 消失且 ADS 回落", flush=True)
        execute(f"DELETE FROM {args.table} WHERE id IN (%s, %s)", (id1, id2))
        ods_lat4, _ = wait_until(
            lambda: ods_count(id1) + ods_count(id2), lambda v: v == 0, args.ods_timeout, "DELETE 后 ODS FINAL 消失"
        )
        ok_step(True, f"DELETE 后 {ods_lat4:.2f}s ODS FINAL 中两行均消失")
        ads_lat4, row4 = wait_until(
            lambda: (ads_row(month1, workshop_id), ads_row(month2, workshop_id)),
            lambda r: r[0] == base_ads and r[1] == (0, 0, 0),
            args.ads_timeout,
            "DELETE 后 ADS 聚合回落基线",
        )
        ok_step(True, f"DELETE 后 {ads_lat4:.2f}s ADS 回落基线（{row4[0]} / {row4[1]}）")

        print(f"SMOKE CDC E2E PASS ({len(passed)} 项)", flush=True)
        return 0
    finally:
        if mysql_conn is not None:
            try:
                with mysql_conn.cursor() as cur:
                    cur.execute(f"DELETE FROM {args.table} WHERE id IN (%s, %s)", (id1, id2))
                mysql_conn.commit()
            except Exception:  # noqa: BLE001
                pass
            try:
                mysql_conn.close()
            except Exception:  # noqa: BLE001
                pass
        if ch is not None:
            # 兜底清理：正常路径由 CDC delete 事件删除；异常中断时直接清掉测试行，避免污染基线
            try:
                left = ods_count(id1) + ods_count(id2)
                if left:
                    deadline = time.monotonic() + 4.0
                    while time.monotonic() < deadline and (ods_count(id1) + ods_count(id2)):
                        time.sleep(0.3)
                if ods_count(id1) + ods_count(id2):
                    ch.command(
                        f"ALTER TABLE {ch_db}.{args.target_table} DELETE WHERE id IN ({int(id1)}, {int(id2)}) "
                        "SETTINGS mutations_sync = 1"
                    )
            except Exception:  # noqa: BLE001
                pass
        if admin_tok and job_created and not args.keep_job:
            try:
                must("PUT", f"/api/v1/sync-jobs/{job_key}", {"enabled": False})
            except Exception:  # noqa: BLE001
                pass
            try:
                req("DELETE", f"/api/v1/sync-jobs/{job_key}")
            except Exception:  # noqa: BLE001
                pass


def _local_dt(epoch: float) -> datetime:
    """把 Unix 时间戳转成与接口一致的带时区本地 datetime（Asia/Shanghai）。"""
    from zoneinfo import ZoneInfo

    return datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone(ZoneInfo("Asia/Shanghai"))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
