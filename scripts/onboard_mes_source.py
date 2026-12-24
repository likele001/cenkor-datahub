#!/usr/bin/env python3
"""P0-3 一键接入真实 cenkor_mes 数据源（只读白名单，绝不写 MES 库）。

落地内容：
- data_source（key 默认 cenkor_mes）+ data_connection（凭据经 app/core/crypto.py AES-256-GCM 加密）
- 18 个 sync_job（mode=incremental，空游标首跑即全量初始化，后续按 updated_at + id 复合游标增量）
- 默认跑首同步 + 二轮增量幂等复跑，并对账 ClickHouse ODS FINAL 行数 == MySQL 源表行数

安全纪律：
- 凭据优先从 env 文件（默认 deploy/shared/mes_source.env，不入 git）或环境变量读取；
- 源库账号须只授予 18 张白名单表 SELECT；连接串 config 中写 include_tables 白名单；
- 建议跨机接入走 SSH 隧道（deploy/shared/datahub-mes-tunnel.service），不开放 3306 公网端口。

用法（必须用 datahub venv 且属主为 www）：
  sudo -u www /www/server/pyporject_evn/datahub/bin/python scripts/onboard_mes_source.py
  sudo -u www ... scripts/onboard_mes_source.py --dry-run
  sudo -u www ... scripts/onboard_mes_source.py --reset-cursor   # 重置游标强制重新全量初始化
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"

#: (源表名, 目标 ODS 表名, 业务说明)。覆盖 工单/报工/质检/设备运行/库存/物料/工艺/采购 八大域。
TABLE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("work_orders", "ods_cenkor_mes_work_order", "工单"),
    ("tasks", "ods_cenkor_mes_task", "生产任务"),
    ("reports", "ods_cenkor_mes_report", "报工"),
    ("report_units", "ods_cenkor_mes_report_unit", "逐件报工"),
    ("inspection_orders", "ods_cenkor_mes_inspection_order", "质检单"),
    ("inspection_order_items", "ods_cenkor_mes_inspection_order_item", "质检明细"),
    ("equipment", "ods_cenkor_mes_equipment", "设备台账"),
    ("equipment_downtimes", "ods_cenkor_mes_equipment_downtime", "设备停机"),
    ("stocks", "ods_cenkor_mes_stock", "库存"),
    ("stock_batch", "ods_cenkor_mes_stock_batch", "批次库存"),
    ("warehouses", "ods_cenkor_mes_warehouse", "仓库"),
    ("materials", "ods_cenkor_mes_material", "物料"),
    ("material_issues", "ods_cenkor_mes_material_issue", "领料单"),
    ("processes", "ods_cenkor_mes_process", "工序"),
    ("process_routes", "ods_cenkor_mes_process_route", "工艺路线"),
    ("purchase_orders", "ods_cenkor_mes_purchase_order", "采购订单"),
    ("purchase_order_items", "ods_cenkor_mes_purchase_order_item", "采购明细"),
    ("products", "ods_cenkor_mes_product", "产品主数据"),
)
SPEC_BY_SOURCE = {src: (tgt, desc) for src, tgt, desc in TABLE_SPECS}
_IDENT_RE = re.compile(r"^[A-Za-z0-9_]+$")


def _load_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
            v = v[1:-1]
        out[k] = v
    return out


def _bootstrap() -> None:
    os.chdir(BACKEND)
    s = str(BACKEND)
    if s not in sys.path:
        sys.path.insert(0, s)


def run_job_wait(job_key: str, run_sync_job, max_wait_sec: int = 90):
    """执行同步；若因后台 worker 正在跑同任务而 skipped，等待其完成后重试。"""
    deadline = time.monotonic() + max_wait_sec
    last = None
    while True:
        last = run_sync_job(job_key, trigger_type="manual")
        if last.status != "skipped" or time.monotonic() >= deadline:
            return last
        time.sleep(3)
    return last


def _mysql_conn(cfg: dict[str, Any]):
    import pymysql

    return pymysql.connect(
        host=cfg["host"],
        port=int(cfg["port"]),
        user=cfg["user"],
        password=cfg["password"],
        database=cfg["database"],
        charset="utf8mb4",
        connect_timeout=10,
        read_timeout=300,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="接入真实 cenkor_mes 只读数据源")
    parser.add_argument("--env-file", default=str(ROOT / "deploy/shared/mes_source.env"))
    parser.add_argument("--host", default="")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--user", default="")
    parser.add_argument("--password", default="")
    parser.add_argument("--database", default="")
    parser.add_argument("--source-key", default="")
    parser.add_argument("--tables", default="", help="逗号分隔源表名子集，默认全部 18 张")
    parser.add_argument("--cron", default="")
    parser.add_argument("--batch-size", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-run", action="store_true", help="只登记元数据，不执行同步")
    parser.add_argument("--reset-cursor", action="store_true", help="清游标重跑全量初始化（ReplacingMergeTree 幂等）")
    parser.add_argument("--skip-second-pass", action="store_true", help="跳过二轮增量幂等复跑")
    args = parser.parse_args()

    env_path = Path(args.env_file).expanduser().resolve()
    fenv = _load_env_file(env_path)

    def pick(arg_val: Any, key: str, default: Any = "") -> Any:
        if arg_val not in (None, "", 0):
            return arg_val
        v = os.environ.get(key) or fenv.get(key)
        return v if v not in (None, "") else default

    cfg = {
        "host": pick(args.host, "MES_SOURCE_HOST"),
        "port": int(pick(args.port, "MES_SOURCE_PORT", 3306)),
        "user": pick(args.user, "MES_SOURCE_USER"),
        "password": pick(args.password, "MES_SOURCE_PASSWORD"),
        "database": pick(args.database, "MES_SOURCE_DATABASE", "cenkermes"),
    }
    source_key = pick(args.source_key, "MES_SOURCE_KEY", "cenkor_mes")
    source_name = fenv.get("MES_SOURCE_NAME") or "cenkor_mes 生产数据源（只读）"
    cron = pick(args.cron, "MES_SYNC_CRON", "17 * * * *")

    missing = [k for k in ("host", "user", "password") if not cfg[k]]
    if missing:
        print(f"FAIL 缺少源连接参数: {missing}（请提供 --env-file 或 MES_SOURCE_* 环境变量）")
        return 2

    if args.tables:
        selected_sources = [t.strip() for t in args.tables.split(",") if t.strip()]
        bad_names = [t for t in selected_sources if t not in SPEC_BY_SOURCE]
        if bad_names:
            print(f"FAIL 非白名单表: {bad_names}；允许范围: {list(SPEC_BY_SOURCE)}")
            return 2
    else:
        selected_sources = [r[0] for r in TABLE_SPECS]

    print(f"== P0-3 onboard_mes_source source={source_key} db={cfg['database']}@{cfg['host']}:{cfg['port']} tables={len(selected_sources)} ==")
    if args.dry_run:
        print("DRY-RUN 计划任务：")
        for src in selected_sources:
            tgt, desc = SPEC_BY_SOURCE[src]
            print(f"  DRY {src} -> datahub_ods.{tgt} ({desc}) cron={cron}")
        return 0

    _bootstrap()
    from app.core.audit import set_trace_id  # noqa: E402
    from app.core.crypto import encrypt_json  # noqa: E402
    from app.db import SessionLocal  # noqa: E402
    from app.connector import registry  # noqa: E402
    from app.models.sync import (  # noqa: E402
        DataConnection,
        DataSource,
        SyncCursor,
        SyncJob,
        SyncRun,
    )
    from app.worker.engine import run_sync_job  # noqa: E402
    from app.worker.sink import OdsSink  # noqa: E402

    set_trace_id(f"onboard-mes-{uuid.uuid4().hex[:16]}")

    # 1) 源库只读预检：表存在、含 id/updated_at、游标列无 NULL、记录基准行数
    my = _mysql_conn(cfg)
    src_counts: dict[str, int] = {}
    try:
        with my.cursor() as cur:
            for src in selected_sources:
                if not _IDENT_RE.match(src):
                    raise ValueError(f"非法表名 {src}")
                cur.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema=%s AND table_name=%s AND column_name IN ('id','updated_at')",
                    (cfg["database"], src),
                )
                cols = {r[0] for r in cur.fetchall()}
                if cols != {"id", "updated_at"}:
                    raise RuntimeError(f"表 {src} 缺少 id/updated_at 游标必备列: {cols}")
                cur.execute(f"SELECT COUNT(*) FROM `{src}` WHERE `updated_at` IS NULL")
                null_cursor = int(cur.fetchone()[0])
                if null_cursor:
                    raise RuntimeError(f"表 {src} 存在 {null_cursor} 行 updated_at 为 NULL，拒绝增量同步")
                cur.execute(f"SELECT COUNT(*) FROM `{src}`")
                src_counts[src] = int(cur.fetchone()[0])
    finally:
        my.close()
    print(f"[1/5] 源库预检 PASS：{len(selected_sources)} 表行数已记录（最大 {max(src_counts.values())} 行）")

    # 2) 注册数据源 + 加密连接
    conn_config = {
        "host": cfg["host"],
        "port": int(cfg["port"]),
        "database": cfg["database"],
        "charset": "utf8mb4",
        "connect_timeout": 10,
        "read_timeout": 300,
        "include_tables": selected_sources,
    }
    secret = {"user": cfg["user"], "password": cfg["password"]}
    cls = registry.get("mysql")
    test_res = cls(conn_config, secret).test_connection()

    db = SessionLocal()
    job_keys: dict[str, str] = {}
    job_ids: dict[str, int] = {}
    try:
        src_row = (
            db.query(DataSource)
            .filter(DataSource.key == source_key, DataSource.deleted_at.is_(None))
            .first()
        )
        if src_row is None:
            src_row = DataSource(
                key=source_key,
                name=source_name,
                source_type="mysql",
                biz_domain="manufacturing",
                description="真实 cenkor_mes 业务库只读镜像（18 表白名单，凭据 AES-256-GCM 加密）",
                status="active",
                max_concurrency=1,
            )
            db.add(src_row)
            db.flush()
        src_row.name = source_name
        src_row.status = "active"
        src_row.max_concurrency = 1

        conn_row = (
            db.query(DataConnection)
            .filter(DataConnection.source_id == src_row.id, DataConnection.name == "default")
            .first()
        )
        if conn_row is None:
            conn_row = DataConnection(source_id=src_row.id, name="default", conn_role="source")
            db.add(conn_row)
        conn_row.config_json = conn_config
        conn_row.secret_json_enc = encrypt_json(secret)
        conn_row.conn_role = "source"
        conn_row.status = "ok" if test_res.get("ok") else "failed"
        conn_row.last_tested_at = datetime.now(timezone.utc)
        conn_row.test_result = test_res
        db.flush()

        for idx, src in enumerate(selected_sources):
            tgt, desc = SPEC_BY_SOURCE[src]
            jkey = f"mes_{src}"
            job = (
                db.query(SyncJob)
                .filter(SyncJob.key == jkey, SyncJob.source_id == src_row.id)
                .first()
            )
            if job is None:
                job = SyncJob(key=jkey, source_id=src_row.id, connection_id=conn_row.id)
                db.add(job)
            job.name = f"cenkor_mes {desc}({src})"
            job.connection_id = conn_row.id
            job.mode = "incremental"
            job.source_table = src
            job.target_schema = "ods"
            job.target_table = tgt
            job.field_mapping = {}
            # report_units 默认 2000 小批，主动切分 1.4 万同秒 updated_at 记录以压测复合游标
            job.batch_size = int(args.batch_size) if args.batch_size > 0 else (2000 if src == "report_units" else 5000)
            job.schedule_cron = cron
            job.enabled = True
            job.max_retries = 3
            job.retry_backoff_sec = 5
            job.timeout_sec = 3600
            job.deleted_at = None
            db.flush()

            cur_row = (
                db.query(SyncCursor)
                .filter(SyncCursor.job_id == job.id, SyncCursor.source_table == src)
                .first()
            )
            if args.reset_cursor and cur_row is not None:
                cur_row.cursor_value = ""
                cur_row.meta_json = {}
            job_keys[src] = job.key
            job_ids[src] = job.id

        db.commit()
    except Exception:
        db.rollback()
        raise
    print(f"[2/5] 元数据注册 PASS：source_id={src_row.id} connection_id={conn_row.id} jobs={len(job_keys)} secret_enc=AES-GCM")
    if args.no_run:
        db.close()
        print("RESULT: PASS (--no-run)")
        return 0

    # 3) 首轮同步（空游标即全量初始化）
    pass1 = {}
    for src in selected_sources:
        r = run_job_wait(job_keys[src], run_sync_job)
        pass1[src] = r
        if r.status != "success":
            print(f"FAIL 首轮同步 {src}: status={r.status} rows={r.rows_written} err={r.error_msg}")
    if len(pass1) == len(selected_sources) and all(r.status == "success" for r in pass1.values()):
        print(f"[3/5] 首轮同步完成：写入合计 {sum(r.rows_written for r in pass1.values())} 行，全部 success")

    # 4) ODS 行数对账 + 游标推进检查
    sink = OdsSink()
    ok_all = len(pass1) == len(selected_sources) and all(r.status == "success" for r in pass1.values())
    try:
        for src in selected_sources:
            tgt = SPEC_BY_SOURCE[src][0]
            rows = sink.client.query(
                f"SELECT count(), uniqExact(id) FROM datahub_ods.{tgt} FINAL"
            ).result_rows[0]
            ch_cnt, ch_distinct = int(rows[0]), int(rows[1])
            cur_row = (
                db.query(SyncCursor)
                .filter(SyncCursor.job_id == job_ids[src], SyncCursor.source_table == src)
                .first()
            )
            cursor_ok = bool(cur_row and cur_row.cursor_key == "updated_at" and cur_row.cursor_value)
            ok = ch_cnt == src_counts[src] and ch_distinct == ch_cnt and cursor_ok
            if not ok:
                ok_all = False
            print(f"  {'PASS' if ok else 'FAIL'} {src}: mysql={src_counts[src]} ch_final={ch_cnt} distinct_id={ch_distinct} cursor={cursor_ok}")

        # 5) 二轮增量幂等复跑：源未变时应 0 新增、FINAL 行数不变
        if not args.skip_second_pass:
            second_bad = []
            for src in selected_sources:
                r2 = run_job_wait(job_keys[src], run_sync_job)
                if r2.status != "success":
                    second_bad.append(f"{src}:{r2.status}:{r2.error_msg[:60]}")
            if second_bad:
                ok_all = False
                print(f"  FAIL 二轮增量复跑异常: {second_bad}")
            else:
                after_counts = {
                    src: int(sink.client.query(f"SELECT count() FROM datahub_ods.{SPEC_BY_SOURCE[src][0]} FINAL").result_rows[0][0])
                    for src in selected_sources
                }
                dup_bad = {s: (after_counts[s], src_counts[s]) for s in selected_sources if after_counts[s] != src_counts[s]}
                if dup_bad:
                    ok_all = False
                    print(f"  FAIL 二轮增量后行数漂移: {dup_bad}")
                else:
                    print("[5/5] 二轮增量复跑 PASS：18 任务 success，FINAL 行数与源库保持一致（无重复）")
    finally:
        sink.close()
        db.close()

    print(f"RESULT: {'PASS' if ok_all else 'FAIL'}")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
