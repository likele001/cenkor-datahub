"""SQL Server 连接器：full / incremental（pymssql 驱动）。"""
from __future__ import annotations

import re
import time
from datetime import date, datetime
from typing import Any, Iterator

from app.connector.base import BaseConnector, ColumnSpec, ConnectorError, ExtractBatch
from app.connector.registry import register
from app.connector.typemap import normalize_value, sqlserver_to_clickhouse

try:
    import pymssql
except ImportError:  # pragma: no cover - 环境缺依赖时走报错分支
    pymssql = None  # type: ignore[assignment]

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#@]*$")


def _quote_ident(name: str) -> str:
    if not _IDENT_RE.match(name or ""):
        raise ConnectorError("E_CONFIG_INVALID", f"非法标识符: {name}")
    return f"[{name}]"


def _cursor_str(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return "" if value is None else str(value)


def _map_exception(exc: Exception) -> ConnectorError:
    msg = str(exc)
    lowered = msg.lower()
    code = None
    if getattr(exc, "args", None) and isinstance(exc.args[0], int):
        code = exc.args[0]
    if code == 18456 or "login failed" in lowered or "password" in lowered and "incorrect" in lowered:
        return ConnectorError("E_AUTH_FAILED", f"SQL Server 账号或密码错误: {msg}")
    if code in (229, 230) or "permission denied" in lowered:
        return ConnectorError("E_PERMISSION_DENIED", f"SQL Server 权限不足: {msg}")
    if code == 208 or "invalid object name" in lowered:
        return ConnectorError("E_TABLE_NOT_FOUND", f"SQL Server 表不存在: {msg}")
    return ConnectorError("E_CONN_REFUSED", f"SQL Server 错误: {msg}", retryable=True)


@register
class SqlServerConnector(BaseConnector):
    type_key = "sql_server"
    supported_modes = ("full", "incremental")
    description = "SQL Server 只读源（全量 / 增量游标）"
    max_batch_rows = 50000

    @property
    def _schema(self) -> str:
        return self.config.get("schema") or "dbo"

    def _connect(self):
        if pymssql is None:
            raise ConnectorError("E_CONFIG_INVALID", "未安装 pymssql 驱动，请先安装 requirements.txt")
        cfg = self.config
        if not cfg.get("host") or not cfg.get("database"):
            raise ConnectorError("E_CONFIG_INVALID", "sql_server config 缺少 host/database")
        user = self.secret.get("user") or cfg.get("user")
        if not user:
            raise ConnectorError("E_CONFIG_INVALID", "sql_server secret 缺少 user")
        try:
            return pymssql.connect(
                server=str(cfg["host"]),
                port=int(cfg.get("port", 1433)),
                user=str(user),
                password=str(self.secret.get("password", "")),
                database=str(cfg["database"]),
                login_timeout=int(cfg.get("connect_timeout", 5)),
                timeout=int(cfg.get("query_timeout", 120)),
                charset=cfg.get("charset", "UTF-8"),
                as_dict=False,
            )
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc

    def cursor_keys(self) -> list[str]:
        return ["updated_at", "created_at", "id"]

    def test_connection(self) -> dict[str, Any]:
        started = time.perf_counter()
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT @@VERSION")
            row = cur.fetchone()
            version = str(row[0]).splitlines()[0] if row and row[0] else ""
            cur.close()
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
            cur = conn.cursor()
            if table is None:
                cur.execute(
                    "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
                    "WHERE TABLE_TYPE = 'BASE TABLE' AND TABLE_SCHEMA = %s ORDER BY TABLE_NAME",
                    (self._schema,),
                )
                rows = cur.fetchall()
                cur.close()
                return [
                    ColumnSpec(name=r[0], source_type="table", target_type="String", nullable=False)
                    for r in rows
                ]
            cur.execute(
                "SELECT COLUMN_NAME, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH, "
                "NUMERIC_PRECISION, NUMERIC_SCALE, IS_NULLABLE "
                "FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s ORDER BY ORDINAL_POSITION",
                (self._schema, table),
            )
            rows = cur.fetchall()
            cur.close()
            if not rows:
                raise ConnectorError("E_TABLE_NOT_FOUND", f"SQL Server 表不存在: {table}")
            candidates = set(self.cursor_keys())
            specs: list[ColumnSpec] = []
            for name, data_type, char_len, num_p, num_s, is_null in rows:
                data_type_l = str(data_type).lower()
                if char_len and int(char_len) > 0:
                    source_type = f"{data_type_l}({char_len})"
                elif num_p is not None and data_type_l in ("decimal", "numeric"):
                    source_type = f"{data_type_l}({num_p},{num_s or 0})"
                else:
                    source_type = data_type_l
                target = sqlserver_to_clickhouse(source_type)
                is_cursor = name in candidates and target in (
                    "Int16", "Int32", "Int64", "Date", "DateTime",
                )
                nullable = str(is_null).upper() == "YES" and not is_cursor
                specs.append(
                    ColumnSpec(
                        name=str(name),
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
        q_table = f"{_quote_ident(self._schema)}.{_quote_ident(table)}"
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(f"SELECT * FROM {q_table}")
            names = [d[0] for d in (cur.description or [])]
            while True:
                rows = cur.fetchmany(size)
                if not rows:
                    break
                norm = [
                    {name: normalize_value(value) for name, value in zip(names, row)}
                    for row in rows
                ]
                yield ExtractBatch(table=table, columns=columns, rows=norm, cursor_value="")
            cur.close()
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
            cur = conn.cursor()
            while True:
                if last_value == "":
                    sql = f"SELECT TOP ({size}) * FROM {q_table} ORDER BY {q_key} ASC"
                    cur.execute(sql)
                else:
                    sql = (
                        f"SELECT TOP ({size}) * FROM {q_table} "
                        f"WHERE {q_key} > %s ORDER BY {q_key} ASC"
                    )
                    cur.execute(sql, (last_value,))
                rows = cur.fetchall()
                if not rows:
                    break
                names = [d[0] for d in (cur.description or [])]
                norm = [
                    {name: normalize_value(value) for name, value in zip(names, row)}
                    for row in rows
                ]
                last_value = _cursor_str(rows[-1][names.index(cursor_key)])
                yield ExtractBatch(
                    table=table, columns=columns, rows=norm, cursor_value=last_value
                )
                if len(rows) < size:
                    break
            cur.close()
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        finally:
            conn.close()
