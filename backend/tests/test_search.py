"""全局搜索（C-12）：结果项构造与路径编码。"""
from __future__ import annotations

from app.api.v1.search import asset_item, job_item, metric_item, source_item


class _Source:
    key = "erp_pg"
    name = "ERP 主库"
    source_type = "postgres"


class _Job:
    key = "sync_orders"
    name = "订单同步"
    mode = "incremental"
    last_status = "success"


def test_source_item():
    item = source_item(_Source())
    assert item["type"] == "source"
    assert item["key"] == "erp_pg"
    assert item["title"] == "ERP 主库"
    assert "postgres" in item["subtitle"]
    assert item["path"] == "/source/erp_pg"


def test_job_item():
    item = job_item(_Job(), "erp_pg")
    assert item["type"] == "job"
    assert item["title"] == "订单同步"
    assert "erp_pg" in item["subtitle"] and "incremental" in item["subtitle"]
    assert item["path"] == "/source/erp_pg/jobs/sync_orders"


def test_metric_item():
    item = metric_item({"key": "oee", "name": "设备综合效率", "status": "published"})
    assert item["type"] == "metric"
    assert item["title"] == "设备综合效率"
    assert item["path"] == "/ext/metric-engine/metric/oee"
    fallback = metric_item({"key": "oee"})
    assert fallback["title"] == "oee"


def test_asset_item_encodes_path_segments():
    item = asset_item({"asset_type": "table", "asset_key": "datahub_ods.ods_orders", "name": "订单表"})
    assert item["type"] == "asset"
    assert item["title"] == "订单表"
    assert item["path"] == "/ext/governance/catalog/table/datahub_ods.ods_orders"
    weird = asset_item({"asset_type": "api", "asset_key": "a/b c"})
    assert weird["path"] == "/ext/governance/catalog/api/a%2Fb%20c"
    assert weird["title"] == "a/b c"
