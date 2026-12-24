"""把 datahub_demo 示范源同步到 ClickHouse ODS（M0-10 → M0-11 衔接）。

用法：
    python scripts/sync_demo_ods.py --host 127.0.0.1 --port 3306 \
        --user demo_ro --password '***' [--tables work_order,inspection] [--reset]

幂等：同一 data_source.key 复用；重复执行由 ReplacingMergeTree + advisory lock 保证不重复。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from sqlalchemy import text  # noqa: E402

from app.core.crypto import encrypt_json  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models.sync import DataConnection, DataSource, SyncJob  # noqa: E402
from app.worker.engine import run_sync_job  # noqa: E402

SOURCE_KEY = "datahub_demo"
DEMO_TABLES = [
    "workshop",
    "line",
    "machine",
    "employee",
    "product",
    "defect_type",
    "work_order",
    "production_report",
    "line_shift",
    "inspection",
    "defect_record",
    "rework",
    "equipment_run",
    "equipment_fault",
    "stock_snapshot",
    "stock_move",
    "purchase_order",
    "delivery",
]


def _ensure_source(db, config: dict, secret: dict) -> tuple[int, int]:
    src = db.query(DataSource).filter(DataSource.key == SOURCE_KEY).first()
    if src is None:
        src = DataSource(
            key=SOURCE_KEY,
            name="示范源 datahub_demo",
            source_type="mysql",
            biz_domain="general",
            description="MES 示范库（18 表，90 天连续数据，含可控异常）",
            status="active",
        )
        db.add(src)
        db.flush()
    conn = (
        db.query(DataConnection)
        .filter(DataConnection.source_id == src.id, DataConnection.name == "default")
        .first()
    )
    if conn is None:
        conn = DataConnection(
            source_id=src.id,
            name="default",
            config_json=config,
            secret_json_enc=encrypt_json(secret),
            conn_role="source",
            status="unknown",
        )
        db.add(conn)
        db.flush()
    else:
        conn.config_json = config
        conn.secret_json_enc = encrypt_json(secret)
    db.commit()
    return src.id, conn.id


def _ensure_jobs(db, source_id: int, connection_id: int, tables: list[str]) -> list[str]:
    keys: list[str] = []
    for table in tables:
        key = f"demo_{table}"
        job = db.query(SyncJob).filter(SyncJob.key == key).first()
        if job is None:
            job = SyncJob(
                key=key,
                source_id=source_id,
                connection_id=connection_id,
                name=f"示范源 {table}",
                mode="full",
                source_table=table,
                target_schema="ods",
                target_table=f"ods_{SOURCE_KEY}_{table}",
                batch_size=5000,
                schedule_cron="30 2 * * *",
                enabled=True,
            )
            db.add(job)
        else:
            job.source_id = source_id
            job.connection_id = connection_id
            job.enabled = True
        keys.append(key)
    db.commit()
    return keys


def main() -> int:
    parser = argparse.ArgumentParser(description="同步 datahub_demo 到 ODS")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3306)
    parser.add_argument("--user", default="demo_ro")
    parser.add_argument("--password", default="")
    parser.add_argument("--database", default="datahub_demo")
    parser.add_argument("--tables", default="", help="逗号分隔；默认全部")
    parser.add_argument("--reset", action="store_true", help="删除已有 sync_run/cursor 后重跑")
    args = parser.parse_args()

    tables = [t.strip() for t in args.tables.split(",") if t.strip()] or DEMO_TABLES
    config = {
        "host": args.host,
        "port": args.port,
        "database": args.database,
        "charset": "utf8mb4",
        "connect_timeout": 10,
        "read_timeout": 300,
    }
    secret = {"user": args.user, "password": args.password}

    db = SessionLocal()
    try:
        if args.reset:
            db.execute(
                text(
                    "DELETE FROM sync_cursor WHERE job_id IN "
                    "(SELECT id FROM sync_job WHERE key LIKE 'demo_%')"
                )
            )
            db.execute(
                text(
                    "DELETE FROM sync_run WHERE job_id IN "
                    "(SELECT id FROM sync_job WHERE key LIKE 'demo_%')"
                )
            )
            db.commit()
        source_id, connection_id = _ensure_source(db, config, secret)
        job_keys = _ensure_jobs(db, source_id, connection_id, tables)
    finally:
        db.close()

    results = []
    for key in job_keys:
        result = run_sync_job(key, trigger_type="manual")
        results.append(result.to_dict())
        print(
            f"{key:32s} status={result.status:8s} read={result.rows_read:7d} "
            f"written={result.rows_written:7d} {result.error_msg[:80]}",
            flush=True,
        )
    bad = [r for r in results if r["status"] not in ("success", "skipped")]
    print(json.dumps({"ok": not bad, "jobs": len(results), "failed": bad}, ensure_ascii=False))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
