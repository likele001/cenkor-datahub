"""连接器扩充（C-07）：类型映射、注册表与 MongoDB 游标转换。"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from app.connector import registry
from app.connector.base import ConnectorError
from app.connector.typemap import (
    clickhouse_to_clickhouse,
    normalize_value,
    oracle_to_clickhouse,
    sqlserver_to_clickhouse,
)


def test_new_connectors_registered():
    items = registry.list_all()
    assert items["clickhouse"]["supported_modes"] == ["full", "incremental"]
    assert items["mongodb"]["supported_modes"] == ["full", "incremental"]
    assert items["sql_server"]["supported_modes"] == ["full", "incremental"]
    assert items["clickhouse"]["third_party"] is False
    for key in ("oracle", "s3", "oss", "dm", "kingbase", "gaussdb"):
        assert key in items, key
    assert items["oracle"]["supported_modes"] == ["full", "incremental"]
    assert items["dm"]["supported_modes"] == ["full", "incremental"]
    assert items["kingbase"]["supported_modes"] == ["full", "incremental"]
    assert items["gaussdb"]["supported_modes"] == ["full", "incremental"]
    assert items["s3"]["supported_modes"] == ["full"]
    assert items["oss"]["supported_modes"] == ["full"]


def test_oracle_and_dm_type_mapping():
    assert oracle_to_clickhouse("NUMBER(10,2)") == "Decimal(10,2)"
    assert oracle_to_clickhouse("NUMBER(8)") == "Int32"
    assert oracle_to_clickhouse("NUMBER(18)") == "Int64"
    assert oracle_to_clickhouse("NUMBER") == "Float64"
    assert oracle_to_clickhouse("VARCHAR2(100)") == "String"
    assert oracle_to_clickhouse("DATE") == "DateTime"
    assert oracle_to_clickhouse("TIMESTAMP(6)") == "DateTime"
    assert oracle_to_clickhouse("BLOB") == "String"
    assert oracle_to_clickhouse("INT") == "Int64"
    assert oracle_to_clickhouse("BIT") == "Bool"
    assert oracle_to_clickhouse("DATETIME") == "DateTime"
    assert oracle_to_clickhouse("UNKNOWN_TYPE") == "String"


def test_s3_connector_helpers():
    from app.connector.builtin.s3 import S3Connector, _infer_type

    assert _infer_type(True) == "Bool"
    assert _infer_type(3) == "Int64"
    assert _infer_type(1.5) == "Float64"
    assert _infer_type("x") == "String"
    csv_conn = S3Connector({"format": "CSV"}, {})
    assert csv_conn._format("a/b.txt") == "csv"
    jsonl_conn = S3Connector({"format": "ndjson"}, {})
    assert jsonl_conn._format("a/b.txt") == "jsonl"
    auto_conn = S3Connector({}, {})
    assert auto_conn._format("lake/orders.jsonl") == "jsonl"
    assert auto_conn._format("lake/orders.json") == "json"
    assert auto_conn._format("lake/orders.csv") == "csv"


def test_dm_missing_driver_reports_clear_error(monkeypatch):
    from app.connector.builtin import dm as dm_mod

    monkeypatch.setattr(dm_mod, "dmPython", None)
    conn = dm_mod.DmConnector({"host": "127.0.0.1"}, {"user": "SYSDBA", "password": "x"})
    with pytest.raises(ConnectorError) as exc:
        conn._connect()
    assert exc.value.code == "E_CONFIG_INVALID"
    assert "dmPython" in exc.value.message


def test_clickhouse_type_mapping():
    assert clickhouse_to_clickhouse("Nullable(Int64)") == "Int64"
    assert clickhouse_to_clickhouse("LowCardinality(String)") == "String"
    assert clickhouse_to_clickhouse("Nullable(LowCardinality(String))") == "String"
    assert clickhouse_to_clickhouse("Decimal(10, 2)") == "Decimal(10,2)"
    assert clickhouse_to_clickhouse("Decimal(30, 4)") == "Decimal256(30,4)"
    assert clickhouse_to_clickhouse("Array(String)") == "String"
    assert clickhouse_to_clickhouse("Map(String, Int64)") == "String"
    assert clickhouse_to_clickhouse("Tuple(a Int32)") == "String"
    assert clickhouse_to_clickhouse("DateTime64(3)") == "DateTime"
    assert clickhouse_to_clickhouse("Date32") == "Date"
    assert clickhouse_to_clickhouse("Float32") == "Float64"
    assert clickhouse_to_clickhouse("UInt64") == "UInt64"
    assert clickhouse_to_clickhouse("Enum8('a' = 1)") == "String"
    assert clickhouse_to_clickhouse("UUID") == "String"
    with pytest.raises(ConnectorError) as exc:
        clickhouse_to_clickhouse("AggregateFunction(sum, Int64)")
    assert exc.value.code == "E_TYPE_UNSUPPORTED"


def test_sqlserver_type_mapping():
    assert sqlserver_to_clickhouse("bit") == "Bool"
    assert sqlserver_to_clickhouse("tinyint") == "Int16"
    assert sqlserver_to_clickhouse("smallint") == "Int16"
    assert sqlserver_to_clickhouse("int") == "Int32"
    assert sqlserver_to_clickhouse("bigint") == "Int64"
    assert sqlserver_to_clickhouse("decimal(18,2)") == "Decimal(18,2)"
    assert sqlserver_to_clickhouse("decimal(30,4)") == "Decimal256(30,4)"
    assert sqlserver_to_clickhouse("money") == "Decimal(19,4)"
    assert sqlserver_to_clickhouse("smallmoney") == "Decimal(10,4)"
    assert sqlserver_to_clickhouse("float") == "Float64"
    assert sqlserver_to_clickhouse("real") == "Float64"
    assert sqlserver_to_clickhouse("nvarchar(100)") == "String"
    assert sqlserver_to_clickhouse("uniqueidentifier") == "String"
    assert sqlserver_to_clickhouse("date") == "Date"
    assert sqlserver_to_clickhouse("datetime2") == "DateTime"
    assert sqlserver_to_clickhouse("datetimeoffset") == "DateTime"
    assert sqlserver_to_clickhouse("varbinary(64)") == "String"
    with pytest.raises(ConnectorError) as exc:
        sqlserver_to_clickhouse("geography")
    assert exc.value.code == "E_TYPE_UNSUPPORTED"


def test_connector_form_metadata():
    from app.connector.ui_schema import CONNECTOR_FIELDS, fields_for

    items = registry.list_all()
    for key, info in items.items():
        assert isinstance(info["config_fields"], list), key
        assert info["config_fields"] == fields_for(key)
    for key in ("mysql", "postgres", "rest_api", "clickhouse", "mongodb", "sql_server",
                "oracle", "dm", "kingbase", "gaussdb", "s3", "oss", "kafka", "csv", "excel"):
        fields = CONNECTOR_FIELDS[key]
        assert fields, key
        keys = [f["key"] for f in fields]
        assert len(keys) == len(set(keys)), key
        for field in fields:
            assert field["label"], (key, field)
    rest = {f["key"]: f for f in CONNECTOR_FIELDS["rest_api"]}
    assert rest["pagination_type"]["path"] == "pagination.type"
    assert rest["basic_user"]["secret_path"] == "basic.user"
    assert rest["basic_password"]["secret_path"] == "basic.password"
    assert rest["token"]["secret"] is True
    assert CONNECTOR_FIELDS["oss"] is CONNECTOR_FIELDS["s3"]
    assert fields_for("not_exists") == []


def test_normalize_value_handles_complex_and_unknown():
    assert normalize_value({"a": 1}) == '{"a": 1}'
    assert normalize_value([1, 2]) == "[1, 2]"
    assert normalize_value(Decimal("1.25")) == Decimal("1.25")
    assert normalize_value(date(2026, 12, 23)) == date(2026, 12, 23)
    dt = normalize_value(datetime(2026, 12, 23, 10, 0))
    assert dt.tzinfo is not None

    class Custom:
        def __str__(self):
            return "custom-obj"

    assert normalize_value(Custom()) == "custom-obj"


def test_mongo_helpers_roundtrip():
    bson = pytest.importorskip("bson")
    from app.connector.builtin import mongodb as mongo_mod

    oid = bson.ObjectId()
    dec = bson.Decimal128("12.50")
    assert mongo_mod._is_oid(oid) is True
    assert mongo_mod._norm_mongo(oid) == str(oid)
    assert mongo_mod._norm_mongo(dec) == Decimal("12.50")
    assert mongo_mod._infer_ch_type(True) == "Bool"
    assert mongo_mod._infer_ch_type(5) == "Int64"
    assert mongo_mod._infer_ch_type(1.5) == "Float64"
    assert mongo_mod._infer_ch_type(dec) == "Decimal(18,4)"
    assert mongo_mod._infer_ch_type(datetime(2026, 12, 23)) == "DateTime"
    assert mongo_mod._infer_ch_type(oid) == "String"
    assert mongo_mod._field_kind(oid) == "oid"
    assert mongo_mod._field_kind(datetime(2026, 12, 23)) == "datetime"
    assert mongo_mod._coerce_cursor("int", "42") == 42
    assert mongo_mod._coerce_cursor("oid", str(oid)) == oid
    assert mongo_mod._coerce_cursor("datetime", "2026-12-23T10:00:00+08:00").year == 2026
    assert mongo_mod._coerce_cursor("int", "bad") == "bad"
    assert mongo_mod._cursor_str(date(2026, 12, 23)) == "2026-12-23"
