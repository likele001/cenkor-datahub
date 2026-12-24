"""Kafka 连接器：按消费者位点增量消费，消息落 ODS（C-09）。

表名即 topic 名；消费位点（每个分区下一条 offset）持久化在 sync_cursor.meta_json，
因此无需新增数据库字段。
"""
from __future__ import annotations

import json
import re
import socket
import time
from datetime import datetime, timezone
from typing import Any, Iterator

from app.connector.base import BaseConnector, ColumnSpec, ConnectorError, ExtractBatch
from app.connector.registry import register
from app.connector.typemap import normalize_value

try:  # 驱动按需安装；未安装时给出明确错误
    from kafka import KafkaConsumer, TopicPartition
    from kafka.errors import KafkaError
except ImportError:  # pragma: no cover - 环境缺依赖时走报错分支
    KafkaConsumer = None  # type: ignore[assignment]
    TopicPartition = None  # type: ignore[assignment]
    KafkaError = None  # type: ignore[assignment]

_BAD_CHARS = re.compile(r"[^A-Za-z0-9_]")
_START_IDENT = re.compile(r"^[A-Za-z_]")

#: 消息元信息列（排在最前，保证 ODS 表排序键稳定）
META_COLUMNS: list[tuple[str, str]] = [
    ("id", "String"),
    ("_topic", "String"),
    ("_partition", "Int32"),
    ("_offset", "Int64"),
    ("_ts", "DateTime"),
    ("_key", "String"),
    ("_headers", "String"),
]

_AUTH_HINTS = ("authentication", "sasl", "credential", "auth failed")
_PERMISSION_HINTS = ("authorization", "not authorized", "acl")
_TOPIC_HINTS = ("unknowntopic", "unknown topic", "does not exist", "no such topic")


def _map_exception(exc: Exception) -> ConnectorError:
    name = type(exc).__name__
    msg = str(exc)
    lowered = f"{name} {msg}".lower()
    if any(
        hint in lowered
        for hint in (
            "nobrokersavailable",
            "kafkaconnectionerror",
            "connectionerror",
            "connection refused",
            "unable to connect",
            "no broker",
        )
    ):
        return ConnectorError("E_CONN_REFUSED", f"Kafka 无法连接 broker: {msg}", retryable=True)
    if any(hint in lowered for hint in _AUTH_HINTS):
        return ConnectorError("E_AUTH_FAILED", f"Kafka 认证失败: {msg}")
    if any(hint in lowered for hint in _PERMISSION_HINTS):
        return ConnectorError("E_PERMISSION_DENIED", f"Kafka 权限不足: {msg}")
    if any(hint in lowered for hint in _TOPIC_HINTS):
        return ConnectorError("E_TABLE_NOT_FOUND", f"Kafka topic 不存在: {msg}")
    if isinstance(exc, (TimeoutError, OSError)) or "timeout" in lowered:
        return ConnectorError("E_CONN_REFUSED", f"Kafka 连接超时: {msg}", retryable=True)
    return ConnectorError("E_CONN_REFUSED", f"Kafka 错误: {name}: {msg}", retryable=True)


def _safe_name(raw: Any, used: set[str]) -> str:
    name = _BAD_CHARS.sub("_", str(raw).strip()) or "col"
    if not _START_IDENT.match(name):
        name = f"c_{name}"
    base = name
    idx = 2
    while name in used:
        name = f"{base}_{idx}"
        idx += 1
    used.add(name)
    return name


def _infer_type(value: Any) -> str:
    if isinstance(value, bool):
        return "Bool"
    if isinstance(value, int):
        return "Int64"
    if isinstance(value, float):
        return "Float64"
    return "String"


def _decode_payload(value: Any) -> dict[str, Any]:
    """消息体解析：JSON 对象按字段展开，其他类型落到 value 列。"""
    if value is None:
        return {}
    if isinstance(value, (bytes, bytearray)):
        try:
            text = bytes(value).decode("utf-8")
        except UnicodeDecodeError:
            return {"value": bytes(value).hex()}
    else:
        text = str(value)
    text = text.strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except ValueError:
        return {"value": text}
    if isinstance(parsed, dict):
        return {k: normalize_value(v) for k, v in parsed.items()}
    return {"value": normalize_value(parsed)}


