"""达梦数据库（DM8）连接器：full / incremental（依赖达梦官方 dmPython 驱动）。"""
from __future__ import annotations

import re
import time
from datetime import date, datetime
from typing import Any, Iterator

from app.connector.base import BaseConnector, ColumnSpec, ConnectorError, ExtractBatch
from app.connector.registry import register
from app.connector.typemap import normalize_value, oracle_to_clickhouse

try:
    import dmPython  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - 达梦驱动非公开 PyPI 包，按需安装
    dmPython = None  # type: ignore[assignment]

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
    if "invalid username/password" in lowered or "password" in lowered and "error" in lowered or "-2501" in lowered:
        return ConnectorError("E_AUTH_FAILED", f"达梦账号或密码错误: {msg}")
    if "invalid table or view" in lowered or "-2106" in lowered or "不存在" in msg:
        return ConnectorError("E_TABLE_NOT_FOUND", f"达梦表不存在: {msg}")
    if "no privilege" in lowered or "权限" in msg:
        return ConnectorError("E_PERMISSION_DENIED", f"达梦权限不足: {msg}")
    return ConnectorError("E_CONN_REFUSED", f"达梦错误: {msg}", retryable=True)


@register
class DmConnector(BaseConnector):
    type_key = "dm"
    supported_modes = ("full", "incremental")
    description = "达梦数据库 DM8（需安装官方 dmPython 驱动）"
    max_batch_rows = 50000

    @property
    def _owner(self) -> str:
        raw = self.config.get("schema") or self.secret.get("user") or ""
        return str(raw).upper()

    def _connect(self):
        if dmPython is None:
            raise ConnectorError(
                "E_CONFIG_INVALID",
                "未安装达梦官方 dmPython 驱动，请在服务器安装 dmPython 后重试",
            )
        cfg = self.config
        if not cfg.get("host"):
            raise ConnectorError("E_CONFIG_INVALID", "dm config 缺少 host")
        user = self.secret.get("user")
        if not user:
            raise ConnectorError("E_CONFIG_INVALID", "dm secret 缺少 user")
        try:
            return dmPython.connect(
                user=str(user),
                password=str(self.secret.get("password", "")),
                server=str(cfg["host"]),
                port=int(cfg.get("port", 5236)),
                connection_timeout=int(cfg.get("connect_timeout", 5)),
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
            cur.execute("SELECT BANNER FROM V$VERSION WHERE ROWNUM = 1")
            row = cur.fetchone()
            version = str(row[0]) if row and row[0] else "DM"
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
                    "SELECT TABLE_NAME FROM ALL_TABLES WHERE OWNER = ? ORDER BY TABLE_NAME",
                    (self._owner,),
                )
                rows = cur.fetchall()
                cur.close()
                return [
                    ColumnSpec(name=r[0], source_type="table", target_type="String", nullable=False)
                    for r in rows
                ]
            cur.execute(
                "SELECT COLUMN_NAME, DATA_TYPE, DATA_LENGTH, DATA_PRECISION, DATA_SCALE, NULLABLE "
                "FROM ALL_TAB_COLUMNS WHERE OWNER = ? AND TABLE_NAME = ? ORDER BY COLUMN_ID",
                (self._owner, str(table).upper()),
            )
            rows = cur.fetchall()
            cur.close()
            if not rows:
                raise ConnectorError("E_TABLE_NOT_FOUND", f"达梦表不存在: {table}")
            candidates = set(self.cursor_keys())
            specs: list[ColumnSpec] = []
            for name, data_type, data_len, precision, scale, nullable in rows:
                dtype = str(data_type).lower()
                if dtype in ("number", "numeric", "decimal", "dec") and precision is not None:
                    source_type = f"{dtype}({precision},{scale or 0})"
                elif dtype in ("varchar", "varchar2", "char", "nvarchar", "nchar") and data_len:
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
                        nullable=str(nullable).upper() in ("Y", "YES", "1") and not is_cursor,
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
                    cur.execute(f"SELECT * FROM {q_table} ORDER BY {q_key} ASC")
                else:
                    cur.execute(
                        f"SELECT * FROM {q_table} WHERE {q_key} > ? ORDER BY {q_key} ASC",
                        (last_value,),
                    )
                rows = cur.fetchmany(size)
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
