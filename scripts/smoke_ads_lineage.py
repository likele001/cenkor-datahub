"""M1-09 / M1-10 冒烟：ADS 物化刷新 + 数据集读 ADS + 语义层血缘写入/追踪。

用法：python scripts/smoke_ads_lineage.py [--base http://127.0.0.1:8610] [--user admin] [--password ...]
前置：metric-engine / manufacturing-metrics / governance 已启用；ClickHouse 有 demo 数据。
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from typing import Any

COMPLETION_V3 = """
schema_version: 1
key: completion_rate
name: 计划达成率
business_domain: production
metric_type: atom
unit: "%"
precision: 3
source:
  table: dws_production_output_daily
  dbt_model: dws_production_output_daily
numerator:
  column: finished_qty
  aggregate: sum
denominator:
  column: plan_qty
  aggregate: sum
time_window:
  column: stat_date
  granularity: day
  default: last_30_days
dimensions: [date, workshop, line]
null_policy: zero
description: 完工数量 / 计划数量（v3 血缘发布钩子验证）
owner: manufacturing-pack
"""


class Client:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.token = ""

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            try:
                return exc.code, json.loads(raw)
            except json.JSONDecodeError:
                return exc.code, {"raw": raw}


class Checker:
    def __init__(self) -> None:
        self.failures: list[str] = []

    def check(self, name: str, cond: bool, detail: str = "") -> None:
        print(f"{'PASS' if cond else 'FAIL'} {name}" + (f" | {detail}" if detail else ""))
        if not cond:
            self.failures.append(name)


def _rows_equal(ads_rows: list[dict[str, Any]], inline_rows: list[dict[str, Any]], metric_key: str) -> tuple[bool, str]:
    if len(ads_rows) != len(inline_rows):
        return False, f"rows {len(ads_rows)} vs {len(inline_rows)}"
    def sort_key(row: dict[str, Any]) -> tuple:
        return tuple(str(row.get(k)) for k in sorted(row) if k != metric_key)
    ads_rows = sorted(ads_rows, key=sort_key)
    inline_rows = sorted(inline_rows, key=sort_key)
    for a, b in zip(ads_rows, inline_rows):
        for key in b:
            if key == metric_key:
                av, bv = a.get(key), b.get(key)
                if av is None and bv is None:
                    continue
                if av is None or bv is None or abs(float(av) - float(bv)) > 1e-6:
                    return False, f"{key}: ads={av} inline={bv}"
            elif str(a.get(key)) != str(b.get(key)):
                return False, f"{key}: ads={a.get(key)} inline={b.get(key)}"
    return True, "equal"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8610")
    parser.add_argument("--user", default="admin")
    parser.add_argument("--password", default="TempAdmin12345")
    args = parser.parse_args()
    c = Client(args.base)
    ck = Checker()

    status, resp = c.call("POST", "/api/v1/auth/login", {"username": args.user, "password": args.password})
    ck.check("login", status == 200, f"http={status}")
    if status != 200:
        return 1
    c.token = resp["data"]["access_token"]

    # ---------- M1-09 ADS 物化 ----------
    ds_key = "ads_oee_demo"
    ds_payload = {
        "key": ds_key,
        "name": "ADS 物化演示",
        "metric_keys": ["output_qty", "completion_rate", "oee"],
        "dimension_keys": ["date", "workshop"],
        "refresh_mode": "materialized",
        "ads_table": "ads_manufacturing_overview",
        "refresh_cron": "45 2 * * *",
    }
    status, resp = c.call("POST", "/api/v1/datasets", ds_payload)
    if status == 409:
        status, resp = c.call("GET", f"/api/v1/datasets/{ds_key}")
    ck.check(
        "创建/获取物化数据集",
        status == 200 and resp.get("data", {}).get("refresh_mode") == "materialized",
        f"http={status}",
    )

    status, resp = c.call("POST", f"/api/v1/datasets/{ds_key}/refresh", {})
    refresh = resp.get("data") or {}
    refreshed_metrics = refresh.get("metrics", [])
    ck.check(
        "POST /datasets/{key}/refresh 成功",
        status == 200 and len(refreshed_metrics) == 3 and refresh.get("rows_written", 0) > 0,
        f"http={status} rows={refresh.get('rows_written')}",
    )
    for item in refreshed_metrics:
        ck.check(
            f"ADS 表写入 {item.get('metric')}",
            str(item.get("ads_table", "")).startswith("datahub_ads.ads_manufacturing_overview_")
            and item.get("rows_written", 0) > 0,
            f"table={item.get('ads_table')} rows={item.get('rows_written')} v={item.get('metric_version')}",
        )

    # 物化数据集查询应走 ADS，且与即席查询逐行一致（按各指标完整维度粒度）
    full_dims = {
        "output_qty": ["date", "workshop", "line"],
        "completion_rate": ["date", "workshop", "line"],
        "oee": ["date", "line", "machine"],
    }
    for metric_key, dims_list in full_dims.items():
        q_body = {"metrics": [metric_key], "dimensions": dims_list, "limit": 5000}
        status, resp = c.call("POST", f"/api/v1/datasets/{ds_key}/query", q_body)
        ads_res = (resp.get("data") or {}).get("results", [{}])[0]
        status2, inline_resp = c.call(
            "POST", f"/api/v1/metrics/{metric_key}/query", {"dimensions": dims_list, "limit": 5000}
        )
        inline_rows = inline_resp.get("data", {}).get("rows", [])
        ads_rows = ads_res.get("rows", [])
        same, detail = _rows_equal(ads_rows, inline_rows, metric_key)
        ck.check(
            f"ADS 与即席查询一致 {metric_key}",
            status == 200
            and status2 == 200
            and ads_res.get("source") == "ads"
            and same,
            f"{detail} rows={len(ads_rows)} ads_v={ads_res.get('metric_version')} source={ads_res.get('source')}",
        )

    # 维度上卷（可加指标 sum 聚合）仍读 ADS 且与即席一致
    q_roll = {"metrics": ["output_qty"], "dimensions": ["date"], "limit": 1000}
    status, resp = c.call("POST", f"/api/v1/datasets/{ds_key}/query", q_roll)
    ads_roll = (resp.get("data") or {}).get("results", [{}])[0]
    status2, inline_resp = c.call("POST", "/api/v1/metrics/output_qty/query", {"dimensions": ["date"], "limit": 1000})
    same, detail = _rows_equal(ads_roll.get("rows", []), inline_resp.get("data", {}).get("rows", []), "output_qty")
    ck.check(
        "ADS 维度上卷聚合一致 output_qty",
        status == 200 and status2 == 200 and ads_roll.get("source") == "ads" and same,
        f"{detail} rows={ads_roll.get('row_count')}",
    )

    # 带时间范围 + 双维度的对照
    q_sub = {
        "dimensions": ["date", "workshop"],
        "time_range": {"start": "2026-12-18", "end": "2026-12-22"},
        "limit": 1000,
    }
    status, resp = c.call("POST", f"/api/v1/datasets/{ds_key}/query", {"metrics": ["output_qty"], **q_sub})
    ads_sub = (resp.get("data") or {}).get("results", [{}])[0]
    status2, inline_resp = c.call("POST", "/api/v1/metrics/output_qty/query", q_sub)
    same, detail = _rows_equal(ads_sub.get("rows", []), inline_resp.get("data", {}).get("rows", []), "output_qty")
    ck.check(
        "ADS 时间范围+双维度查询一致",
        status == 200 and status2 == 200 and ads_sub.get("source") == "ads" and same,
        f"{detail} rows={ads_sub.get('row_count')}",
    )

    # 非物化数据集不可刷新
    status, resp = c.call("POST", "/api/v1/datasets/manufacturing_overview/refresh", {})
    ck.check("inline 数据集刷新返回 422", status == 422, f"http={status}")
    status, resp = c.call("POST", "/api/v1/datasets/manufacturing_overview/query", {"dimensions": ["date"], "limit": 5})
    ck.check(
        "inline 数据集仍走即席",
        status == 200 and all(r.get("source") == "inline" for r in resp.get("data", {}).get("results", [])),
        f"sources={[r.get('source') for r in resp.get('data', {}).get('results', [])]}",
    )

    # ---------- M1-10 血缘 ----------
    status, resp = c.call("GET", "/api/v1/lineage/metric/oee?direction=up&depth=3")
    lin = resp.get("data") or {}
    node_keys = {(n["asset_type"], n["asset_key"]) for n in lin.get("nodes", [])}
    ck.check(
        "oee 上游可追到 DWS 表",
        status == 200
        and ("dws", "datahub_dws.dws_equipment_oee_daily") in node_keys
        and ("metric", "oee") in node_keys
        and any(e["transform"] == "compile" for e in lin.get("edges", [])),
        f"nodes={sorted(node_keys)}",
    )
    ck.check("oee 响应 impacted_metrics 含自身", "oee" in lin.get("impacted_metrics", []), str(lin.get("impacted_metrics")))

    status, resp = c.call("GET", "/api/v1/lineage/metric/oee?direction=up&depth=3&column=true")
    col_nodes = [n for n in (resp.get("data") or {}).get("nodes", []) if n.get("column")]
    ck.check(
        "字段级血缘存在（column=true）",
        status == 200 and any(n["column"] == "oee" for n in col_nodes),
        f"columns={[n['column'] for n in col_nodes]}",
    )

    status1, r1 = c.call("POST", "/api/v1/lineage/rebuild")
    status2, r2 = c.call("POST", "/api/v1/lineage/rebuild")
    d1, d2 = r1.get("data") or {}, r2.get("data") or {}
    ck.check(
        "lineage rebuild 幂等",
        status1 == 200
        and status2 == 200
        and d1.get("node_count", 0) > 0
        and d1.get("edge_count", 0) > 0
        and d1.get("node_count") == d2.get("node_count")
        and d1.get("edge_count") == d2.get("edge_count"),
        f"nodes={d1.get('node_count')}/{d2.get('node_count')} edges={d1.get('edge_count')}/{d2.get('edge_count')} types={d1.get('nodes_by_type')}",
    )
    ck.check(
        "血缘含 metric/dws/dataset/ads 节点",
        {"metric", "dws", "dataset", "ads"} <= set((d1.get("nodes_by_type") or {}).keys()),
        str(d1.get("nodes_by_type")),
    )

    # 发布钩子：发布新版本后血缘自动刷新
    status, resp = c.call(
        "PUT", "/api/v1/metrics/completion_rate", {"dsl_yaml": COMPLETION_V3, "changelog": "M1-10 发布钩子验证"}
    )
    draft_no = (resp.get("data") or {}).get("draft_version", {}).get("version_no")
    status2, resp2 = c.call("POST", "/api/v1/metrics/completion_rate/publish", {"changelog": "发布 v3"})
    ck.check(
        "发布 completion_rate 新版本",
        status == 200 and status2 == 200,
        f"draft=v{draft_no} http={status}/{status2}",
    )
    status, resp = c.call("GET", "/api/v1/lineage/metric/completion_rate?direction=up&depth=3")
    lin2 = resp.get("data") or {}
    keys2 = {(n["asset_type"], n["asset_key"]) for n in lin2.get("nodes", [])}
    ck.check(
        "发布后自动产生语义层血缘边",
        status == 200 and ("dws", "datahub_dws.dws_production_output_daily") in keys2,
        f"nodes={sorted(keys2)}",
    )

    # 扩展路由可用
    status, resp = c.call("GET", "/api/extensions/governance/lineage/metric/oee?direction=up")
    ck.check("governance 扩展路由", status == 200 and resp.get("data", {}).get("root", {}).get("asset_key") == "oee", f"http={status}")

    print(f"RESULT: {'PASS' if not ck.failures else 'FAIL'} failures={len(ck.failures)}")
    if ck.failures:
        print("FAILED:", ", ".join(ck.failures))
    return 0 if not ck.failures else 1


if __name__ == "__main__":
    sys.exit(main())
