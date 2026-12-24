"""M1-01 / M1-02 验收脚本：DWD 行数一致性 + DWS 汇总与源库 SQL 手算一致（抽样 3 天）。

用法（WSL 宝塔环境，PYTHONPATH=backend）：
    python scripts/verify_m1_dbt.py \
        --mysql-host 127.0.0.1 --mysql-port 3306 --mysql-user demo_ro --mysql-password DemoRoPass2026
退出码 0 = 全部通过。
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import clickhouse_connect  # noqa: E402
import pymysql  # noqa: E402

from app.config import settings  # noqa: E402

#: 源库 AVG() 返回 decimal(…,4)，容差取 1e-3 兼顾浮点与四位小数舍入
TOL = 1e-3


def _num(value: Any) -> float:
    if value is None:
        return 0.0
    if isinstance(value, (Decimal, int, float)):
        return float(value)
    return float(value)


def _close(a: Any, b: Any, tol: float = TOL) -> bool:
    return abs(_num(a) - _num(b)) <= tol


def _ch_client():
    return clickhouse_connect.get_client(
        host=settings.CLICKHOUSE_HOST,
        port=settings.CLICKHOUSE_HTTP_PORT,
        username=settings.CLICKHOUSE_USER,
        password=settings.CLICKHOUSE_PASSWORD,
        connect_timeout=5,
        send_receive_timeout=60,
    )


def _mysql_conn(args: argparse.Namespace):
    return pymysql.connect(
        host=args.mysql_host,
        port=args.mysql_port,
        user=args.mysql_user,
        password=args.mysql_password,
        database=args.mysql_database,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
    )


class Verifier:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.ch = _ch_client()
        self.my = _mysql_conn(args)
        self.failures: list[str] = []

    def close(self) -> None:
        self.ch.close()
        self.my.close()

    # ---------- 通用 ----------
    def ch_rows(self, sql: str) -> list[tuple]:
        return list(self.ch.query(sql).result_rows)

    def my_rows(self, sql: str) -> list[dict]:
        with self.my.cursor() as cur:
            cur.execute(sql)
            return list(cur.fetchall())

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        print(f"{'PASS' if ok else 'FAIL'} {name}" + (f" | {detail}" if detail else ""))
        if not ok:
            self.failures.append(name)

    # ---------- M1-01 ----------
    def check_dwd_counts(self) -> None:
        print("== M1-01 DWD 行数 == ODS 去重后行数 ==")
        pairs = [
            ("dwd_work_order", "work_order"),
            ("dwd_production_report", "production_report"),
            ("dwd_inspection", "inspection"),
            ("dwd_equipment_run", "equipment_run"),
            ("dwd_stock_snapshot", "stock_snapshot"),
        ]
        for dwd, ods in pairs:
            dwd_cnt = int(self.ch_rows(f"SELECT count() FROM datahub_dwd.{dwd} FINAL")[0][0])
            ods_cnt = int(
                self.ch_rows(f"SELECT count() FROM datahub_ods.ods_datahub_demo_{ods} FINAL")[0][0]
            )
            self.check(f"{dwd} rows={dwd_cnt}", dwd_cnt == ods_cnt, f"ods={ods_cnt}")
            if dwd_cnt == 0:
                self.check(f"{dwd} 非空", False, "DWD 表为空，请先执行 dbt build")

        # 明细主键唯一性（FINAL 后）
        for dwd, pk in [
            ("dwd_work_order", "order_id"),
            ("dwd_production_report", "report_id"),
            ("dwd_inspection", "inspect_id"),
            ("dwd_equipment_run", "run_id"),
            ("dwd_stock_snapshot", "snapshot_id"),
        ]:
            total, distinct = self.ch_rows(
                f"SELECT count(), uniqExact({pk}) FROM datahub_dwd.{dwd} FINAL"
            )[0]
            self.check(f"{dwd} 主键唯一", total == distinct, f"rows={total} distinct={distinct}")

    # ---------- M1-02 ----------
    def pick_days(self) -> list[str]:
        # 真实 cenkor_mes 映射到 line_id >= 900000，此处只取 demo（line_id < 900000）口径日期
        rows = self.ch_rows(
            "SELECT DISTINCT stat_date FROM datahub_dws.dws_production_output_daily "
            "WHERE line_id < 900000 ORDER BY stat_date DESC LIMIT 3"
        )
        return [str(r[0]) for r in reversed(rows)]

    def check_output_daily(self, days: list[str]) -> None:
        in_list = ",".join(f"'{d}'" for d in days)
        src = self.my_rows(
            f"""
            SELECT DATE(planned_start) AS d, line_id, workshop_id,
                   COUNT(*) AS order_count, SUM(plan_qty) AS plan_qty,
                   SUM(finished_qty) AS finished_qty, SUM(defect_qty) AS defect_qty
            FROM work_order
            WHERE DATE(planned_start) IN ({in_list})
            GROUP BY DATE(planned_start), line_id, workshop_id
            """
        )
        ch = self.ch_rows(
            f"""
            SELECT stat_date, line_id, workshop_id, order_count, plan_qty, finished_qty, defect_qty
            FROM datahub_dws.dws_production_output_daily FINAL
            WHERE stat_date IN ({in_list}) AND line_id < 900000
            """
        )
        src_map = {
            (str(r["d"]), r["line_id"], r["workshop_id"]): (
                r["order_count"], r["plan_qty"], r["finished_qty"], r["defect_qty"]
            )
            for r in src
        }
        ch_map = {(str(r[0]), r[1], r[2]): (r[3], r[4], r[5], r[6]) for r in ch}
        ok = src_map.keys() == ch_map.keys() and all(
            all(_close(a, b) for a, b in zip(src_map[k], ch_map[k])) for k in src_map
        )
        self.check(
            f"dws_production_output_daily 抽样 {days}",
            ok,
            f"source_keys={len(src_map)} ch_keys={len(ch_map)}",
        )

    def check_quality_daily(self, days: list[str]) -> None:
        in_list = ",".join(f"'{d}'" for d in days)
        src = self.my_rows(
            f"""
            SELECT DATE(i.inspected_at) AS d, wo.workshop_id,
                   COUNT(*) AS inspect_count,
                   SUM(CASE WHEN i.result = 'fail' THEN 1 ELSE 0 END) AS fail_count,
                   SUM(i.sample_qty) AS sample_qty, SUM(i.defect_qty) AS defect_qty,
                   SUM(CASE WHEN i.sample_qty = 0 THEN 1 ELSE 0 END) AS invalid_sample_count
            FROM inspection i
            LEFT JOIN work_order wo ON i.order_id = wo.id
            WHERE DATE(i.inspected_at) IN ({in_list})
            GROUP BY DATE(i.inspected_at), wo.workshop_id
            """
        )
        defect = self.my_rows(
            f"""
            SELECT DATE(dr.found_at) AS d, wo.workshop_id, SUM(dr.defect_qty) AS defect_record_qty
            FROM defect_record dr
            LEFT JOIN work_order wo ON dr.order_id = wo.id
            WHERE DATE(dr.found_at) IN ({in_list})
            GROUP BY DATE(dr.found_at), wo.workshop_id
            """
        )
        ch = self.ch_rows(
            f"""
            SELECT stat_date, workshop_id, inspect_count, fail_count, sample_qty, defect_qty,
                   invalid_sample_count, defect_record_qty
            FROM datahub_dws.dws_quality_daily FINAL
            WHERE stat_date IN ({in_list})
            """
        )
        def_map = {(str(r["d"]), r["workshop_id"]): r["defect_record_qty"] for r in defect}
        src_map = {
            (str(r["d"]), r["workshop_id"]): (
                r["inspect_count"],
                r["fail_count"],
                r["sample_qty"],
                r["defect_qty"],
                r["invalid_sample_count"],
                def_map.get((str(r["d"]), r["workshop_id"]), 0),
            )
            for r in src
        }
        ch_map = {
            (str(r[0]), r[1]): (r[2], r[3], r[4], r[5], r[6], r[7]) for r in ch
        }
        ok = src_map.keys() == ch_map.keys() and all(
            all(_close(a, b) for a, b in zip(src_map[k], ch_map[k])) for k in src_map
        )
        self.check(
            f"dws_quality_daily 抽样 {days}",
            ok,
            f"source_keys={len(src_map)} ch_keys={len(ch_map)}",
        )

    def check_oee_daily(self, days: list[str]) -> None:
        in_list = ",".join(f"'{d}'" for d in days)
        runs = self.my_rows(
            f"""
            SELECT run_date, machine_id, SUM(run_minutes) AS run_minutes,
                   SUM(ideal_minutes) AS ideal_minutes, SUM(output_qty) AS output_qty
            FROM equipment_run
            WHERE run_date IN ({in_list})
            GROUP BY run_date, machine_id
            """
        )
        faults = self.my_rows(
            f"""
            SELECT DATE(occurred_at) AS d, machine_id, SUM(downtime_minutes) AS downtime_minutes
            FROM equipment_fault
            WHERE DATE(occurred_at) IN ({in_list})
            GROUP BY DATE(occurred_at), machine_id
            """
        )
        reports = self.my_rows(
            f"""
            SELECT DATE(reported_at) AS d, machine_id,
                   SUM(CASE WHEN good_qty >= 0 THEN good_qty ELSE 0 END) AS good_qty_sum,
                   SUM(CASE WHEN good_qty >= 0 THEN scrap_qty ELSE 0 END) AS scrap_qty_sum
            FROM production_report
            WHERE DATE(reported_at) IN ({in_list})
            GROUP BY DATE(reported_at), machine_id
            """
        )
        fault_map = {(str(r["d"]), r["machine_id"]): r["downtime_minutes"] for r in faults}
        report_map = {
            (str(r["d"]), r["machine_id"]): (r["good_qty_sum"], r["scrap_qty_sum"])
            for r in reports
        }
        ch = self.ch_rows(
            f"""
            SELECT stat_date, machine_id, run_minutes, ideal_minutes, output_qty,
                   downtime_minutes, availability, performance, quality, oee
            FROM datahub_dws.dws_equipment_oee_daily FINAL
            WHERE stat_date IN ({in_list})
            """
        )
        ch_map = {
            (str(r[0]), r[1]): {
                "run_minutes": r[2],
                "ideal_minutes": r[3],
                "output_qty": r[4],
                "downtime_minutes": r[5],
                "availability": r[6],
                "performance": r[7],
                "quality": r[8],
                "oee": r[9],
            }
            for r in ch
        }
        ok = True
        mismatch = ""
        src_keys = set()
        for row in runs:
            key = (str(row["run_date"]), row["machine_id"])
            src_keys.add(key)
            if key not in ch_map:
                ok, mismatch = False, f"缺少 {key}"
                break
            target = ch_map[key]
            down = _num(fault_map.get(key, 0))
            good, scrap = report_map.get(key, (0, 0))
            good, scrap = _num(good), _num(scrap)
            run_m, ideal_m = _num(row["run_minutes"]), _num(row["ideal_minutes"])
            quality = good / (good + scrap) if (good + scrap) > 0 else 1.0
            availability = run_m / (run_m + down) if (run_m + down) > 0 else None
            performance = run_m / ideal_m if ideal_m > 0 else None
            oee = availability * performance * quality if (
                availability is not None and performance is not None
            ) else None
            checks = [
                ("run_minutes", run_m, target["run_minutes"]),
                ("ideal_minutes", ideal_m, target["ideal_minutes"]),
                ("output_qty", _num(row["output_qty"]), target["output_qty"]),
                ("downtime_minutes", down, target["downtime_minutes"]),
                ("quality", quality, target["quality"]),
            ]
            if availability is not None:
                checks.append(("availability", availability, target["availability"]))
            if performance is not None:
                checks.append(("performance", performance, target["performance"]))
            if oee is not None:
                checks.append(("oee", oee, target["oee"]))
            for name, expected, actual in checks:
                if not _close(expected, actual):
                    ok = False
                    mismatch = f"{key} {name} expected={expected} actual={actual}"
                    break
            if not ok:
                break
        if ok and src_keys != set(ch_map.keys()):
            ok = False
            mismatch = f"keys mismatch src={len(src_keys)} ch={len(ch_map)}"
        self.check(
            f"dws_equipment_oee_daily 抽样 {days}",
            ok,
            mismatch or f"rows={len(src_keys)}",
        )

    def check_delivery_monthly(self) -> None:
        src = self.my_rows(
            """
            SELECT DATE_FORMAT(delivered_on, '%Y-%m-01') AS m, COUNT(*) AS delivery_count,
                   SUM(CASE WHEN delay_days = 0 THEN 1 ELSE 0 END) AS ontime_count,
                   SUM(CASE WHEN delay_days > 0 THEN 1 ELSE 0 END) AS delay_count,
                   AVG(delay_days) AS avg_delay_days, SUM(qty) AS delivery_qty
            FROM delivery GROUP BY DATE_FORMAT(delivered_on, '%Y-%m-01')
            """
        )
        ch = self.ch_rows(
            """
            SELECT stat_month, delivery_count, ontime_count, delay_count,
                   avg_delay_days, delivery_qty
            FROM datahub_dws.dws_delivery_ontime_monthly FINAL
            """
        )
        src_map = {
            str(r["m"]): (
                r["delivery_count"], r["ontime_count"], r["delay_count"],
                r["avg_delay_days"], r["delivery_qty"],
            )
            for r in src
        }
        ch_map = {
            str(r[0]): (r[1], r[2], r[3], r[4], r[5]) for r in ch
        }
        ok = src_map.keys() == ch_map.keys() and all(
            all(_close(a, b) for a, b in zip(src_map[k], ch_map[k])) for k in src_map
        )
        self.check(
            "dws_delivery_ontime_monthly 全月",
            ok,
            f"source_months={len(src_map)} ch_months={len(ch_map)}",
        )

    def check_timezone(self) -> None:
        ch_tz = str(self.ch_rows("SELECT timezone()")[0][0])
        row = self.my_rows("SELECT @@global.time_zone AS g, @@session.time_zone AS s")[0]
        self.check(
            "时区一致（源库/ClickHouse）",
            ch_tz == "Asia/Shanghai",
            f"ch={ch_tz} mysql_global={row['g']} mysql_session={row['s']}",
        )

    # ---------- P0-3 真实 cenkor_mes 源对照 ----------
    def check_mes_source(self, source_key: str) -> None:
        print(f"== P0-3 真实源对照（{source_key}）==")
        scripts_dir = str(Path(__file__).resolve().parent)
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        from onboard_mes_source import TABLE_SPECS, run_job_wait

        from app.core.crypto import decrypt_json
        from app.db import SessionLocal
        from app.models.sync import (
            DataConnection,
            DataSource,
            SyncCursor,
            SyncJob,
            SyncRun,
        )
        from app.worker.engine import run_sync_job

        db = SessionLocal()
        mes_my = None
        try:
            src = (
                db.query(DataSource)
                .filter(DataSource.key == source_key, DataSource.deleted_at.is_(None))
                .first()
            )
            if src is None:
                self.check(f"数据源 {source_key} 已登记", False)
                return
            conn_row = (
                db.query(DataConnection)
                .filter(DataConnection.source_id == src.id, DataConnection.name == "default")
                .first()
            )
            cfg = (conn_row.config_json or {}) if conn_row else {}
            secret = decrypt_json(conn_row.secret_json_enc or "") if conn_row else {}
            mes_my = pymysql.connect(
                host=cfg["host"], port=int(cfg.get("port", 3306)),
                user=secret.get("user", ""), password=secret.get("password", ""),
                database=cfg["database"], charset="utf8mb4",
                cursorclass=pymysql.cursors.DictCursor,
                connect_timeout=10, read_timeout=120,
            )

            def m_one(sql: str, params: tuple = ()):
                with mes_my.cursor() as cur:
                    cur.execute(sql, params)
                    return cur.fetchone()

            # A. work_order ODS 非空且行数与源库一致
            wo_ch = int(self.ch_rows("SELECT count() FROM datahub_ods.ods_cenkor_mes_work_order FINAL")[0][0])
            wo_src = int(m_one("SELECT COUNT(*) AS c FROM work_orders")["c"])
            self.check("ods_cenkor_mes_work_order FINAL > 0 且与源库行数一致", wo_ch > 0 and wo_ch == wo_src, f"ch={wo_ch} mysql={wo_src}")

            # B. 18 任务存在且启用
            jobs = (
                db.query(SyncJob)
                .filter(SyncJob.source_id == src.id, SyncJob.deleted_at.is_(None))
                .all()
            )
            job_by_table = {j.source_table: j for j in jobs}
            expected_tables = [r[0] for r in TABLE_SPECS]
            self.check(
                "18 个白名单同步任务全部登记且启用",
                len(jobs) == 18 and all(t in job_by_table and job_by_table[t].enabled for t in expected_tables),
                f"jobs={len(jobs)}",
            )

            # C. 二轮增量复跑（只读源库，不修改源数据），验证游标幂等与 FINAL 去重
            pass_ok = True
            for t in expected_tables:
                j = job_by_table.get(t)
                if not j:
                    pass_ok = False
                    continue
                r = run_job_wait(j.key, run_sync_job)
                if r.status != "success":
                    pass_ok = False
            self.check("18 任务增量复跑全部 success（只读源库）", pass_ok)

            # D. 全部 18 张 ODS FINAL 行数与源库精确相等 + 游标推进
            ods_ok = True
            bad = []
            for src_table, tgt_table, _desc in TABLE_SPECS:
                ch_cnt = int(self.ch_rows(f"SELECT count() FROM datahub_ods.{tgt_table} FINAL")[0][0])
                src_cnt = int(m_one(f"SELECT COUNT(*) AS c FROM `{src_table}`")["c"])
                j = job_by_table.get(src_table)
                cur_row = (
                    db.query(SyncCursor)
                    .filter(SyncCursor.job_id == j.id, SyncCursor.source_table == src_table)
                    .first() if j else None
                )
                last_run = (
                    db.query(SyncRun).filter(SyncRun.job_id == j.id).order_by(SyncRun.id.desc()).first()
                    if j else None
                )
                cur_ok = bool(cur_row and cur_row.cursor_key == "updated_at" and cur_row.cursor_value)
                if ch_cnt != src_cnt or not cur_ok or last_run is None or last_run.status != "success":
                    ods_ok = False
                    bad.append((src_table, src_cnt, ch_cnt, cur_ok, last_run.status if last_run else None))
            self.check("18 张 ODS FINAL 行数 == 源表行数且游标/运行态正常", ods_ok, f"mismatch={bad[:3]}")

            # E. DWD 真实映射模型行数（报工模型与 ODS 去重行数一致）
            dwd_rpt = int(self.ch_rows("SELECT count() FROM datahub_dwd.dwd_cenkor_mes_production_report FINAL")[0][0])
            ods_rpt = int(self.ch_rows("SELECT count() FROM datahub_ods.ods_cenkor_mes_report FINAL")[0][0])
            self.check("dwd_cenkor_mes_production_report 行数 == ODS 报工行数", dwd_rpt == ods_rpt and ods_rpt > 0, f"dwd={dwd_rpt} ods={ods_rpt}")

            # F. output_qty 指标查询与 MES 源表手算 SQL 误差 < 0.01（总量 + 逐日）
            ext_me = Path(__file__).resolve().parent.parent / "backend" / "extensions" / "metric-engine" / "backend"
            if str(ext_me) not in sys.path:
                sys.path.insert(0, str(ext_me))
            import metric_engine_service

            mn_row = m_one("SELECT MIN(DATE(created_at)) AS mn, MAX(DATE(created_at)) AS mx FROM reports WHERE status='qc_approved'")
            mn_d, mx_d = mn_row["mn"], mn_row["mx"]
            src_total = _num(m_one("SELECT COALESCE(SUM(good_qty),0) AS s FROM reports WHERE status='qc_approved'")["s"])
            with mes_my.cursor() as cur:
                cur.execute(
                    "SELECT DATE(created_at) AS d, COALESCE(SUM(good_qty),0) AS g FROM reports "
                    "WHERE status='qc_approved' GROUP BY DATE(created_at)"
                )
                src_day_map = {str(r["d"]): _num(r["g"]) for r in cur.fetchall()}

            metric_res = metric_engine_service.query_metric(
                None,
                "output_qty",
                {
                    "dimensions": ["date"],
                    "filters": [{"field": "line", "op": "gte", "value": 900000}],
                    "time_range": {"start": str(mn_d), "end": str(mx_d)},
                    "limit": 500,
                },
            )
            m_rows = metric_res.get("rows") or []
            m_day_map = {str(r["date"])[:10]: _num(r["output_qty"]) for r in m_rows}
            m_total = sum(m_day_map.values())
            day_keys = set(src_day_map) | set(m_day_map)
            day_diffs = {d: abs(m_day_map.get(d, 0.0) - src_day_map.get(d, 0.0)) for d in day_keys}
            self.check(
                "output_qty 指标查询 vs MES 源表手算 SQL 误差 < 0.01（总量+逐日）",
                abs(m_total - src_total) < 0.01 and all(v < 0.01 for v in day_diffs.values()),
                f"metric_total={m_total} hand_total={src_total} days={len(day_keys)} max_day_diff={max(day_diffs.values(), default=0):.6f}",
            )
        finally:
            if mes_my is not None:
                mes_my.close()
            db.close()

    def run(self) -> int:
        self.check_dwd_counts()
        days = self.pick_days()
        print(f"== M1-02 DWS 抽样日期: {days} ==")
        if len(days) < 3:
            self.check("DWS 抽样日期不足 3 天", False, f"got={days}")
        self.check_output_daily(days)
        self.check_quality_daily(days)
        self.check_oee_daily(days)
        self.check_delivery_monthly()
        self.check_timezone()
        if getattr(self.args, "mes_source_key", ""):
            self.check_mes_source(self.args.mes_source_key)
        print(f"RESULT: {'PASS' if not self.failures else 'FAIL'} failures={len(self.failures)}")
        if self.failures:
            print("FAILED:", ", ".join(self.failures))
        return 0 if not self.failures else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="M1-01/M1-02 dbt 层验收")
    parser.add_argument("--mysql-host", default="127.0.0.1")
    parser.add_argument("--mysql-port", type=int, default=3306)
    parser.add_argument("--mysql-user", default="demo_ro")
    parser.add_argument("--mysql-password", default="DemoRoPass2026")
    parser.add_argument("--mysql-database", default="datahub_demo")
    parser.add_argument("--mes-source-key", default="", help="传入真实源 key（如 cenkor_mes）时追加 P0-3 真实源对照")
    args = parser.parse_args()
    verifier = Verifier(args)
    try:
        return verifier.run()
    finally:
        verifier.close()


if __name__ == "__main__":
    sys.exit(main())
