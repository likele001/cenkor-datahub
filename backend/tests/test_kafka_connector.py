"""Kafka 连接器（C-09）：位点续传、JSON 展开、批量切分。"""
from __future__ import annotations

from typing import Any

import pytest

from app.connector import registry
from app.connector.base import ConnectorError
from app.connector.builtin import kafka as kafka_mod
from app.connector.builtin.kafka import (
    KafkaConnector,
    _decode_headers,
    _decode_key,
    _decode_payload,
    _infer_type,
    _safe_name,
)

TOPIC = "orders.events"


class FakeRecord:
    def __init__(self, offset: int, value: Any, partition: int = 0, ts: int | None = 1735000000000):
        self.topic = TOPIC
        self.partition = partition
        self.offset = offset
        self.value = value
        self.key = b"k-1"
        self.timestamp = ts
        self.headers = [("trace", b"abc")]


class FakeConsumer:
    """最小 KafkaConsumer 替身：按分区位点返回预置消息。"""

    def __init__(self, records: dict[int, list[FakeRecord]]):
        self.records = records
        self.positions: dict[int, int] = {}
        self.seeks: list[tuple[int, int]] = []
        self.assigned: list[Any] = []
        self.closed = False

    def partitions_for_topic(self, topic: str):
        return set(self.records)

    def assign(self, tps):
        self.assigned = list(tps)

    def seek(self, tp, offset: int) -> None:
        self.positions[tp.partition] = offset
        self.seeks.append((tp.partition, offset))

    def seek_to_beginning(self, tp) -> None:
        self.positions[tp.partition] = 0

    def seek_to_end(self, tp) -> None:
        self.positions[tp.partition] = len(self.records.get(tp.partition, []))

    def poll(self, timeout_ms: int = 1000, max_records: int = 500):
        result: dict[Any, list[FakeRecord]] = {}
        for partition, items in self.records.items():
            pos = self.positions.get(partition, 0)
            pending = [r for r in items if r.offset >= pos][:max_records]
            if pending:
                result[_FakeTp(partition)] = pending
                self.positions[partition] = pending[-1].offset + 1
        self.records = {
            p: [r for r in items if r.offset >= self.positions.get(p, 0)]
            for p, items in self.records.items()
        }
        return result

    def close(self) -> None:
        self.closed = True


class _FakeTp:
    def __init__(self, partition: int):
        self.partition = partition


def _connector(**config) -> KafkaConnector:
    base = {"bootstrap_servers": "127.0.0.1:9092", "idle_timeout_sec": 0}
    base.update(config)
    return KafkaConnector(base, {})


def test_kafka_registered():
    items = registry.list_all()
    assert "kafka" in items
    assert items["kafka"]["supported_modes"] == ["incremental", "cdc"]
    assert items["kafka"]["third_party"] is False


def test_missing_driver_reports_clear_error(monkeypatch):
    monkeypatch.setattr(kafka_mod, "KafkaConsumer", None)
    conn = _connector()
    with pytest.raises(ConnectorError) as exc:
        conn._new_consumer()
    assert exc.value.code == "E_CONFIG_INVALID"
    assert "kafka-python" in exc.value.message


def test_safe_name_and_infer_type():
    used: set[str] = set()
    assert _safe_name("user.id", used) == "user_id"
    assert _safe_name("1st", used) == "c_1st"
    assert _safe_name("user_id", used) == "user_id_2"
    assert _infer_type(True) == "Bool"
    assert _infer_type(3) == "Int64"
    assert _infer_type(1.5) == "Float64"
    assert _infer_type("x") == "String"


def test_decode_payload_variants():
    assert _decode_payload(b'{"a": 1}') == {"a": 1}
    assert _decode_payload(b"plain-text") == {"value": "plain-text"}
    assert _decode_payload(None) == {}
    assert _decode_payload(b'{"a": {"b": 1}}') == {"a": '{"b": 1}'}
    assert _decode_payload(b"[1,2]") == {"value": "[1, 2]"}


def test_decode_key_and_headers():
    assert _decode_key(b"abc") == "abc"
    assert _decode_key(None) == ""
    assert _decode_headers([("trace", b"xyz")]) == '{"trace": "xyz"}'
    assert _decode_headers(None) == ""


def test_plan_columns_and_synthetic_id(monkeypatch):
    conn = _connector()
    record = FakeRecord(0, b'{"id": 7, "amount": 1.5, "ok": true}')
    plan = conn._plan(record)
    names = [c.name for c in plan["columns"]]
    assert "id" in names  # 载荷自带 id，不再合成
    assert plan["has_payload_id"] is True
    assert {"_topic", "_partition", "_offset", "_ts", "_key", "_headers"}.issubset(names)
    types = {c.name: c.target_type for c in plan["columns"]}
    assert types["amount"] == "Float64"
    assert types["ok"] == "Bool"
    assert types["_offset"] == "Int64"
    assert [c.is_cursor for c in plan["columns"] if c.name == "_offset"] == [True]

    plan2 = conn._plan(FakeRecord(0, b'{"amount": 2}'))
    assert "id" in [c.name for c in plan2["columns"]]
    assert plan2["has_payload_id"] is False


def test_build_row_fills_all_columns():
    conn = _connector()
    record = FakeRecord(5, b'{"amount": 3.25}')
    plan = conn._plan(record)
    row = conn._build_row(plan, plan["payload_map"], True, record)
    assert row["id"] == f"{TOPIC}-0-5"
    assert row["amount"] == 3.25
    assert row["_offset"] == 5
    assert row["_partition"] == 0
    assert row["_topic"] == TOPIC
    assert row["_key"] == "k-1"
    assert row["_headers"] == '{"trace": "abc"}'
    assert set(row) == {c.name for c in plan["columns"]}