def _decode_key(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray)):
        try:
            return bytes(value).decode("utf-8")
        except UnicodeDecodeError:
            return bytes(value).hex()
    return str(value)


def _decode_headers(headers: Any) -> str:
    if not headers:
        return ""
    pairs = {}
    for item in headers:
        try:
            key, raw = item
        except (TypeError, ValueError):
            continue
        if isinstance(raw, (bytes, bytearray)):
            try:
                raw = bytes(raw).decode("utf-8")
            except UnicodeDecodeError:
                raw = bytes(raw).hex()
        pairs[str(key)] = raw
    return json.dumps(pairs, ensure_ascii=False, default=str)


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in ("1", "true", "yes", "on")


@register
class KafkaConnector(BaseConnector):
    type_key = "kafka"
    supported_modes = ("incremental",)
    description = "Kafka 增量消费（按分区位点续传，JSON 消息自动展开）"
    max_batch_rows = 50000

    def __init__(self, config: dict[str, Any], secret: dict[str, Any]):
        super().__init__(config, secret)
        self._consumer = None

    # ---------- 连接 ----------

    @property
    def _bootstrap(self) -> str:
        return str(self.config.get("bootstrap_servers") or "127.0.0.1:9092")

    def _consumer_kwargs(self) -> dict[str, Any]:
        cfg = self.config
        kwargs: dict[str, Any] = {
            "bootstrap_servers": [item.strip() for item in self._bootstrap.split(",") if item.strip()],
            "enable_auto_commit": False,
            "auto_offset_reset": str(cfg.get("auto_offset_reset") or "earliest"),
            "request_timeout_ms": int(float(cfg.get("connect_timeout", 10)) * 1000),
            "client_id": str(cfg.get("client_id") or "cenkor-datahub"),
        }
        group_id = cfg.get("group_id")
        if group_id:
            kwargs["group_id"] = str(group_id)
        # 指定 broker 版本可跳过 api_version 探测（不可达时探测约 30s，运维可显式指定加速失败）
        version = str(cfg.get("api_version") or "").strip()
        if version:
            parts = [int(p) for p in version.replace("-", ".").split(".")[:3] if p.isdigit()]
            while len(parts) < 3:
                parts.append(0)
            if parts:
                kwargs["api_version"] = tuple(parts)
        protocol = str(cfg.get("security_protocol") or "PLAINTEXT").upper()
        if protocol and protocol != "PLAINTEXT":
            kwargs["security_protocol"] = protocol
            mechanism = cfg.get("sasl_mechanism")
            if mechanism:
                kwargs["sasl_mechanism"] = str(mechanism).upper()
            user = self.secret.get("username") or self.secret.get("user")
            if user:
                kwargs["sasl_plain_username"] = str(user)
                kwargs["sasl_plain_password"] = str(self.secret.get("password", ""))
        return kwargs

    def _preflight(self) -> None:
        """先做 TCP 探测：broker 不可达时立即报错，避免 kafka-python 长时间重试。"""
        servers = [item.strip() for item in self._bootstrap.split(",") if item.strip()]
        timeout = min(float(self.config.get("connect_timeout") or 5), 5.0)
        errors: list[str] = []
        for server in servers:
            host, _, port = server.partition(":")
            try:
                with socket.create_connection((host or "127.0.0.1", int(port or 9092)), timeout=timeout):
                    return
            except (OSError, ValueError) as exc:
                errors.append(f"{server}: {exc}")
        raise ConnectorError(
            "E_CONN_REFUSED",
            "Kafka broker 不可达（TCP 探测失败）：" + "；".join(errors),
            retryable=True,
        )

    def _new_consumer(self, **overrides: Any):
        if KafkaConsumer is None:
            raise ConnectorError(
                "E_CONFIG_INVALID", "未安装 kafka-python 驱动，请先安装 requirements.txt"
            )
        self._preflight()
        kwargs = self._consumer_kwargs()
        kwargs.update(overrides)
        try:
            return KafkaConsumer(**kwargs)
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc

    def test_connection(self) -> dict[str, Any]:
        started = time.perf_counter()
        consumer = self._new_consumer(group_id="datahub-probe")
        try:
            topics = sorted(consumer.topics())
            cluster = ""
            try:
                cluster = str(consumer.config.get("group_id") or "")
            except Exception:  # noqa: BLE001
                cluster = ""
            message = f"连接成功，topic 数量={len(topics)}"
            if topics:
                message = f"连接成功，topic 数量={len(topics)}，示例={topics[0]}"
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        finally:
            try:
                consumer.close()
            except Exception:  # noqa: BLE001
                pass
        return {
            "ok": True,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "message": message,
            "server_version": f"kafka {cluster}".strip(),
        }

    def close(self) -> None:
        consumer, self._consumer = self._consumer, None
        if consumer is not None:
            try:
                consumer.close()
            except Exception:  # noqa: BLE001
                pass

    # ---------- 元数据 ----------

    def cursor_keys(self) -> list[str]:
        return ["_offset"]

    def _probe_record(self, topic: str) -> Any:
        """用独立消费组读 1 条消息推断结构；不提交位点，不影响正式游标。"""
        consumer = self._new_consumer(group_id="datahub-schema-probe")
        try:
            partitions = consumer.partitions_for_topic(topic)
            if not partitions:
                raise ConnectorError("E_TABLE_NOT_FOUND", f"Kafka topic 不存在: {topic}")
            tps = [TopicPartition(topic, p) for p in sorted(partitions)]
            consumer.assign(tps)
            reset = str(self.config.get("auto_offset_reset") or "earliest")
            for tp in tps:
                if reset == "latest":
                    consumer.seek_to_end(tp)
                else:
                    consumer.seek_to_beginning(tp)
            deadline = time.monotonic() + float(self.config.get("probe_timeout_sec") or 5)
            while time.monotonic() < deadline:
                records = consumer.poll(timeout_ms=500, max_records=1)
                for _, items in records.items():
                    if items:
                        return items[0]
            return None
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        finally:
            try:
                consumer.close()
            except Exception:  # noqa: BLE001
                pass

    def _plan(self, record: Any) -> dict[str, Any]:
        """根据样例消息生成列计划：payload 字段 + 元信息列。"""
        used: set[str] = {name for name, _ in META_COLUMNS}
        payload = _decode_payload(getattr(record, "value", None)) if record is not None else {}
        payload_map: dict[str, str] = {}
        columns: list[ColumnSpec] = []
        for key, value in payload.items():
            # 载荷自带 id 时直接占用元信息 id 列，避免退化成 id_2
            col = "id" if str(key) == "id" else _safe_name(key, used)
            payload_map[key] = col
            columns.append(
                ColumnSpec(
                    name=col,
                    source_type=type(value).__name__,
                    target_type=_infer_type(value),
                    nullable=True,
                )
            )
        meta: list[ColumnSpec] = []
        for name, target in META_COLUMNS:
            if name == "id" and "id" in payload_map:
                continue
            meta.append(
                ColumnSpec(
                    name=name,
                    source_type="kafka",
                    target_type=target,
                    nullable=name in ("_ts", "_key", "_headers"),
                    is_cursor=name == "_offset",
                )
            )
        return {
            "columns": meta + columns,
            "payload_map": payload_map,
            "has_payload_id": "id" in payload_map.values(),
        }

    def discover_schema(self, table: str | None = None) -> list[ColumnSpec]:
        if table is None:
            consumer = self._new_consumer(group_id="datahub-topics")
            try:
                topics = sorted(consumer.topics())
            except ConnectorError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise _map_exception(exc) from exc
            finally:
                try:
                    consumer.close()
                except Exception:  # noqa: BLE001
                    pass
            return [
                ColumnSpec(name=t, source_type="topic", target_type="String", nullable=False)
                for t in topics
            ]
        record = self._probe_record(table)
        return self._plan(record)["columns"]

    # ---------- 抽取 ----------

    def extract_full(self, table: str, batch_size: int) -> Iterator[ExtractBatch]:
        """Kafka 无全量语义，按增量方式从配置的起始位点消费。"""
        return self.extract_incremental(table, {"cursor_key": "_offset", "cursor_value": ""}, batch_size)

    def extract_incremental(
        self, table: str, cursor: dict[str, Any], batch_size: int
    ) -> Iterator[ExtractBatch]:
        size = min(int(batch_size), self.max_batch_rows)
        record = self._probe_record(table)
        plan = self._plan(record)
        columns = plan["columns"]
        payload_map = plan["payload_map"]
        meta_key = "id" not in payload_map

        cursor = cursor or {}
        raw_meta = cursor.get("meta_json") or {}
        offsets: dict[str, int] = {}
        if isinstance(raw_meta, dict):
            stored = raw_meta.get("offsets")
            if isinstance(stored, dict):
                offsets = {str(k): int(v) for k, v in stored.items() if str(v).isdigit()}

        consumer = self._new_consumer(group_id="datahub-sync")
        self._consumer = consumer
        raw_idle = self.config.get("idle_timeout_sec")
        idle_timeout = 10.0 if raw_idle in (None, "") else float(raw_idle)
        poll_ms = int(float(self.config.get("poll_timeout_ms") or 1000))
        reset = str(self.config.get("auto_offset_reset") or "earliest")
        try:
            partitions = consumer.partitions_for_topic(table)
            if not partitions:
                raise ConnectorError("E_TABLE_NOT_FOUND", f"Kafka topic 不存在: {table}")
            tps = [TopicPartition(table, p) for p in sorted(partitions)]
            consumer.assign(tps)
            for tp in tps:
                stored = offsets.get(f"{table}|{tp.partition}")
                if stored is not None:
                    consumer.seek(tp, stored)
                elif reset == "latest":
                    consumer.seek_to_end(tp)
                else:
                    consumer.seek_to_beginning(tp)

            next_offsets = dict(offsets)
            batch: list[dict[str, Any]] = []
            last_msg_at = time.monotonic()
            while True:
                try:
                    records = consumer.poll(timeout_ms=poll_ms, max_records=size)
                except ConnectorError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    raise _map_exception(exc) from exc
                if not records:
                    if time.monotonic() - last_msg_at >= idle_timeout:
                        break
                    continue
                for tp, items in records.items():
                    for item in items:
                        batch.append(self._build_row(plan, payload_map, meta_key, item))
                        next_offsets[f"{table}|{tp.partition}"] = int(item.offset) + 1
                        last_msg_at = time.monotonic()
                        if len(batch) >= size:
                            yield ExtractBatch(
                                table=table,
                                columns=columns,
                                rows=batch,
                                cursor_value=str(max(next_offsets.values()) if next_offsets else ""),
                                meta={"offsets": dict(next_offsets)},
                            )
                            batch = []
                            break
                    else:
                        continue
                    break
            if batch:
                yield ExtractBatch(
                    table=table,
                    columns=columns,
                    rows=batch,
                    cursor_value=str(max(next_offsets.values()) if next_offsets else ""),
                    meta={"offsets": dict(next_offsets)},
                )
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc

    def _build_row(
        self, plan: dict[str, Any], payload_map: dict[str, str], meta_key: bool, record: Any
    ) -> dict[str, Any]:
        payload = _decode_payload(getattr(record, "value", None))
        row: dict[str, Any] = {}
        if meta_key:
            row["id"] = f"{record.topic}-{record.partition}-{record.offset}"
        for key, col in payload_map.items():
            row[col] = normalize_value(payload.get(key))
        row["_topic"] = str(record.topic)
        row["_partition"] = int(record.partition)
        row["_offset"] = int(record.offset)
        ts = getattr(record, "timestamp", None)
        row["_ts"] = (
            datetime.fromtimestamp(int(ts) / 1000, tz=timezone.utc) if ts else None
        )
        row["_key"] = _decode_key(getattr(record, "key", None))
        row["_headers"] = _decode_headers(getattr(record, "headers", None))
        for col in plan["columns"]:
            row.setdefault(col.name, None)
        return row
