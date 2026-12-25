"""PostgreSQL 连接器：full / incremental / cdc（首版 CDC 走增量轮询）。"""
from __future__ import annotations

import hashlib
import logging
import re
import time
from datetime import date, datetime
from typing import Any, Iterator

import psycopg

from app.connector.base import BaseConnector, ColumnSpec, ConnectorError, ExtractBatch
from app.connector.registry import register
from app.connector.typemap import normalize_value, pg_to_clickhouse

logger = logging.getLogger("datahub.connector.postgres")
_IDENT_RE = re.compile(r"^[A-Za-z0-9_$]+$")
_SLOT_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_TABLE_LINE_RE = re.compile(r"^table (.+?): (INSERT|UPDATE|DELETE): (.*)$")
_COL_ASSIGN_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\[([^\]]+)\]:(NULL|'(?:[^']|'')*'|[^\s]+)")
_LSN_RE = re.compile(r"^([0-9A-Fa-f]+)/([0-9A-Fa-f]+)$")


def lsn_to_int(lsn: str | None) -> int:
    if not lsn:
        return 0
    m = _LSN_RE.match(str(lsn).strip())
    if not m:
        return 0
    return (int(m.group(1), 16) << 32) | int(m.group(2), 16)


def int_to_lsn(value: int) -> str:
    value = max(0, int(value))
    return f"{value >> 32:X}/{(value & 0xFFFFFFFF):X}"


def _unquote_ident(raw: str) -> str:
    text = (raw or "").strip()
    if len(text) >= 2 and text.startswith('"') and text.endswith('"'):
        text = text[1:-1].replace('""', '"')
    return text


def _normalize_table_name(raw: str) -> str:
    text = (raw or "").strip()
    if "." not in text:
        return _unquote_ident(text)
    schema_part, table_part = text.split(".", 1)
    return f"{_unquote_ident(schema_part)}.{_unquote_ident(table_part)}"


def _convert_decoding_value(raw: str, typ: str) -> Any:
    if raw == "NULL":
        return None
    if raw.startswith("'") and raw.endswith("'"):
        return raw[1:-1].replace("''", "'")
    low = (typ or "").lower()
    try:
        if "int" in low or low in ("oid", "smallserial", "serial", "bigserial"):
            return int(raw)
        if any(k in low for k in ("numeric", "decimal", "real", "double", "float")):
            return float(raw)
        if low in ("boolean", "bool"):
            return raw.lower() in ("t", "true", "1", "yes")
    except ValueError:
        return raw
    return raw


def _parse_decoding_columns(payload: str) -> dict[str, Any]:
    row: dict[str, Any] = {}
    for match in _COL_ASSIGN_RE.finditer(payload or ""):
        name, typ, raw = match.group(1), match.group(2), match.group(3)
        row[name] = _convert_decoding_value(raw, typ)
    return row


def parse_test_decoding_line(data: str) -> tuple[str, str, dict[str, Any]] | None:
    """解析 PostgreSQL `test_decoding` 输出行。

    返回 (schema.table, op, row)，op 为 upsert / delete；BEGIN/COMMIT 等控制行返回 None。
    """
    match = _TABLE_LINE_RE.match((data or "").strip())
    if not match:
        return None
    table = _normalize_table_name(match.group(1))
    raw_op = match.group(2)
    rest = match.group(3).strip()
    if raw_op == "DELETE":
        if rest.startswith("old-key: "):
            rest = rest[len("old-key: ") :]
        return table, "delete", _parse_decoding_columns(rest)
    if raw_op == "UPDATE":
        idx = rest.find("new-tuple: ")
        if idx >= 0:
            rest = rest[idx + len("new-tuple: ") :]
        elif rest.startswith("old-key: "):
            rest = rest[len("old-key: ") :]
        return table, "upsert", _parse_decoding_columns(rest)
    return table, "upsert", _parse_decoding_columns(rest)


def _quote_ident(name: str) -> str:
    if not _IDENT_RE.match(name or ""):
        raise ConnectorError("E_CONFIG_INVALID", f"非法标识符: {name}")
    return f'"{name}"'


