"""ODS 结构漂移宽容策略测试：varchar/text、Nullable 差异不报错；增列自动 ADD；类型冲突仍拦截。"""
from __future__ import annotations

import pytest

from app.connector.base import ColumnSpec, ConnectorError
from app.worker.sink import OdsSink, analyze_schema_drift, base_ch_type, ch_types_compatible


class _QueryResult:
    def __init__(self, rows: list) -> None:
        self.result_rows = rows


class _FakeChClient:
    def __init__(self, columns: list[tuple[str, str]]) -> None:
        self._columns = columns
        self.commands: list[str] = []

    def query(self, sql: str, parameters: dict | None = None) -> _QueryResult:
        if "system.databases" in sql:
            return _QueryResult([[1]])
        return _QueryResult(list(self._columns))

    def command(self, sql: str) -> None:
        self.commands.append(sql)

    def close(self) -> None:
        pass


def test_base_ch_type_normalizes_string_and_nullable():
    assert base_ch_type("Nullable(String)") == "String"
    assert base_ch_type("LowCardinality(Nullable(String))") == "String"
    assert base_ch_type("FixedString(64)") == "String"
    assert ch_types_compatible("Nullable(String)", "String")
    assert ch_types_compatible("String", "Nullable(String)")
    assert ch_types_compatible("Decimal(12,4)", "Decimal(14,2)")
    assert ch_types_compatible("Int64", "Int32")
    assert ch_types_compatible("Int32", "Int64")
    assert not ch_types_compatible("Int32", "UInt32")


def test_analyze_schema_drift_varchar_to_text_compatible():
    # varchar(64) NOT NULL 改 text NULL 后，target_type 都是 String，仅 Nullable 差异
    existing = {"id": "Int32", "name": "Nullable(String)", "legacy_col": "String"}
    cols = [
        ColumnSpec("id", "int", "Int32", nullable=False),
        ColumnSpec("name", "text", "String", nullable=True),
        ColumnSpec("remark", "text", "String", nullable=True),
    ]
    report = analyze_schema_drift(existing, cols)
    assert report["added"] == ["remark"]
    assert report["extra"] == ["legacy_col"]
    assert report["incompatible"] == []


def test_ensure_table_alters_additive_columns_and_ignores_extra():
    sink = OdsSink()
    fake = _FakeChClient([("id", "Int32"), ("name", "Nullable(String)"), ("legacy_col", "String")])
    sink._client = fake
    cols = [
        ColumnSpec("id", "int", "Int32", nullable=False),
        ColumnSpec("name", "varchar(128)", "String", nullable=False),
        ColumnSpec("remark", "text", "String", nullable=True),
    ]
    report = sink.ensure_table("datahub_ods", "ods_cenkor_mes_test", cols)
    assert report["created"] is False
    assert report["added"] == ["remark"]
    assert report["extra"] == ["legacy_col"]
    assert len(fake.commands) == 1
    assert "ADD COLUMN IF NOT EXISTS `remark` Nullable(String)" in fake.commands[0]
    # 不执行 DROP COLUMN
    assert not any("DROP COLUMN" in c for c in fake.commands)


def test_ensure_table_still_blocks_incompatible_type_change():
    sink = OdsSink()
    fake = _FakeChClient([("id", "Int32"), ("qty", "String")])
    sink._client = fake
    with pytest.raises(ConnectorError) as exc:
        sink.ensure_table(
            "datahub_ods",
            "ods_cenkor_mes_test",
            [ColumnSpec("id", "int", "Int32", False), ColumnSpec("qty", "int", "Int64", False)],
        )
    assert exc.value.code == "E_SCHEMA_DRIFT"


def test_onboard_table_specs_cover_18_tables_and_canonical_work_order_name():
    import sys
    from pathlib import Path

    scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
    sys.path.insert(0, str(scripts_dir))
    try:
        from onboard_mes_source import TABLE_SPECS
    finally:
        sys.path.remove(str(scripts_dir))
    assert len(TABLE_SPECS) == 18
    sources = [r[0] for r in TABLE_SPECS]
    targets = [r[1] for r in TABLE_SPECS]
    assert len(set(sources)) == 18 and len(set(targets)) == 18
    assert all(t.startswith("ods_cenkor_mes_") for t in targets)
    assert ("work_orders", "ods_cenkor_mes_work_order", "工单") in TABLE_SPECS
