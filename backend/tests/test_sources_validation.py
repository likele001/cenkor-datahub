"""数据源/同步任务入参校验与序列化。"""
from __future__ import annotations

import pytest

from app.api.v1 import sources
from app.core.errors import ApiError


def test_validate_key_accepts_and_rejects():
    sources._validate_key("sales_mysql")
    sources._validate_key("ab")
    for bad in ("A_bad", "1abc", "a", "has-dash", "", "中文"):
        with pytest.raises(ApiError) as exc:
            sources._validate_key(bad)
        assert exc.value.http_status == 400


def test_validate_ident():
    sources._validate_ident("orders_2026", "目标表名")
    for bad in ("1table", "bad-name", "", "a b"):
        with pytest.raises(ApiError):
            sources._validate_ident(bad, "目标表名")


def test_validate_job_fields_accepts_valid_mysql_full():
    sources._validate_job_fields(
        mode="full",
        source_type="mysql",
        source_table="shop.orders",
        target_schema="ods",
        target_table="ods_orders",
        batch_size=1000,
        schedule_cron="0 2 * * *",
    )


def test_validate_job_fields_rejects_bad_inputs():
    base = dict(
        mode="full",
        source_type="mysql",
        source_table="orders",
        target_schema="ods",
        target_table="ods_orders",
        batch_size=1000,
        schedule_cron="0 2 * * *",
    )
    cases = [
        {"source_type": "unknown_db"},
        {"mode": "snapshot"},
        {"source_table": "bad table!"},
        {"target_table": "1bad"},
        {"target_schema": "bad-schema"},
        {"batch_size": 10},
        {"batch_size": 999999},
        {"schedule_cron": "bad cron"},
    ]
    for override in cases:
        params = {**base, **override}
        with pytest.raises(ApiError) as exc:
            sources._validate_job_fields(**params)
        assert exc.value.http_status == 400


def test_parse_time_bound_accepts_date_and_iso():
    from datetime import datetime, timezone

    start = sources._parse_time_bound("2026-12-23")
    end = sources._parse_time_bound("2026-12-23", end=True)
    assert start is not None and end is not None
    assert start.tzinfo == timezone.utc
    assert start < end
    assert (end - start).total_seconds() == 86399.999999
    exact = sources._parse_time_bound("2026-12-23T10:00:00+08:00")
    assert exact == datetime(2026, 12, 23, 2, 0, 0, tzinfo=timezone.utc)
    assert sources._parse_time_bound(None) is None
    assert sources._parse_time_bound("") is None
    with pytest.raises(ApiError) as exc:
        sources._parse_time_bound("not-a-date")
    assert exc.value.http_status == 400


def test_serialize_run_includes_biz_date_and_detail():
    from datetime import datetime, timezone

    class FakeRun:
        id = 7
        trigger_type = "backfill"
        status = "success"
        started_at = datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)
        finished_at = datetime(2026, 12, 23, 1, 0, 2, tzinfo=timezone.utc)
        rows_read = 10
        rows_written = 10
        error_msg = ""
        trace_id = "abc"
        biz_date = datetime(2026, 12, 20).date()
        detail_json = {"stages": {"extract_ms": 20}, "attempts": 0}

    class FakeJob:
        key = "orders_sync"
        name = "订单同步"

    data = sources._serialize_run(FakeRun(), FakeJob())
    assert data["biz_date"] == "2026-12-20"
    assert data["detail"]["stages"]["extract_ms"] == 20
    assert data["duration_ms"] == 2000
    assert data["job_key"] == "orders_sync"


def test_serialize_source_hides_secret_fields():
    class FakeSource:
        key = "sales_mysql"
        name = "销售库"
        source_type = "mysql"
        biz_domain = "sales"
        description = ""
        status = "active"
        created_at = None
        updated_at = None

    class FakeConnection:
        name = "default"
        config_json = {"host": "127.0.0.1", "port": 3306}
        secret_json_enc = "encrypted"
        conn_role = "source"
        status = "ok"
        last_tested_at = None
        test_result = {"ok": True}

    data = sources._serialize_source(FakeSource(), jobs=2)
    assert data["key"] == "sales_mysql"
    assert data["job_count"] == 2
    conn = sources._serialize_connection(FakeConnection())
    assert conn["has_secret"] is True
    assert "secret" not in conn
    assert conn["config"]["host"] == "127.0.0.1"
