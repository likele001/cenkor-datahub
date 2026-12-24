"""ClickHouse ODS 写入：建表（03 篇 6.2 约定）、批量写入、按批次回滚。"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import clickhouse_connect

from app.config import settings
from app.connector.base import ColumnSpec, ConnectorError

logger = logging.getLogger("datahub.worker.sink")

TZ = ZoneInfo("Asia/Shanghai")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SCHEMA_MAP = {
    "ods": "datahub_ods",
    "dwd": "datahub_dwd",
    "dws": "datahub_dws",
    "ads": "datahub_ads",
}


def resolve_ch_database(schema: str) -> str:
    s = (schema or "ods").strip()
    return _SCHEMA_MAP.get(s, s)


def _q(name: str) -> str:
    if not _IDENT_RE.match(name or ""):
        raise ConnectorError("E_SCHEMA_DRIFT", f"非法 ClickHouse 标识符: {name}")
    return f"`{name}`"


def _lit(value: str) -> str:
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


class OdsSink:
    """ODS 表写入器；每次任务结束由引擎调用 close()。"""

    def __init__(self) -> None:
        self._client: Any = None

    @property
    def client(self) -> Any:
        if self._client is None:
            try:
                self._client = clickhouse_connect.get_client(
                    host=settings.CLICKHOUSE_HOST,
                    port=settings.CLICKHOUSE_HTTP_PORT,
                    username=settings.CLICKHOUSE_USER,
                    password=settings.CLICKHOUSE_PASSWORD,
                    connect_timeout=5,
                    send_receive_timeout=60,
                )
            except Exception as exc:  # noqa: BLE001
                raise ConnectorError("E_SINK_WRITE_FAILED", f"ClickHouse 连接失败: {exc}", retryable=True) from exc
        return self._client

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:  # noqa: BLE001
                pass
            self._client = None

    def ensure_table(self, db: str, table: str, columns: list[ColumnSpec]) -> None:
        qdb, qtbl = _q(db), _q(table)
        try:
            db_exists = self.client.query(
                "SELECT count() FROM system.databases WHERE name = {name:String}",
                parameters={"name": db},
            ).result_rows[0][0]
            if not db_exists:
                self.client.command(f"CREATE DATABASE IF NOT EXISTS {qdb}")
            rows = self.client.query(
                "SELECT name FROM system.columns WHERE database = {db:String} AND table = {tbl:String}",
                parameters={"db": db, "tbl": table},
            ).result_rows
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError("E_SINK_WRITE_FAILED", f"ClickHouse 元数据查询失败: {exc}", retryable=True) from exc

        expected = [c.name for c in columns] + ["_batch_id", "_source_table", "_ingested_at"]
        for name in expected:
            _q(name)
        if rows:
            existing = {r[0] for r in rows}
            missing = sorted(set(expected) - existing)
            extra = sorted(existing - set(expected))
            if missing or extra:
                raise ConnectorError(
                    "E_SCHEMA_DRIFT",
                    f"ODS 表 {db}.{table} 结构与源不一致: missing={missing} extra={extra}",
                )
            return

        defs: list[str] = []
        for c in columns:
            t = c.target_type
            if c.nullable and not t.startswith("Nullable("):
                t = f"Nullable({t})"
            defs.append(f"    {_q(c.name)} {t}")
        defs.append("    `_batch_id` String")
        defs.append("    `_source_table` String")
        defs.append("    `_ingested_at` DateTime DEFAULT now()")

        by_name = {c.name: c for c in columns}
        date_candidates = [c for c in columns if c.target_type in ("DateTime", "Date")]
        # TTL/分区列优先用非空列；只有可空列时用 assumeNotNull 包一层，避免 BAD_TTL_EXPRESSION
        date_spec = None
        for cand in ("updated_at", "created_at"):
            spec = by_name.get(cand)
            if spec is not None and spec.target_type in ("DateTime", "Date") and not spec.nullable:
                date_spec = spec
                break
        if date_spec is None:
            for spec in date_candidates:
                if not spec.nullable:
                    date_spec = spec
                    break
        if date_spec is None and date_candidates:
            date_spec = date_candidates[0]
        date_expr = None
        if date_spec is not None:
            date_expr = _q(date_spec.name) if not date_spec.nullable else f"assumeNotNull({_q(date_spec.name)})"
        updated_at = by_name.get("updated_at")
        ver_col = None
        if updated_at is not None and updated_at.target_type == "DateTime":
            ver_col = _q("updated_at") if not updated_at.nullable else f"assumeNotNull({_q('updated_at')})"
        engine = f"ReplacingMergeTree({ver_col})" if ver_col else "ReplacingMergeTree()"
        partition = f"toYYYYMM({date_expr})" if date_expr else "tuple()"
        order = f"({_q('id')})" if "id" in by_name else "tuple()"
        ttl = f"TTL {date_expr} + INTERVAL 12 MONTH\n" if date_expr else ""
        # CSV/Excel 推断的列默认 Nullable，ClickHouse 24.8 默认禁止 Nullable 排序列
        table_settings = "index_granularity = 8192"
        if "id" in by_name and by_name["id"].nullable:
            table_settings += ", allow_nullable_key = 1"
        ddl = (
            f"CREATE TABLE IF NOT EXISTS {qdb}.{qtbl} (\n"
            + ",\n".join(defs)
            + f"\n)\nENGINE = {engine}\nPARTITION BY {partition}\nORDER BY {order}\n{ttl}"
            + f"SETTINGS {table_settings}"
        )
        try:
            self.client.command(ddl)
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError("E_SINK_WRITE_FAILED", f"创建 ODS 表失败: {exc}", retryable=True) from exc

    def insert_batch(
        self,
        db: str,
        table: str,
        columns: list[ColumnSpec],
        rows: list[dict[str, Any]],
        batch_id: str,
        source_table: str,
    ) -> None:
        col_names = [c.name for c in columns] + ["_batch_id", "_source_table"]
        data: list[list[Any]] = []
        for row in rows:
            line: list[Any] = []
            for c in columns:
                v = row.get(c.name)
                if isinstance(v, datetime):
                    if v.tzinfo is not None:
                        v = v.astimezone(TZ).replace(tzinfo=None)
                elif isinstance(v, (dict, list)):
                    v = json.dumps(v, ensure_ascii=False)
                line.append(v)
            line.extend([batch_id, source_table])
            data.append(line)
        try:
            self.client.insert(table=table, data=data, column_names=col_names, database=db)
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError("E_SINK_WRITE_FAILED", f"ClickHouse 写入失败: {exc}", retryable=True) from exc

    def delete_batch(self, db: str, table: str, batch_id: str) -> None:
        """删除某批已写入部分（失败重试后的兜底清理）。"""
        try:
            self.client.command(
                f"ALTER TABLE {_q(db)}.{_q(table)} DELETE WHERE `_batch_id` = {_lit(batch_id)} "
                "SETTINGS mutations_sync = 1"
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[sink] 删除批次 %s 失败: %s", batch_id, exc)