def _records(count: int, start: int = 0) -> list[FakeRecord]:
    return [FakeRecord(start + i, '{"seq": %d, "amount": %d}' % (i, i)) for i in range(count)]


def _patch_consumer(monkeypatch, conn: KafkaConnector, consumer: FakeConsumer) -> None:
    monkeypatch.setattr(KafkaConnector, "_new_consumer", lambda self, **kw: consumer)
    monkeypatch.setattr(
        KafkaConnector,
        "_probe_record",
        lambda self, topic: consumer.records.get(0, [None])[0],
    )


def test_extract_incremental_batches_and_offsets(monkeypatch):
    consumer = FakeConsumer({0: _records(5)})
    conn = _connector()
    _patch_consumer(monkeypatch, conn, consumer)
    batches = list(conn.extract_incremental(TOPIC, {"cursor_key": "_offset", "cursor_value": ""}, 2))
    assert [len(b.rows) for b in batches] == [2, 2, 1]
    assert batches[-1].rows[-1]["_offset"] == 4
    assert batches[-1].meta["offsets"] == {f"{TOPIC}|0": 5}
    assert batches[0].cursor_value == "2"
    assert batches[0].rows[0]["id"] == f"{TOPIC}-0-0"


def test_extract_incremental_resumes_from_stored_offsets(monkeypatch):
    consumer = FakeConsumer({0: _records(4)})
    conn = _connector()
    _patch_consumer(monkeypatch, conn, consumer)
    cursor = {"cursor_key": "_offset", "cursor_value": "2", "meta_json": {"offsets": {f"{TOPIC}|0": 2}}}
    batches = list(conn.extract_incremental(TOPIC, cursor, 10))
    assert (0, 2) in consumer.seeks
    assert len(batches) == 1
    assert [r["_offset"] for r in batches[0].rows] == [2, 3]
    assert batches[0].meta["offsets"] == {f"{TOPIC}|0": 4}


def test_extract_incremental_empty_topic_returns_nothing(monkeypatch):
    consumer = FakeConsumer({0: []})
    conn = _connector()
    monkeypatch.setattr(KafkaConnector, "_new_consumer", lambda self, **kw: consumer)
    monkeypatch.setattr(KafkaConnector, "_probe_record", lambda self, topic: None)
    assert list(conn.extract_incremental(TOPIC, {}, 10)) == []


def test_extract_incremental_unknown_topic(monkeypatch):
    consumer = FakeConsumer({})
    conn = _connector()
    monkeypatch.setattr(KafkaConnector, "_new_consumer", lambda self, **kw: consumer)
    monkeypatch.setattr(KafkaConnector, "_probe_record", lambda self, topic: None)
    with pytest.raises(ConnectorError) as exc:
        list(conn.extract_incremental("missing.topic", {}, 10))
    assert exc.value.code == "E_TABLE_NOT_FOUND"


def test_plain_text_payload_falls_back_to_value_column(monkeypatch):
    consumer = FakeConsumer({0: [FakeRecord(0, b"hello")]})
    conn = _connector()
    _patch_consumer(monkeypatch, conn, consumer)
    batches = list(conn.extract_incremental(TOPIC, {}, 10))
    assert batches[0].rows[0]["value"] == "hello"
    assert batches[0].rows[0]["id"] == f"{TOPIC}-0-0"


def test_error_mapping_by_exception_name():
    class NoBrokersAvailable(Exception):
        pass

    mapped = kafka_mod._map_exception(NoBrokersAvailable("no brokers"))
    assert mapped.code == "E_CONN_REFUSED"
    assert mapped.retryable is True

    class KafkaConnectionError(Exception):
        pass

    assert kafka_mod._map_exception(KafkaConnectionError("boom")).code == "E_CONN_REFUSED"

    class TopicAuthorizationFailedError(Exception):
        pass

    assert kafka_mod._map_exception(TopicAuthorizationFailedError("acl")).code == "E_PERMISSION_DENIED"

    class AuthenticationFailedError(Exception):
        pass

    assert kafka_mod._map_exception(AuthenticationFailedError("sasl")).code == "E_AUTH_FAILED"


def test_preflight_rejects_unreachable_broker():
    conn = KafkaConnector({"bootstrap_servers": "127.0.0.1:1", "connect_timeout": 1}, {})
    with pytest.raises(ConnectorError) as exc:
        conn._preflight()
    assert exc.value.code == "E_CONN_REFUSED"
    assert "不可达" in exc.value.message


def test_consumer_kwargs_builds_api_version_and_security():
    conn = KafkaConnector(
        {
            "bootstrap_servers": "10.0.0.1:9092, 10.0.0.2:9093",
            "group_id": "g1",
            "api_version": "2.8.0",
            "security_protocol": "SASL_PLAINTEXT",
            "sasl_mechanism": "scram-sha-256",
            "connect_timeout": 3,
        },
        {"username": "u", "password": "p"},
    )
    kwargs = conn._consumer_kwargs()
    assert kwargs["bootstrap_servers"] == ["10.0.0.1:9092", "10.0.0.2:9093"]
    assert kwargs["api_version"] == (2, 8, 0)
    assert kwargs["security_protocol"] == "SASL_PLAINTEXT"
    assert kwargs["sasl_mechanism"] == "SCRAM-SHA-256"
    assert kwargs["sasl_plain_username"] == "u"
    assert kwargs["sasl_plain_password"] == "p"
    assert kwargs["request_timeout_ms"] == 3000
    assert kwargs["enable_auto_commit"] is False


def test_close_releases_consumer():
    conn = _connector()
    consumer = FakeConsumer({0: []})
    conn._consumer = consumer
    conn.close()
    assert consumer.closed is True
    assert conn._consumer is None
