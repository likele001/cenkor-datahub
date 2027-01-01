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


def _sql_lit(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, datetime):
        return _lit(value.isoformat(sep=" "))
    return _lit(str(value))


def _unwrap_ch_type(ch_type: str) -> str:
    t = (ch_type or "").strip()
    for _ in range(4):
        low = t.lower()
        if low.startswith("nullable(") and t.endswith(")"):
            t = t[9:-1].strip()
        elif low.startswith("lowcardinality(") and t.endswith(")"):
            t = t[15:-1].strip()
        else:
            break
    return t


def base_ch_type(ch_type: str) -> str:
    """归一化 ClickHouse 类型用于漂移比较：剥 Nullable/LowCardinality，String/FixedString/Decimal 归族。

    MySQL varchar(n) / char / text / enum 都映射为 String，Nullable 差异也不视为类型冲突。
    """
    t = _unwrap_ch_type(ch_type)
    base = t.split("(", 1)[0].strip().lower()
    if base in ("string", "fixedstring"):
        return "String"
    if base in ("decimal", "decimal32", "decimal64", "decimal128", "decimal256"):
        return "Decimal"
    if base in ("int8", "int16", "int32", "int64", "int128"):
        return "Int"
    return t


def ch_types_compatible(existing_type: str, target_type: str) -> bool:
    return base_ch_type(existing_type) == base_ch_type(target_type)


def analyze_schema_drift(
    existing_types: dict[str, str], columns: list[ColumnSpec]
) -> dict[str, Any]:
    """对比 ODS 现有列与源端列：added=需追加列，extra=ODS 多余列（宽容忽略），incompatible=不可写冲突。"""
    expected_set = {c.name for c in columns}
    existing_set = set(existing_types)
    added = [c.name for c in columns if c.name not in existing_set]
    extra = sorted(n for n in existing_set - expected_set if not n.startswith("_"))
    incompatible = [
        {"column": c.name, "existing": existing_types[c.name], "target": c.target_type}
        for c in columns
        if c.name in existing_types
        and not ch_types_compatible(existing_types[c.name], c.target_type)
    ]
    return {"added": added, "extra": extra, "incompatible": incompatible}


def _split_tolerable(
    incompatible: list[dict[str, Any]], batch_rows: list[dict[str, Any]] | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把「实际能写进去」的类型冲突从硬错误里摘出来，避免假漂移把整批作业打死。

    宽容两类（都不丢数据、不改列语义）：
    1. ODS 现列已是字符串族：源端数字值由 insert_batch 转成字符串落库，天然可写；
    2. 本批次该列全为 NULL：增量首轮样本推断不出类型（会退化成 String），
       但写进去的只有 NULL，任何列类型都能接。
    batch_rows 为 None（调用方没传批次数据）时保持原严格语义。
    """
    if batch_rows is None:
        return incompatible, []
    kept: list[dict[str, Any]] = []
    tolerated: list[dict[str, Any]] = []
    for item in incompatible:
        name = item["column"]
        if base_ch_type(item["existing"]) == "String":
            tolerated.append({**item, "reason": "existing_string_family"})
            continue
        if all(row.get(name) is None for row in batch_rows):
            tolerated.append({**item, "reason": "batch_all_null"})
            continue
        kept.append(item)
    return kept, tolerated


def _column_def(name: str, target_type: str, nullable: bool) -> str:
    t = target_type if target_type.startswith("Nullable(") else (
        f"Nullable({target_type})" if nullable else target_type
    )
    return f"{_q(name)} {t}"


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

    def ensure_table(
        self,
        db: str,
        table: str,
        columns: list[ColumnSpec],
        batch_rows: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        qdb, qtbl = _q(db), _q(table)
        try:
            db_exists = self.client.query(
                "SELECT count() FROM system.databases WHERE name = {name:String}",
                parameters={"name": db},
            ).result_rows[0][0]
            if not db_exists:
                self.client.command(f"CREATE DATABASE IF NOT EXISTS {qdb}")
            rows = self.client.query(
                "SELECT name, type FROM system.columns WHERE database = {db:String} AND table = {tbl:String}",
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
            existing_types = {r[0]: r[1] for r in rows if not str(r[0]).startswith("_")}
            report = analyze_schema_drift(existing_types, columns)
            if report["incompatible"]:
                kept, tolerated = _split_tolerable(report["incompatible"], batch_rows)
                report["incompatible"] = kept
                if tolerated:
                    report["tolerated"] = tolerated
                    logger.warning(
                        "[sink] ODS 表 %s.%s 类型冲突已宽容处理（字符串族现列 / 本批次全 NULL）: %s",
                        db, table, tolerated,
                    )
            if report["incompatible"]:
                raise ConnectorError(
                    "E_SCHEMA_DRIFT",
                    f"ODS 表 {db}.{table} 存在不兼容列类型变更"
                    f"（varchar/text 等字符串族与 Nullable 差异已宽容归一）: {report['incompatible']}",
                )
            for c in columns:
                if c.name in report["added"]:
                    try:
                        self.client.command(
                            f"ALTER TABLE {qdb}.{qtbl} ADD COLUMN IF NOT EXISTS "
                            + _column_def(c.name, c.target_type, c.nullable)
                        )
                    except Exception as exc:  # noqa: BLE001
                        raise ConnectorError(
                            "E_SINK_WRITE_FAILED",
                            f"ODS 表 {db}.{table} 追加列 {c.name} 失败: {exc}",
                            retryable=True,
                        ) from exc
            # 新增数据出现 NULL 但 ODS 原列非空时，将列放宽为 Nullable，避免写入报错
            widened: list[str] = []
            for c in columns:
                existing_type = existing_types.get(c.name)
                if c.nullable and existing_type and not existing_type.startswith("Nullable("):
                    try:
                        self.client.command(
                            f"ALTER TABLE {qdb}.{qtbl} MODIFY COLUMN "
                            f"{_q(c.name)} Nullable({_unwrap_ch_type(existing_type)})"
                        )
                    except Exception as exc:  # noqa: BLE001
                        raise ConnectorError(
                            "E_SINK_WRITE_FAILED",
                            f"ODS 表 {db}.{table} 放宽列 {c.name} 可空失败: {exc}",
                            retryable=True,
                        ) from exc
                    widened.append(c.name)
            if report["added"] or report["extra"] or widened:
                logger.warning(
                    "[sink] ODS 表 %s.%s 结构漂移已兼容处理 added=%s extra(忽略)=%s nullable_widened=%s",
                    db, table, report["added"], report["extra"], widened,
                )
            return {"created": False, **report}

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
        return {"created": True, "added": [], "extra": [], "incompatible": []}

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
                elif v is not None and not isinstance(v, str) and base_ch_type(c.target_type) == "String":
                    # 源端同列混有数字/字符串时按字符串落库，避免 1 个整数把整批写挂
                    v = str(v)
                line.append(v)
            line.extend([batch_id, source_table])
            data.append(line)
        try:
            self.client.insert(table=table, data=data, column_names=col_names, database=db)
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ConnectorError("E_SINK_WRITE_FAILED", f"ClickHouse 写入失败: {exc}", retryable=True) from exc

    def delete_by_ids(
        self, db: str, table: str, key_column: str, values: list[Any]
    ) -> int:
        """按主键删除 ODS 行（CDC delete 事件）；同步 mutation 保证 FINAL 立即可见。

        正常更新通过 ReplacingMergeTree 去重；仅源端 DELETE 走本方法。
        返回尝试删除的键数量。
        """
        clean = [v for v in values if v is not None]
        if not clean:
            return 0
        if not _IDENT_RE.match(key_column or ""):
            raise ConnectorError("E_SCHEMA_DRIFT", f"非法删除键列: {key_column}")
        unique = list(dict.fromkeys(clean))
        qdb, qtbl, qkey = _q(db), _q(table), _q(key_column)
        for idx in range(0, len(unique), 500):
            chunk = unique[idx : idx + 500]
            cond = ", ".join(_sql_lit(v) for v in chunk)
            try:
                self.client.command(
                    f"ALTER TABLE {qdb}.{qtbl} DELETE WHERE {qkey} IN ({cond}) "
                    "SETTINGS mutations_sync = 1"
                )
            except Exception as exc:  # noqa: BLE001
                raise ConnectorError(
                    "E_SINK_WRITE_FAILED", f"ClickHouse 删除失败: {exc}", retryable=True
                ) from exc
        return len(unique)

    def delete_batch(self, db: str, table: str, batch_id: str) -> None:
        """删除某批已写入部分（失败重试后的兜底清理）。"""
        try:
            self.client.command(
                f"ALTER TABLE {_q(db)}.{_q(table)} DELETE WHERE `_batch_id` = {_lit(batch_id)} "
                "SETTINGS mutations_sync = 1"
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[sink] 删除批次 %s 失败: %s", batch_id, exc)
