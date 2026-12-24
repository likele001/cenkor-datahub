"""Oracle 连接器：full / incremental（oracledb thin 模式，无需 Oracle Client）。"""
from __future__ import annotations

import re
import time
from datetime import date, datetime
from typing import Any, Iterator

from app.connector.base import BaseConnector, ColumnSpec, ConnectorError, ExtractBatch
from app.connector.registry import register
from app.connector.typemap import normalize_value, oracle_to_clickhouse

try:
    import oracledb
except ImportError:  # pragma: no cover - 环境缺依赖时走报错分支
    oracledb = None  # type: ignore[assignment]

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#]*$")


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
    if "ora-01017" in lowered or "invalid credential" in lowered or "invalid username/password" in lowered:
        return ConnectorError("E_AUTH_FAILED", f"Oracle 账号或密码错误: {msg}")
    if "ora-01031" in lowered or "ora-00942" in lowered and "insufficient" in lowered:
        return ConnectorError("E_PERMISSION_DENIED", f"Oracle 权限不足: {msg}")
    if "ora-00942" in lowered or "ora-04043" in lowered:
        return ConnectorError("E_TABLE_NOT_FOUND", f"Oracle 表不存在: {msg}")
    if "ora-12170" in lowered or "ora-12541" in lowered or "timed out" in lowered or "connection" in lowered:
        return ConnectorError("E_CONN_REFUSED", f"Oracle 连接失败: {msg}", retryable=True)
    return ConnectorError("E_CONN_REFUSED", f"Oracle 错误: {msg}", retryable=True)


@register
class OracleConnector(BaseConnector):
    type_key = "oracle"
    supported_modes = ("full", "incremental")
    description = "Oracle 只读源（oracledb thin 模式，全量 / 增量游标）"
    max_batch_rows = 50000

    @property
    def _owner(self) -> str:
        raw = self.config.get("schema") or self.secret.get("user") or ""
        return str(raw).upper()

    def _connect(self):
        if oracledb is None:
            raise ConnectorError("E_CONFIG_INVALID", "未安装 oracledb 驱动，请先安装 requirements.txt")
        cfg = self.config
        if not cfg.get("host"):
            raise ConnectorError("E_CONFIG_INVALID", "oracle config 缺少 host")
        user = self.secret.get("user")
        if not user:
            raise ConnectorError("E_CONFIG_INVALID", "oracle secret 缺少 user")
        try:
            kwargs: dict[str, Any] = {
                "user": str(user),
                "password": str(self.secret.get("password", "")),
                "host": str(cfg["host"]),
                "port": int(cfg.get("port", 1521)),
                "tcp_connect_timeout": float(cfg.get("connect_timeout", 5)),
            }
            if cfg.get("service_name"):
                kwargs["service_name"] = str(cfg["service_name"])
            elif cfg.get("sid"):
                kwargs["sid"] = str(cfg["sid"])
            else:
                kwargs["service_name"] = str(cfg.get("database") or "ORCL")
            return oracledb.connect(**kwargs)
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
            version = ""
            try:
                cur.execute(
                    "SELECT version FROM product_component_version WHERE product LIKE 'Oracle%'"
                )
                row = cur.fetchone()
                version = str(row[0]) if row and row[0] else ""
            except Exception:  # noqa: BLE001
                cur.execute("SELECT 1 FROM DUAL")
                row = cur.fetchone()
                version = str(row[0]) if row else ""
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
            "server_version": f"Oracle {version}".strip(),
        }

    def discover_schema(self, table: str | None = None) -> list[ColumnSpec]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            if table is None:
                cur.execute(
                    "SELECT table_name FROM all_tables WHERE owner = :owner ORDER BY table_name",
                    {"owner": self._owner},
                )
                rows = cur.fetchall()
                cur.close()
                return [
                    ColumnSpec(name=r[0], source_type="table", target_type="String", nullable=False)
                    for r in rows
                ]
            cur.execute(
                "SELECT column_name, data_type, data_length, data_precision, data_scale, nullable "
                "FROM all_tab_columns WHERE owner = :owner AND table_name = :table ORDER BY column_id",
                {"owner": self._owner, "table": str(table).upper()},
            )
            rows = cur.fetchall()
            cur.close()
            if not rows:
                raise ConnectorError("E_TABLE_NOT_FOUND", f"Oracle 表不存在: {table}")
            candidates = set(self.cursor_keys())
            specs: list[ColumnSpec] = []
            for name, data_type, data_len, precision, scale, nullable in rows:
                dtype = str(data_type).lower()
                if dtype in ("number", "numeric", "decimal") and precision is not None:
                    source_type = f"{dtype}({precision},{scale or 0})"
                elif dtype in ("varchar2", "nvarchar2", "char", "nchar") and data_len:
                    source_type = f"{dtype}({data_len})"
                else:
                    source_type = dtype
                target = oracle_to_clickhouse(source_type)
                is_cursor = name in candidates and target in (
                    "Int16", "Int32", "Int64", "Date", "DateTime",
                )
                specs.append(
                    ColumnSpec(
                        name=str(name),
                        source_type=source_type,
                        target_type=target,
                        nullable=str(nullable).upper() == "Y" and not is_cursor,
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
        q_table = f"{_quote_ident(self._owner)}.{_quote_ident(str(table).upper())}"
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.arraysize = size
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
        q_table = f"{_quote_ident(self._owner)}.{_quote_ident(str(table).upper())}"
        q_key = _quote_ident(str(cursor_key).upper())
        conn = self._connect()
        try:
            cur = conn.cursor()
            while True:
                if last_value == "":
                    sql = f"SELECT * FROM {q_table} ORDER BY {q_key} ASC FETCH FIRST {size} ROWS ONLY"
                    cur.execute(sql)
                else:
                    sql = (
                        f"SELECT * FROM {q_table} WHERE {q_key} > :last ORDER BY {q_key} ASC "
                        f"FETCH FIRST {size} ROWS ONLY"
                    )
                    cur.execute(sql, {"last": last_value})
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