def _cursor_str(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return "" if value is None else str(value)


def _map_exception(exc: Exception) -> ConnectorError:
    msg = str(exc)
    lowered = msg.lower()
    if "password authentication failed" in lowered or "authentication failed" in lowered:
        return ConnectorError("E_AUTH_FAILED", f"PostgreSQL 账号或密码错误: {msg}")
    if "permission denied" in lowered:
        return ConnectorError("E_PERMISSION_DENIED", f"PostgreSQL 权限不足: {msg}")
    if "does not exist" in lowered and "relation" in lowered:
        return ConnectorError("E_TABLE_NOT_FOUND", f"PostgreSQL 表不存在: {msg}")
    return ConnectorError("E_CONN_REFUSED", f"PostgreSQL 错误: {msg}", retryable=True)


@register
class PostgresConnector(BaseConnector):
    type_key = "postgres"
    supported_modes = ("full", "incremental", "cdc")
    description = "PostgreSQL 只读源（全量 / 增量游标 / 轮询 CDC）"
    default_port = 5432

    def _connect(self):
        cfg = self.config
        if not cfg.get("host") or not cfg.get("database"):
            raise ConnectorError("E_CONFIG_INVALID", "postgres config 缺少 host/database")
        user = self.secret.get("user")
        if not user:
            raise ConnectorError("E_CONFIG_INVALID", "postgres secret 缺少 user")
        try:
            return psycopg.connect(
                host=cfg["host"],
                port=int(cfg.get("port", self.default_port)),
                dbname=cfg["database"],
                user=user,
                password=self.secret.get("password", ""),
                connect_timeout=int(cfg.get("connect_timeout", 5)),
                sslmode=cfg.get("sslmode", "prefer"),
                autocommit=True,
            )
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc

    @property
    def _schema(self) -> str:
        return self.config.get("schema") or "public"

    def test_connection(self) -> dict[str, Any]:
        started = time.perf_counter()
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT version()")
                row = cur.fetchone()
                version = str(row[0]) if row else ""
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        finally:
            conn.close()
        return {
            "ok": True,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "message": "连接成功",
            "server_version": version,
        }

    def discover_schema(self, table: str | None = None) -> list[ColumnSpec]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                if table is None:
                    cur.execute(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema = %s AND table_type = 'BASE TABLE' ORDER BY table_name",
                        (self._schema,),
                    )
                    return [
                        ColumnSpec(name=r[0], source_type="table", target_type="String", nullable=False)
                        for r in cur.fetchall()
                    ]
                cur.execute(
                    "SELECT column_name, data_type, character_maximum_length, "
                    "numeric_precision, numeric_scale, is_nullable "
                    "FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
                    (self._schema, table),
                )
                rows = cur.fetchall()
            if not rows:
                raise ConnectorError("E_TABLE_NOT_FOUND", f"PostgreSQL 表不存在: {table}")
            cursor_candidates = set(self.cursor_keys())
            specs: list[ColumnSpec] = []
            for name, data_type, char_len, num_p, num_s, is_null in rows:
                if char_len:
                    source_type = f"{data_type}({char_len})"
                elif num_p is not None and data_type in ("numeric", "decimal"):
                    source_type = f"{data_type}({num_p},{num_s or 0})"
                else:
                    source_type = data_type
                target = pg_to_clickhouse(source_type)
                is_cursor = name in cursor_candidates and target in (
                    "Int16", "Int32", "Int64", "Date", "DateTime",
                )
                nullable = is_null == "YES" and not is_cursor
                specs.append(
                    ColumnSpec(
                        name=name,
                        source_type=source_type,
                        target_type=target,
                        nullable=nullable,
                        is_cursor=is_cursor,
                    )
                )
            return specs
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        finally:
            conn.close()

    def extract_full(self, table: str, batch_size: int) -> Iterator[ExtractBatch]:
        size = min(int(batch_size), self.max_batch_rows)
        columns = self.discover_schema(table)
        conn = self._connect()
        conn.autocommit = False  # 服务端游标（DECLARE CURSOR）必须在事务块内
        try:
            with conn.cursor(name=f"dh_full_{int(time.time() * 1000)}") as cur:
                cur.itersize = size
                cur.execute(f"SELECT * FROM {_quote_ident(self._schema)}.{_quote_ident(table)}")
                col_names = [d.name for d in (cur.description or [])]
                while True:
                    rows = cur.fetchmany(size)
                    if not rows:
                        break
                    norm = [
                        {c: normalize_value(v) for c, v in zip(col_names, r)}
                        for r in rows
                    ]
                    yield ExtractBatch(table=table, columns=columns, rows=norm, cursor_value="")
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        finally:
            conn.close()

    def extract_incremental(
        self, table: str, cursor: dict[str, Any], batch_size: int
    ) -> Iterator[ExtractBatch]:
        size = min(int(batch_size), self.max_batch_rows)
        columns = self.discover_schema(table)
        col_names = {c.name for c in columns}
        cursor = cursor or {}
        cursor_key = cursor.get("cursor_key") or self.cursor_keys()[0]
        if cursor_key not in col_names:
            raise ConnectorError("E_CONFIG_INVALID", f"游标字段不存在: {cursor_key}")
        last_value = cursor.get("cursor_value") or ""
        q_table = f"{_quote_ident(self._schema)}.{_quote_ident(table)}"
        q_key = _quote_ident(cursor_key)
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                while True:
                    if last_value == "":
                        cur.execute(f"SELECT * FROM {q_table} ORDER BY {q_key} ASC LIMIT %s", (size,))
                    else:
                        cur.execute(
                            f"SELECT * FROM {q_table} WHERE {q_key} > %s ORDER BY {q_key} ASC LIMIT %s",
                            (last_value, size),
                        )
                    rows = cur.fetchall()
                    if not rows:
                        break
                    names = [d.name for d in (cur.description or [])]
                    norm = [
                        {c: normalize_value(v) for c, v in zip(names, r)}
                        for r in rows
                    ]
                    last_value = _cursor_str(rows[-1][names.index(cursor_key)])
                    yield ExtractBatch(
                        table=table, columns=columns, rows=norm, cursor_value=last_value
                    )
                    if len(rows) < size:
                        break
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        finally:
            conn.close()

    def _slot_name(self) -> str:
        raw = str(self.config.get("slot_name") or "").strip().lower()
        if raw:
            if not _SLOT_RE.match(raw):
                raise ConnectorError("E_CONFIG_INVALID", f"PG CDC slot_name 非法：{raw}")
            return raw
        seed = f"{self.config.get('database','')}.{self._schema}.{self.config.get('cdc_table_hint','')}"
        digest = hashlib.md5(seed.encode("utf-8")).hexdigest()[:10]
        return f"datahub_cdc_{digest}"

    def _check_wal_level(self, cur: Any) -> str:
        cur.execute("SHOW wal_level")
        row = cur.fetchone()
        level = str(row[0]) if row else ""
        if level != "logical":
            raise ConnectorError(
                "E_CONFIG_INVALID",
                f"PostgreSQL CDC 需要源库 wal_level=logical（当前 {level}），请修改 postgresql.conf 并重启源库后重试",
            )
        return level

    def cdc_initial_checkpoint(self, table: str) -> dict[str, Any]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                self._check_wal_level(cur)
                cur.execute("SELECT pg_current_wal_lsn()::text")
                row = cur.fetchone()
                return {"lsn": str(row[0]) if row else ""}
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        finally:
            conn.close()

    def _ensure_slot(self, cur: Any, slot: str, table: str) -> None:
        cur.execute("SELECT 1 FROM pg_replication_slots WHERE slot_name = %s", (slot,))
        if cur.fetchone() is not None:
            return
        try:
            cur.execute("SELECT pg_create_logical_replication_slot(%s, 'test_decoding')", (slot,))
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            if "wal_level" in msg or "logical" in msg.lower():
                raise ConnectorError(
                    "E_CONFIG_INVALID",
                    f"创建 PostgreSQL 逻辑复制槽失败（需 wal_level=logical 且账号具备 REPLICATION 权限）: {msg}",
                ) from exc
            raise ConnectorError(
                "E_PERMISSION_DENIED",
                f"创建 PostgreSQL 逻辑复制槽失败（表 {table}）: {msg}",
            ) from exc

    def _advance_slot(self, slot: str, lsn: str) -> None:
        if not lsn:
            return
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_replication_slot_advance(%s, %s::pg_lsn)", (slot, lsn))
        except Exception as exc:  # noqa: BLE001 - 推进失败不丢数据，下轮按断点去重后重试
            logger.warning("[postgres-cdc] 推进复制槽 %s 到 %s 失败: %s", slot, lsn, exc)
        finally:
            conn.close()

    def extract_cdc(
        self, table: str, cursor: dict[str, Any], batch_size: int
    ) -> Iterator[ExtractBatch]:
        """PostgreSQL 逻辑复制（test_decoding）：peek 读取 → 消费方写 ODS → 生成器恢复后推进复制槽。

        断点存于 sync_cursor.meta_json={"lsn": "X/Y"}；重复事件按 LSN <= 断点跳过，
        崩溃重放不会丢数据，ODS 侧由 ReplacingMergeTree + FINAL 去重。
        """
        cfg = self.config
        self.config.setdefault("cdc_table_hint", table)
        slot = self._slot_name()
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                self._check_wal_level(cur)
                self._ensure_slot(cur, slot, table)
                meta = (cursor or {}).get("meta_json") or {}
                last_lsn = str(meta.get("lsn") or "").strip()
                last_int = lsn_to_int(last_lsn)
                limit = max(1000, min(int(batch_size) * 4, 50000))
                cur.execute(
                    "SELECT lsn::text, xid::text, data FROM pg_logical_slot_peek_changes(%s, NULL, %s)",
                    (slot, limit),
                )
                changes = cur.fetchall()
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            if "wal_level" in msg or "logical decoding" in msg.lower():
                raise ConnectorError(
                    "E_CONFIG_INVALID", f"PostgreSQL CDC 需要 wal_level=logical: {msg}"
                ) from exc
            raise _map_exception(exc) from exc
        finally:
            conn.close()

        target = f"{self._schema}.{table}"
        parsed: list[tuple[str, int, str, dict[str, Any]]] = []
        max_int = last_int
        for lsn_text, _xid, data in changes:
            lsn_text = str(lsn_text or "")
            lsn_int = lsn_to_int(lsn_text)
            if lsn_int > max_int:
                max_int = lsn_int
            if lsn_int and lsn_int <= last_int:
                continue
            decoded = parse_test_decoding_line(str(data or ""))
            if decoded is None:
                continue
            tbl, op, row = decoded
            if tbl != target:
                continue
            parsed.append((lsn_text, lsn_int, op, row))

        if not parsed:
            # 无新目标行（无变更或仅其他表变更）：把复制槽推进到 max(断点, 本次 peek 最大 LSN)
            candidate_int = max(max_int, last_int)
            if candidate_int > 0:
                candidate = int_to_lsn(candidate_int)
                if lsn_to_int(candidate) > lsn_to_int(last_lsn) or (not last_lsn and changes):
                    self._advance_slot(slot, candidate)
            return

        columns = self.discover_schema(table)
        size = max(1, min(int(batch_size), self.max_batch_rows))
        batch_rows: list[dict[str, Any]] = []
        batch_ops: list[str] = []
        batch_lsn = ""
        batch_lsn_int = 0
        for lsn_text, lsn_int, op, row in parsed:
            if batch_rows and len(batch_rows) >= size and lsn_int != batch_lsn_int:
                yield ExtractBatch(
                    table=table,
                    columns=columns,
                    rows=batch_rows,
                    cursor_value="",
                    ops=batch_ops,
                    meta={"lsn": batch_lsn, "slot": slot},
                )
                self._advance_slot(slot, batch_lsn)
                batch_rows, batch_ops = [], []
            batch_rows.append(row)
            batch_ops.append(op)
            batch_lsn = lsn_text
            batch_lsn_int = lsn_int
        if batch_rows:
            yield ExtractBatch(
                table=table,
                columns=columns,
                rows=batch_rows,
                cursor_value="",
                ops=batch_ops,
                meta={"lsn": batch_lsn, "slot": slot},
            )
            self._advance_slot(slot, batch_lsn)
        if max_int > batch_lsn_int:
            self._advance_slot(slot, int_to_lsn(max_int))
