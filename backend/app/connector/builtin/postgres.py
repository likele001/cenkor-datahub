"""PostgreSQL 连接器：full / incremental / cdc（首版 CDC 走增量轮询）。"""
from __future__ import annotations

import re
import time
from datetime import date, datetime
from typing import Any, Iterator

import psycopg

from app.connector.base import BaseConnector, ColumnSpec, ConnectorError, ExtractBatch
from app.connector.registry import register
from app.connector.typemap import normalize_value, pg_to_clickhouse

_IDENT_RE = re.compile(r"^[A-Za-z0-9_$]+$")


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

    def extract_cdc(
        self, table: str, cursor: dict[str, Any], batch_size: int
    ) -> Iterator[ExtractBatch]:
        """首版 CDC 走增量轮询；逻辑复制（pgoutput）由 cdc_enabled 开关预留。"""
        return self.extract_incremental(table, cursor, batch_size)
