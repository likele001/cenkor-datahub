"""P1-6 实时 CDC 纯函数单测：批次拆分/字段映射/延迟、断点文本、Debezium envelope、
PG test_decoding 解析与 LSN 转换、stream 状态序列化。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.cdc.batch import batch_lag_seconds, map_batch_rows, split_batch_rows
from app.cdc.listener import checkpoint_to_text
from app.cdc.state import serialize_stream, transport_for
from app.connector.builtin.kafka import _debezium_envelope, _plain_json_object
from app.connector.builtin.postgres import int_to_lsn, lsn_to_int, parse_test_decoding_line


def test_split_batch_rows_keeps_upserts_and_deletes():
    rows = [{"id": 1}, {"id": 2}, {"id": 3}, {"id": 4}]
    ops = ["upsert", "delete", "d", "INSERT"]
    upserts, deletes = split_batch_rows(rows, ops)
    assert [r["id"] for r in upserts] == [1, 4]
    assert [r["id"] for r in deletes] == [2, 3]


def test_split_batch_rows_without_ops_is_all_upsert():
    rows = [{"id": 1}, {"id": 2}]
    upserts, deletes = split_batch_rows(rows, [])
    assert upserts == rows and deletes == []
    upserts, deletes = split_batch_rows(rows, None)  # type: ignore[arg-type]
    assert len(upserts) == 2 and deletes == []


def test_map_batch_rows_renames_fields():
    rows = [{"id": 1, "qty": 10}]
    assert map_batch_rows(rows, {"qty": "quantity"}) == [{"id": 1, "quantity": 10}]
    assert map_batch_rows(rows, {}) == rows


def test_batch_lag_seconds_handles_seconds_and_millis():
    now = 1_700_000_100.0
    assert batch_lag_seconds({"event_ts": 1_700_000_095}, now) == 5
    assert batch_lag_seconds({"event_ts": 1_700_000_095_000}, now) == 5
    assert batch_lag_seconds({"event_ts": 1_800_000_000}, now) == 0  # 未来时间不产生负延迟
    assert batch_lag_seconds({}, now) == 0
    assert batch_lag_seconds({"event_ts": "bad"}, now) == 0
    assert batch_lag_seconds(None, now) == 0


def test_checkpoint_to_text_formats():
    assert checkpoint_to_text({"file": "mysql-bin.000003", "pos": 1234}) == "mysql-bin.000003:1234"
    assert checkpoint_to_text({"lsn": "0/16B3748"}) == "0/16B3748"
    assert checkpoint_to_text({"offsets": {"t|0": 42}}) == '{"t|0": 42}'
    assert checkpoint_to_text({}) == ""
    assert len(checkpoint_to_text({"file": "x" * 400})) <= 255


def test_transport_for_and_serialize_stream_pending():
    assert transport_for("mysql") == "binlog"
    assert transport_for("postgres") == "test_decoding"
    assert transport_for("kafka") == "debezium"
    assert transport_for("oracle") == "oracle"

    job = SimpleNamespace(
        id=7,
        key="j_cdc_orders",
        name="orders cdc",
        enabled=True,
        source_table="orders",
        target_schema="ods",
        target_table="ods_orders",
        batch_size=500,
        last_status="pending",
        last_run_at=None,
    )
    source = SimpleNamespace(key="mysql_demo", source_type="mysql")
    data = serialize_stream(job, source, None)
    assert data["key"] == "j_cdc_orders" and data["job_key"] == "j_cdc_orders"
    assert data["target"] == "ods.ods_orders"
    assert data["transport"] == "binlog"
    assert data["state"]["status"] == "pending"
    assert data["state"]["healthy"] is False
    assert data["state"]["has_checkpoint"] is False


def test_serialize_stream_healthy_and_stale():
    now = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)
    job = SimpleNamespace(
        id=8,
        key="j_cdc_k",
        name="k cdc",
        enabled=True,
        source_table="topic_a",
        target_schema="ods",
        target_table="ods_topic_a",
        batch_size=1000,
        last_status="running",
        last_run_at=now,
    )
    source = SimpleNamespace(key="kafka_src", source_type="kafka")
    state = SimpleNamespace(
        connector_type="kafka",
        status="running",
        last_heartbeat_at=now - timedelta(seconds=3),
        checkpoint={"offsets": {"topic_a|0": 9}},
        events_total=12,
        events_applied=10,
        deletes_applied=2,
        last_event_at=now - timedelta(seconds=4),
        last_batch_at=now - timedelta(seconds=3),
        lag_seconds=4,
        reconnects=1,
        last_error="",
        started_at=now - timedelta(minutes=5),
        updated_at=now - timedelta(seconds=3),
        last_ads_refresh_at=now - timedelta(seconds=1),
        last_ads_refresh_ok=True,
        last_ads_refresh_ms=4200,
        last_ads_refresh_error="",
    )
    data = serialize_stream(job, source, state, now=now)
    st = data["state"]
    assert data["transport"] == "debezium"
    assert st["healthy"] is True
    assert st["has_checkpoint"] is True
    assert st["heartbeat_age_seconds"] == 3.0
    assert st["events_total"] == 12 and st["events_applied"] == 10 and st["deletes_applied"] == 2
    assert st["last_ads_refresh_ok"] is True and st["last_ads_refresh_ms"] == 4200

    stale_state = SimpleNamespace(**{**vars(state), "last_heartbeat_at": now - timedelta(seconds=60)})
    stale_data = serialize_stream(job, source, stale_state, now=now)
    assert stale_data["state"]["healthy"] is False


def test_lsn_roundtrip():
    assert lsn_to_int("0/16B3748") == 0x16B3748
    assert int_to_lsn(0x16B3748) == "0/16B3748"
    assert lsn_to_int(None) == 0 and lsn_to_int("bad") == 0
    big = (0x1 << 32) | 0xFFFFFFFF
    assert lsn_to_int(int_to_lsn(big)) == big


def test_parse_test_decoding_line_insert_update_delete():
    ins = "table public.orders: INSERT: id[integer]:7 name[character varying]:'a b' amount[numeric]:12.5"
    table, op, row = parse_test_decoding_line(ins)
    assert table == "public.orders" and op == "upsert"
    assert row == {"id": 7, "name": "a b", "amount": 12.5}

    upd = (
        "table public.orders: UPDATE: old-key: id[integer]:7 "
        "new-tuple: id[integer]:7 name[character varying]:'it''s ok' amount[numeric]:99.0"
    )
    table, op, row = parse_test_decoding_line(upd)
    assert table == "public.orders" and op == "upsert" and row["name"] == "it's ok"

    dele = 'table public.orders: DELETE: id[integer]:7'
    table, op, row = parse_test_decoding_line(dele)
    assert table == "public.orders" and op == "delete" and row == {"id": 7}

    # 控制行与非目标行
    assert parse_test_decoding_line("BEGIN 123") is None
    assert parse_test_decoding_line("COMMIT 123") is None
    assert parse_test_decoding_line("table public.orders: TRUNCATE: ") is None


def test_debezium_envelope_variants():
    plain = '{"op":"c","before":null,"after":{"id":1,"name":"x"},"source":{"ts_ms":1700000000000}}'
    assert _debezium_envelope(plain) == ("upsert", {"id": 1, "name": "x"})
    wrapped = (
        '{"schema":null,"payload":{"op":"d","before":{"id":2},"after":null,'
        '"source":{"ts_ms":1700000000000}}}'
    )
    assert _debezium_envelope(wrapped) == ("delete", {"id": 2})
    upd = '{"op":"u","before":{"id":3},"after":{"id":3,"name":"y"}}'
    assert _debezium_envelope(upd) == ("upsert", {"id": 3, "name": "y"})
    snap = '{"op":"r","before":null,"after":{"id":4}}'
    assert _debezium_envelope(snap) == ("upsert", {"id": 4})
    assert _debezium_envelope('{"op":"t"}') == ("truncate", {})
    assert _debezium_envelope('{"id":9,"name":"plain"}') is None
    assert _debezium_envelope("not-json") is None
    assert _plain_json_object(b'{"a":1}') == {"a": 1}
    assert _plain_json_object(None) is None
