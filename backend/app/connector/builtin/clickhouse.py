"""ClickHouse 连接器：full / incremental（只读源，复用 clickhouse-connect）。"""
from __future__ import annotations

import re
import time
from datetime import date, datetime
from typing import Any, Iterator

import clickhouse_connect

from app.connector.base import BaseConnector, ColumnSpec, ConnectorError, ExtractBatch
from app.connector.registry import register
from app.connector.typemap import clickhouse_to_clickhouse, normalize_value

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _quote_ident(name: str) -> str:
    if not _IDENT_RE.match(name or ""):
        raise ConnectorError("E_CONFIG_INVALID", f"非法标识符: {name}")
    return f"`{name}`"


def _cursor_str(value: Any) -> str:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    return "" if value is None else str(value)


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _map_exception(exc: Exception) -> ConnectorError:
    msg = str(exc)
    lowered = msg.lower()
    if "authentication failed" in lowered or "password" in lowered and "incorrect" in lowered:
        return ConnectorError("E_AUTH_FAILED", f"ClickHouse 账号或密码错误: {msg}")
    if "not enough privileges" in lowered or "permission" in lowered:
        return ConnectorError("E_PERMISSION_DENIED", f"ClickHouse 权限不足: {msg}")
    if "unknown table" in lowered or "doesn't exist" in lowered or "not found" in lowered:
        return ConnectorError("E_TABLE_NOT_FOUND", f"ClickHouse 表不存在: {msg}")
    if "connection refused" in lowered or "timed out" in lowered or "timeout" in lowered:
        return ConnectorError("E_CONN_REFUSED", f"ClickHouse 连接失败: {msg}", retryable=True)
    return ConnectorError("E_CONN_REFUSED", f"ClickHouse 错误: {msg}", retryable=True)


@register
class ClickHouseConnector(BaseConnector):
    type_key = "clickhouse"
    supported_modes = ("full", "incremental")
    description = "ClickHouse 只读源（全量 / 增量游标）"
    max_batch_rows = 50000

    @property
    def _database(self) -> str:
        return self.config.get("database") or "default"

    def _client(self):
        cfg = self.config
        if not cfg.get("host"):
            raise ConnectorError("E_CONFIG_INVALID", "clickhouse config 缺少 host")
        username = self.secret.get("user") or cfg.get("user") or "default"
        password = self.secret.get("password", "")
        try:
            return clickhouse_connect.get_client(
                host=str(cfg["host"]),
                port=int(cfg.get("port", 8123)),
                username=str(username),
                password=str(password),
                database=str(self._database),
                connect_timeout=int(cfg.get("connect_timeout", 5)),
                send_receive_timeout=int(cfg.get("send_receive_timeout", 60)),
                secure=_as_bool(cfg.get("secure", False)),
            )
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc

    def cursor_keys(self) -> list[str]:
        return ["updated_at", "created_at", "id"]

    def test_connection(self) -> dict[str, Any]:
        started = time.perf_counter()
        client = self._client()
        try:
            version = str(getattr(client, "server_version", "") or "")
            if not version:
                res = client.query("SELECT version()")
                version = str(res.result_rows[0][0]) if res.result_rows else ""
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass
        return {
            "ok": True,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "message": "连接成功",
            "server_version": f"ClickHouse {version}".strip(),
        }

    def discover_schema(self, table: str | None = None) -> list[ColumnSpec]:
        client = self._client()
        try:
            if table is None:
                res = client.query(
                    "SELECT name FROM system.tables WHERE database = {db:String} ORDER BY name",
                    parameters={"db": self._database},
                )
                return [
                    ColumnSpec(name=r[0], source_type="table", target_type="String", nullable=False)
                    for r in res.result_rows
                ]
            res = client.query(
                "SELECT name, type FROM system.columns "
                "WHERE database = {db:String} AND table = {tbl:String} ORDER BY position",
                parameters={"db": self._database, "tbl": table},
            )
            rows = res.result_rows
            if not rows:
                raise ConnectorError("E_TABLE_NOT_FOUND", f"ClickHouse 表不存在: {table}")
            candidates = set(self.cursor_keys())
            specs: list[ColumnSpec] = []
            for name, ch_type in rows:
                raw_type = str(ch_type)
                target = clickhouse_to_clickhouse(raw_type)
                nullable = "nullable(" in raw_type.lower()
                is_cursor = name in candidates and (
                    target.startswith("Int")
                    or target.startswith("UInt")
                    or target in ("Date", "DateTime")
                )
                specs.append(
                    ColumnSpec(
                        name=str(name),
                        source_type=raw_type,
                        target_type=target,
                        nullable=nullable and not is_cursor,
                        is_cursor=is_cursor,
                    )
                )
            return specs
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass

    def extract_full(self, table: str, batch_size: int) -> Iterator[ExtractBatch]:
        size = min(int(batch_size), self.max_batch_rows)
        columns = self.discover_schema(table)
        names = [c.name for c in columns]
        client = self._client()
        try:
            sql = f"SELECT * FROM {_quote_ident(self._database)}.{_quote_ident(table)}"
            pending: list[dict[str, Any]] = []
            with client.query_row_block_stream(sql, settings={"max_block_size": size}) as stream:
                for block in stream:
                    for row in block:
                        pending.append(
                            {name: normalize_value(value) for name, value in zip(names, row)}
                        )
                        if len(pending) >= size:
                            yield ExtractBatch(
                                table=table, columns=columns, rows=pending, cursor_value=""
                            )
                            pending = []
            if pending:
                yield ExtractBatch(table=table, columns=columns, rows=pending, cursor_value="")
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass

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
        q_table = f"{_quote_ident(self._database)}.{_quote_ident(table)}"
        q_key = _quote_ident(cursor_key)
        client = self._client()
        try:
            while True:
                if last_value == "":
                    sql = f"SELECT * FROM {q_table} ORDER BY {q_key} ASC LIMIT {size}"
                    params: dict[str, Any] | None = None
                else:
                    sql = (
                        f"SELECT * FROM {q_table} WHERE {q_key} > {{last:String}} "
                        f"ORDER BY {q_key} ASC LIMIT {size}"
                    )
                    params = {"last": last_value}
                res = client.query(sql, parameters=params)
                rows = res.result_rows
                if not rows:
                    break
                names = list(res.column_names)
                norm = [
                    {name: normalize_value(value) for name, value in zip(names, row)}
                    for row in rows
                ]
                last_raw = rows[-1][names.index(cursor_key)]
                last_value = _cursor_str(last_raw)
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
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass
