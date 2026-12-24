"""类型映射与取值规范化（04 篇第 7 节）。"""
from __future__ import annotations

import base64
import json
import re
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from app.connector.base import ConnectorError

TZ = ZoneInfo("Asia/Shanghai")

_DECIMAL_RE = re.compile(r"\((\d+)\s*,\s*(\d+)\)")
_INT_RE = re.compile(r"\((\d+)\)")


def _base_type(source_type: str) -> str:
    return (source_type or "").strip().lower().split("(")[0].split()[0]


def _decimal_target(source_type: str) -> str:
    m = _DECIMAL_RE.search(source_type)
    if m:
        p, s = int(m.group(1)), int(m.group(2))
    else:
        p, s = 18, 4
    if p > 18:
        return f"Decimal256({p},{s})"
    return f"Decimal({p},{s})"


def mysql_to_clickhouse(source_type: str) -> str:
    """MySQL 列类型 → ClickHouse 类型。"""
    raw = (source_type or "").strip().lower()
    base = _base_type(raw)
    if base == "tinyint":
        m = _INT_RE.search(raw)
        if m and int(m.group(1)) == 1:
            return "Bool"
        return "Int16"
    if base in ("smallint", "year"):
        return "Int16"
    if base in ("int", "integer", "mediumint"):
        return "Int32"
    if base == "bigint":
        return "Int64"
    if base in ("decimal", "numeric", "dec", "fixed"):
        return _decimal_target(raw)
    if base in ("float", "double", "real", "double precision"):
        return "Float64"
    if base in ("varchar", "char", "text", "tinytext", "mediumtext", "longtext", "enum", "set", "time"):
        return "String"
    if base == "date":
        return "Date"
    if base in ("datetime", "timestamp"):
        return "DateTime"
    if base == "json":
        return "String"
    if base in ("blob", "tinyblob", "mediumblob", "longblob", "binary", "varbinary", "bit"):
        return "String"
    raise ConnectorError("E_TYPE_UNSUPPORTED", f"MySQL 类型无法映射: {source_type}")


def pg_to_clickhouse(source_type: str) -> str:
    """PostgreSQL 列类型 → ClickHouse 类型。"""
    raw = (source_type or "").strip().lower()
    base = _base_type(raw)
    if base in ("boolean", "bool"):
        return "Bool"
    if base in ("smallint", "int2"):
        return "Int16"
    if base in ("integer", "int", "int4", "serial", "smallserial", "serial2", "serial4"):
        return "Int32"
    if base in ("bigint", "int8", "bigserial", "serial8"):
        return "Int64"
    if base in ("numeric", "decimal"):
        return _decimal_target(raw)
    if base in ("real", "float4", "double", "double precision", "float8"):
        return "Float64"
    if base in (
        "varchar",
        "character varying",
        "char",
        "character",
        "bpchar",
        "text",
        "uuid",
        "inet",
        "cidr",
        "macaddr",
        "interval",
        "time",
        "time without time zone",
        "time with time zone",
        "xml",
        "name",
        "citext",
    ):
        return "String"
    if base == "date":
        return "Date"
    if base in ("timestamp", "timestamp without time zone", "timestamp with time zone", "timestamptz"):
        return "DateTime"
    if base in ("json", "jsonb"):
        return "String"
    if base == "bytea":
        return "String"
    raise ConnectorError("E_TYPE_UNSUPPORTED", f"PostgreSQL 类型无法映射: {source_type}")


def clickhouse_to_clickhouse(source_type: str) -> str:
    """ClickHouse 列类型 → 目标 ClickHouse 类型（剥掉 Nullable/LowCardinality，复杂类型转 String）。"""
    raw = (source_type or "").strip()
    inner = raw
    if inner.lower().startswith("nullable(") and inner.endswith(")"):
        inner = inner[9:-1].strip()
    if inner.lower().startswith("lowcardinality(") and inner.endswith(")"):
        inner = inner[15:-1].strip()
    lowered = inner.lower()
    base = lowered.split("(")[0].strip()
    if base in ("array", "map", "tuple", "nested", "variant", "object", "json"):
        return "String"
    if base in ("enum8", "enum16", "fixedstring", "uuid", "ipv4", "ipv6", "string"):
        return "String"
    if base in ("bool", "boolean"):
        return "Bool"
    if base in ("int8", "int16", "int32", "int64", "int128", "int256",
                "uint8", "uint16", "uint32", "uint64", "uint128", "uint256"):
        return inner
    if base in ("float32", "float64"):
        return "Float64"
    if base in ("decimal", "decimal32", "decimal64", "decimal128", "decimal256"):
        m = _DECIMAL_RE.search(inner)
        if m:
            p, s = int(m.group(1)), int(m.group(2))
            return f"Decimal256({p},{s})" if p > 18 else f"Decimal({p},{s})"
        return "Decimal(18,4)"
    if base == "date32":
        return "Date"
    if base == "date":
        return "Date"
    if base in ("datetime", "datetime64"):
        return "DateTime"
    if base in ("nothing",):
        return "String"
    raise ConnectorError("E_TYPE_UNSUPPORTED", f"ClickHouse 类型无法映射: {source_type}")


def sqlserver_to_clickhouse(source_type: str) -> str:
    """SQL Server 列类型 → ClickHouse 类型。"""
    raw = (source_type or "").strip().lower()
    base = _base_type(raw)
    if base in ("bit",):
        return "Bool"
    if base in ("tinyint", "smallint"):
        return "Int16"
    if base in ("int", "integer"):
        return "Int32"
    if base == "bigint":
        return "Int64"
    if base in ("decimal", "numeric"):
        return _decimal_target(raw)
    if base in ("money",):
        return "Decimal(19,4)"
    if base in ("smallmoney",):
        return "Decimal(10,4)"
    if base in ("float", "real"):
        return "Float64"
    if base in (
        "char", "varchar", "nchar", "nvarchar", "text", "ntext",
        "uniqueidentifier", "xml", "sysname", "sql_variant", "time", "hierarchyid",
    ):
        return "String"
    if base == "date":
        return "Date"
    if base in ("datetime", "datetime2", "smalldatetime", "datetimeoffset"):
        return "DateTime"
    if base in ("binary", "varbinary", "image", "rowversion", "timestamp"):
        return "String"
    raise ConnectorError("E_TYPE_UNSUPPORTED", f"SQL Server 类型无法映射: {source_type}")


def oracle_to_clickhouse(source_type: str) -> str:
    """Oracle / 达梦 列类型 → ClickHouse 类型。"""
    raw = (source_type or "").strip().lower()
    base = _base_type(raw)
    if base in ("number", "numeric", "decimal", "dec"):
        nums = re.findall(r"\d+", raw)
        if not nums:
            return "Float64"
        precision = int(nums[0])
        scale = int(nums[1]) if len(nums) > 1 else 0
        if scale > 0:
            if precision > 38:
                precision = 38
            return f"Decimal({precision},{scale})"
        if precision <= 9:
            return "Int32"
        if precision <= 18:
            return "Int64"
        return f"Decimal({min(precision, 38)},0)"
    if base in ("float", "binary_float", "binary_double", "double", "real"):
        return "Float64"
    if base in ("int", "integer", "smallint", "tinyint", "byte", "bit", "bool", "boolean"):
        if base in ("bit", "bool", "boolean"):
            return "Bool"
        if base in ("smallint", "tinyint", "byte"):
            return "Int16"
        if base == "int":
            return "Int64"
        return "Int32"
    if base == "bigint":
        return "Int64"
    if base in ("date", "datetime", "timestamp", "timestamp with time zone", "timestamp with local time zone"):
        return "DateTime"
    if base in (
        "varchar2", "nvarchar2", "varchar", "nvarchar", "char", "nchar", "character",
        "clob", "nclob", "long", "raw", "long raw", "blob", "bfile", "rowid",
        "urowid", "xmltype", "interval day to second", "interval year to month",
        "text", "ntext", "image", "uniqueidentifier",
    ):
        return "String"
    return "String"


def hint_to_clickhouse(hint: str) -> str:
    """type_hints（csv/excel）→ ClickHouse 类型。"""
    h = (hint or "").strip().lower()
    mapping = {
        "int": "Int64",
        "integer": "Int64",
        "bigint": "Int64",
        "float": "Float64",
        "double": "Float64",
        "decimal": "Decimal(18,4)",
        "date": "Date",
        "datetime": "DateTime",
        "bool": "Bool",
        "boolean": "Bool",
        "string": "String",
        "str": "String",
    }
    if h in mapping:
        return mapping[h]
    if h.startswith("decimal("):
        return _decimal_target(h)
    raise ConnectorError("E_TYPE_UNSUPPORTED", f"不支持的 type_hints: {hint}")


def infer_clickhouse_type(value: Any) -> str:
    """按 Python 值推断 ClickHouse 类型（REST 探测/文件列用）。"""
    if isinstance(value, bool):
        return "Bool"
    if isinstance(value, int):
        return "Int64"
    if isinstance(value, float):
        return "Float64"
    if isinstance(value, Decimal):
        return "Decimal(18,4)"
    if isinstance(value, datetime):
        return "DateTime"
    if isinstance(value, date):
        return "Date"
    return "String"


def ensure_tz(value: datetime) -> datetime:
    """统一为带时区 datetime（无时区按 Asia/Shanghai 解释）。"""
    if value.tzinfo is None:
        return value.replace(tzinfo=TZ)
    return value.astimezone(TZ)


def normalize_value(value: Any) -> Any:
    """规范化抽取值：bytes→base64；datetime→带时区；dict/list→JSON 字符串；其他对象转字符串。"""
    if isinstance(value, datetime):
        return ensure_tz(value)
    if isinstance(value, time):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return base64.b64encode(bytes(value)).decode("ascii")
    if isinstance(value, (dict, list, tuple, set)):
        return json.dumps(value, ensure_ascii=False, default=str)
    if value is None or isinstance(value, (str, int, float, bool, Decimal, date)):
        return value
    return str(value)


def coerce_by_hint(value: Any, hint: str | None) -> Any:
    """按 type_hints 把文本/单元格值强转为目标 Python 类型。"""
    if value is None:
        return None
    if hint is None:
        return normalize_value(value)
    h = hint.strip().lower()
    if isinstance(value, str) and value.strip() == "":
        return None
    try:
        if h in ("int", "integer", "bigint"):
            return int(Decimal(str(value).strip()))
        if h in ("float", "double"):
            return float(str(value).strip())
        if h == "decimal" or h.startswith("decimal("):
            return Decimal(str(value).strip())
        if h == "date":
            if isinstance(value, datetime):
                return value.date()
            if isinstance(value, date):
                return value
            return date.fromisoformat(str(value).strip()[:10])
        if h == "datetime":
            if isinstance(value, datetime):
                return ensure_tz(value)
            if isinstance(value, date):
                return ensure_tz(datetime(value.year, value.month, value.day))
            text = str(value).strip().replace("/", "-")
            if len(text) == 10:
                text += " 00:00:00"
            return ensure_tz(datetime.fromisoformat(text.replace("T", " ")))
        if h in ("bool", "boolean"):
            if isinstance(value, bool):
                return value
            return str(value).strip().lower() in ("1", "true", "yes", "y", "是")
        if h in ("string", "str"):
            return str(value)
    except (ValueError, InvalidOperation) as exc:
        raise ConnectorError("E_TYPE_UNSUPPORTED", f"值 {value!r} 无法转换为 {hint}: {exc}") from exc
    raise ConnectorError("E_TYPE_UNSUPPORTED", f"不支持的 type_hints: {hint}")
