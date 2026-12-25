"""MySQL 连接器：full / incremental / cdc（binlog 轮询）。"""
from __future__ import annotations

import re
import time
from datetime import date, datetime
from typing import Any, Iterator

import pymysql
from pymysql.cursors import DictCursor, SSDictCursor

from app.connector.base import BaseConnector, ColumnSpec, ConnectorError, ExtractBatch
from app.connector.registry import register
from app.connector.typemap import mysql_to_clickhouse, normalize_value

_IDENT_RE = re.compile(r"^[A-Za-z0-9_$]+$")


def _quote_ident(name: str) -> str:
    if not _IDENT_RE.match(name or ""):
        raise ConnectorError("E_CONFIG_INVALID", f"非法标识符: {name}")
    return f"`{name}`"


def _cursor_str(value: Any) -> str:
    if isinstance(value, datetime):
        if value.microsecond:
            return value.strftime("%Y-%m-%d %H:%M:%S.%f")
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    return "" if value is None else str(value)


def _map_exception(exc: Exception) -> ConnectorError:
    errno = exc.args[0] if getattr(exc, "args", None) else None
    msg = str(exc)
    if errno == 1045:
        return ConnectorError("E_AUTH_FAILED", f"MySQL 账号或密码错误: {msg}")
    if errno in (1044, 1142, 1143, 1227):
        return ConnectorError("E_PERMISSION_DENIED", f"MySQL 权限不足: {msg}")
    if errno == 1146:
        return ConnectorError("E_TABLE_NOT_FOUND", f"MySQL 表不存在: {msg}")
    if errno in (2002, 2003, 2006, 2013):
        return ConnectorError("E_CONN_REFUSED", f"MySQL 连接失败: {msg}", retryable=True)
    return ConnectorError("E_CONN_REFUSED", f"MySQL 错误: {msg}", retryable=True)


def _remap_binlog_values(
    values: dict[str, Any], columns: list[ColumnSpec]
) -> dict[str, Any]:
    """把 binlog 事件里的 UNKNOWN_COL{i} 按列序号还原为真实列名。

    当源库 `binlog_row_metadata=MINIMAL`（MySQL 默认）时，pymysql-replication
    拿不到列名，只能给出 UNKNOWN_COL0..N；TableMapEvent 的列顺序与
    information_schema.columns 的 ordinal_position 一致，这里按 discover_schema
    的顺序做位置映射，无需修改源库 binlog 配置。
    """
    if not values:
        return values
    keys = list(values.keys())
    if not all(str(k).startswith("UNKNOWN_COL") for k in keys):
        return values

    def _idx(key: Any) -> int:
        try:
            return int(str(key).rsplit("COL", 1)[-1])
        except (ValueError, IndexError):
            return 0

    ordered = [values[k] for k in sorted(keys, key=_idx)]
    if len(ordered) > len(columns):
        return values
    return {columns[i].name: ordered[i] for i in range(len(ordered))}


@register
class MySQLConnector(BaseConnector):
    type_key = "mysql"
    supported_modes = ("full", "incremental", "cdc")
    description = "MySQL 只读源（全量 / 增量游标 / binlog CDC）"

    def _connect(self, cursorclass=None):
        cfg = self.config
        if not cfg.get("host") or not cfg.get("database"):
            raise ConnectorError("E_CONFIG_INVALID", "mysql config 缺少 host/database")
        user = self.secret.get("user")
        if not user:
            raise ConnectorError("E_CONFIG_INVALID", "mysql secret 缺少 user")
        kwargs: dict[str, Any] = {
            "host": cfg["host"],
            "port": int(cfg.get("port", 3306)),
            "user": user,
            "password": self.secret.get("password", ""),
            "database": cfg["database"],
            "charset": cfg.get("charset", "utf8mb4"),
            "connect_timeout": int(cfg.get("connect_timeout", 10)),
            "read_timeout": int(cfg.get("read_timeout", 120)),
            "autocommit": True,
        }
        if cursorclass is not None:
            kwargs["cursorclass"] = cursorclass
        if cfg.get("tls"):
            kwargs["ssl"] = {"ssl": True}
        try:
            return pymysql.connect(**kwargs)
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc

    def test_connection(self) -> dict[str, Any]:
        started = time.perf_counter()
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT VERSION()")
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

    def _visible_tables(self, conn) -> list[str]:
        include = set(self.config.get("include_tables") or [])
        exclude = set(self.config.get("exclude_tables") or [])
        with conn.cursor() as cur:
            cur.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = %s AND table_type = 'BASE TABLE' ORDER BY table_name",
                (self.config["database"],),
            )
            tables = [r[0] for r in cur.fetchall()]
        result = []
        for t in tables:
            if include and t not in include:
                continue
            if t in exclude:
                continue
            result.append(t)
        return result

    def discover_schema(self, table: str | None = None) -> list[ColumnSpec]:
        conn = self._connect()
        try:
            if table is None:
                return [
                    ColumnSpec(name=t, source_type="table", target_type="String", nullable=False)
                    for t in self._visible_tables(conn)
                ]
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT column_name, column_type, is_nullable, column_key "
                    "FROM information_schema.columns "
                    "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
                    (self.config["database"], table),
                )
                rows = cur.fetchall()
            if not rows:
                raise ConnectorError("E_TABLE_NOT_FOUND", f"MySQL 表不存在: {table}")
            cursor_candidates = set(self.cursor_keys())
            specs: list[ColumnSpec] = []
            for name, col_type, is_null, col_key in rows:
                target = mysql_to_clickhouse(col_type)
                is_cursor = name in cursor_candidates and target in (
                    "Int16", "Int32", "Int64", "Date", "DateTime",
                )
                nullable = is_null == "YES" and col_key != "PRI" and not is_cursor
                specs.append(
                    ColumnSpec(
                        name=name,
                        source_type=col_type,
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
        conn = self._connect(cursorclass=SSDictCursor)
        try:
            with conn.cursor() as cur:
                cur.execute(f"SELECT * FROM {_quote_ident(table)}")
                while True:
                    rows = cur.fetchmany(size)
                    if not rows:
                        break
                    norm = [{k: normalize_value(v) for k, v in r.items()} for r in rows]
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
        meta = cursor.get("meta_json") or {}
        # 同秒批量写入时，仅用 updated_at > last 会丢掉跨批同时间戳的行；
        # 有 id 主键且游标非 id 时，采用 (cursor_key, id) 复合键严格推进，last_id 存 meta_json。
        has_id_tiebreak = "id" in col_names and cursor_key != "id"
        last_id = meta.get("last_id") if has_id_tiebreak else None
        q_table = _quote_ident(table)
        q_key = _quote_ident(cursor_key)
        q_id = _quote_ident("id") if has_id_tiebreak else ""
        order_sql = (
            f"ORDER BY {q_key} ASC, {q_id} ASC" if has_id_tiebreak else f"ORDER BY {q_key} ASC"
        )
        conn = self._connect(cursorclass=DictCursor)
        try:
            with conn.cursor() as cur:
                while True:
                    if last_value == "":
                        cur.execute(f"SELECT * FROM {q_table} {order_sql} LIMIT %s", (size,))
                    elif has_id_tiebreak and last_id is not None:
                        cur.execute(
                            f"SELECT * FROM {q_table} WHERE ({q_key} > %s OR ({q_key} = %s AND {q_id} > %s)) "
                            f"{order_sql} LIMIT %s",
                            (last_value, last_value, int(last_id), size),
                        )
                    else:
                        cur.execute(
                            f"SELECT * FROM {q_table} WHERE {q_key} > %s {order_sql} LIMIT %s",
                            (last_value, size),
                        )
                    rows = cur.fetchall()
                    if not rows:
                        break
                    norm = [{k: normalize_value(v) for k, v in r.items()} for r in rows]
                    last_value = _cursor_str(rows[-1][cursor_key])
                    next_last_id = None
                    if has_id_tiebreak and rows[-1].get("id") is not None:
                        next_last_id = int(rows[-1]["id"])
                    last_id = next_last_id
                    yield ExtractBatch(
                        table=table,
                        columns=columns,
                        rows=norm,
                        cursor_value=last_value,
                        meta={"last_id": next_last_id},
                    )
                    if len(rows) < size:
                        break
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        finally:
            conn.close()

    def cdc_initial_checkpoint(self, table: str) -> dict[str, Any]:
        """首次启动取当前 binlog 末位（默认只捕获任务创建后的变更）；earliest 则从头读。"""
        start_from = str(self.config.get("cdc_start_from") or "latest").lower()
        if start_from == "earliest":
            return {}
        return self._master_status()

    def _master_status(self) -> dict[str, Any]:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                try:
                    cur.execute("SHOW MASTER STATUS")
                except Exception:  # noqa: BLE001 - MySQL 8.4+ 改名 SHOW BINARY LOG STATUS
                    cur.execute("SHOW BINARY LOG STATUS")
                row = cur.fetchone()
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError(
                "E_CONFIG_INVALID",
                f"读取 MySQL binlog 位点失败（需要 binlog 开启及 REPLICATION CLIENT 权限）: {exc}",
            ) from exc
        finally:
            conn.close()
        if not row:
            raise ConnectorError(
                "E_CONFIG_INVALID",
                "MySQL 未开启 binlog（SHOW MASTER STATUS 为空），无法启用 cdc 模式",
            )
        return {"file": str(row[0]), "pos": int(row[1])}

    def extract_cdc(
        self, table: str, cursor: dict[str, Any], batch_size: int
    ) -> Iterator[ExtractBatch]:
        """binlog 增量读取：按 sync_cursor.meta_json={file,pos} 续传，解码写/更新/删除事件。

        - insert/update 输出 after image 且 op=upsert；
        - delete 输出 before image 且 op=delete（由监听进程按主键从 ODS 删除）；
        - meta.event_ts 记录最后事件时间戳（秒），用于计算端到端延迟。
        """
        cfg = self.config
        try:
            from pymysqlreplication import BinLogStreamReader
            from pymysqlreplication.row_event import (
                DeleteRowsEvent,
                UpdateRowsEvent,
                WriteRowsEvent,
            )
        except ImportError as exc:
            raise ConnectorError("E_CONFIG_INVALID", "未安装 mysql-replication 依赖") from exc
        size = min(int(batch_size), self.max_batch_rows)
        columns = self.discover_schema(table)
        meta = (cursor or {}).get("meta_json") or {}
        stream_kwargs: dict[str, Any] = {
            "connection_settings": {
                "host": cfg["host"],
                "port": int(cfg.get("port", 3306)),
                "user": self.secret.get("user", ""),
                "passwd": self.secret.get("password", ""),
                "charset": cfg.get("charset", "utf8mb4"),
            },
            "server_id": int(cfg.get("server_id") or 5401),
            "blocking": False,
            "resume_stream": True,
            "only_events": [WriteRowsEvent, UpdateRowsEvent, DeleteRowsEvent],
            "only_tables": [table],
            "only_schemas": [cfg["database"]],
        }
        if meta.get("file") and meta.get("pos"):
            stream_kwargs["log_file"] = meta["file"]
            stream_kwargs["log_pos"] = int(meta["pos"])
        elif str(cfg.get("cdc_start_from") or "latest").lower() != "earliest":
            pos = self._master_status()
            stream_kwargs["log_file"] = pos["file"]
            stream_kwargs["log_pos"] = pos["pos"]
        try:
            stream = BinLogStreamReader(**stream_kwargs)
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        batch: list[dict[str, Any]] = []
        ops: list[str] = []
        last_ts = 0
        try:
            for event in stream:
                ts = int(getattr(event, "timestamp", 0) or 0)
                if ts > 0:
                    last_ts = ts
                is_delete = isinstance(event, DeleteRowsEvent)
                is_update = isinstance(event, UpdateRowsEvent)
                for row in getattr(event, "rows", None) or []:
                    if is_delete:
                        values = row.get("before_values") or row.get("values") or {}
                        op = "delete"
                    elif is_update:
                        values = row.get("after_values") or row.get("values") or {}
                        op = "upsert"
                    else:
                        values = row.get("values") or row.get("after_values") or {}
                        op = "upsert"
                    batch.append(
                        {
                            k: normalize_value(v)
                            for k, v in _remap_binlog_values(values, columns).items()
                        }
                    )
                    ops.append(op)
                # 仅在事件边界产出批次：同一 binlog 事件内的行共享一个位点，
                # 若在事件中途切批后崩溃，断点已越过该事件会丢掉事件剩余行。
                if batch and len(batch) >= size:
                    yield ExtractBatch(
                        table=table,
                        columns=columns,
                        rows=batch,
                        cursor_value="",
                        ops=ops,
                        meta={
                            "file": str(stream.log_file or ""),
                            "pos": int(stream.log_pos or 0),
                            "event_ts": last_ts,
                        },
                    )
                    batch, ops = [], []
            if batch:
                yield ExtractBatch(
                    table=table,
                    columns=columns,
                    rows=batch,
                    cursor_value="",
                    ops=ops,
                    meta={
                        "file": str(stream.log_file or ""),
                        "pos": int(stream.log_pos or 0),
                        "event_ts": last_ts,
                    },
                )
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _map_exception(exc) from exc
        finally:
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass
