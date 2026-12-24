"""M1-07 / M1-08 冒烟：20 指标包幂等导入 + 数据集与口径钉版。

用法：python scripts/smoke_datasets.py [--base http://127.0.0.1:8610] [--user admin] [--password ...]
前置：metric-engine 与 manufacturing-metrics 已启用；metrics 表无历史测试指标（由部署脚本清理）。
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

COMPLETION_V2 = """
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
description: 完工数量 / 计划数量（v2 提高精度）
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
            with urllib.request.urlopen(req, timeout=120) as resp:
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

    # 1) 指标包导入结果：包指标非空（1.1.0 起覆盖生产/质量/设备/能耗/交付多子包，数量随包版本演进）
    status, resp = c.call("GET", "/api/v1/metrics?page=1&page_size=200")
    items = resp.get("data", {}).get("items", [])
    before_total = int((resp.get("data") or {}).get("total") or len(items))
    pack_keys = sorted(i["key"] for i in items if i.get("pack_key") == "manufacturing")
    ck.check("metrics 列表非空且含基线 output_qty", status == 200 and any(i["key"] == "output_qty" for i in items), f"total={before_total}")
    ck.check(
        "manufacturing 包指标已导入（>=19）",
        len(pack_keys) >= 19,
        f"pack={len(pack_keys)}",
    )

    # 2) 幂等：停用再启用，不产生重复
    status, resp = c.call("POST", "/api/v1/extensions/manufacturing-metrics/disable")
    ck.check("停用指标包", status == 200, f"http={status}")
    status, resp = c.call("POST", "/api/v1/extensions/manufacturing-metrics/enable")
    ck.check("重新启用指标包", status == 200, f"http={status}")
    status, resp = c.call("GET", "/api/v1/metrics?page=1&page_size=100")
    ck.check("重复启用无重复指标", resp["data"]["total"] == before_total, f"total={resp['data']['total']} before={before_total}")

    # 3) 抽样查询多个包指标（验证新维度映射可用）
    for key, dims in (("output_qty", ["date", "workshop", "line"]), ("inspection_defect_rate", ["date", "workshop"]), ("oee", ["date", "line", "machine"])):
        status, resp = c.call(
            "POST",
            f"/api/v1/metrics/{key}/query",
            {"dimensions": dims, "time_range": {"start": "2026-12-18", "end": "2026-12-22"}, "limit": 5},
        )
        ck.check(
            f"查询指标 {key}",
            status == 200 and resp["data"]["row_count"] > 0,
            f"http={status} rows={resp.get('data', {}).get('row_count')}",
        )

    # 4) 创建数据集
    ds_payload = {
        "key": "manufacturing_overview",
        "name": "制造运营总览",
        "metric_keys": ["output_qty", "completion_rate", "oee"],
        "dimension_keys": ["date", "workshop"],
        "refresh_mode": "inline",
    }
    status, resp = c.call("POST", "/api/v1/datasets", ds_payload)
    if status == 409:
        status, resp = c.call("GET", "/api/v1/datasets/manufacturing_overview")
    ck.check(
        "创建数据集 manufacturing_overview",
        status == 200 and resp.get("data", {}).get("key") == "manufacturing_overview",
        f"http={status}",
    )

    # 5) 数据集查询（未钉版 → 跟随当前版本）
    c.call("PUT", "/api/v1/datasets/manufacturing_overview/pins", {"pins": []})
    qbody = {
        "dimensions": ["date"],
        "time_range": {"start": "2026-12-18", "end": "2026-12-22"},
        "limit": 5,
    }
    status, resp = c.call("POST", "/api/v1/datasets/manufacturing_overview/query", qbody)
    data = resp.get("data") or {}
    versions_before = data.get("metric_versions", {})
    ck.check(
        "数据集联合查询 3 个指标",
        status == 200 and set(versions_before) == {"output_qty", "completion_rate", "oee"}
        and all(r["row_count"] > 0 for r in data.get("results", [])),
        f"versions={versions_before}",
    )

    # 6) 钉版到 completion_rate 当前版本（v1）
    v1 = versions_before.get("completion_rate", 1)
    status, resp = c.call(
        "PUT",
        "/api/v1/datasets/manufacturing_overview/pins",
        {"pins": [{"metric": "completion_rate", "metric_version": v1, "pinned_reason": "客户验收口径冻结"}]},
    )
    pins_data = resp.get("data") or {}
    ck.check(
        "钉版 v1 成功",
        status == 200 and len(pins_data.get("pins", [])) == 1
        and pins_data["pins"][0]["pinned_version"] == v1,
        f"http={status} pins={pins_data.get('pins')}",
    )

    # 7) 发布 completion_rate 新版本（v1+1，兼容重复运行），钉版查询仍返回旧版
    expected_new = int(v1) + 1
    status, resp = c.call("PUT", "/api/v1/metrics/completion_rate", {"dsl_yaml": COMPLETION_V2, "changelog": "v2 精度调整"})
    ck.check("更新 completion_rate 草稿新版本", status == 200 and (resp["data"].get("draft_version") or {}).get("version_no") == expected_new, f"http={status}")
    status, resp = c.call("POST", "/api/v1/metrics/completion_rate/publish", {"changelog": "发布 v2"})
    published_new = int((resp.get("data") or {}).get("current_version") or expected_new)
    ck.check("发布 completion_rate 新版本", status == 200 and published_new == expected_new, f"http={status} cur={published_new} expected={expected_new}")

    status, resp = c.call("POST", "/api/v1/datasets/manufacturing_overview/query", qbody)
    versions_pinned = resp.get("data", {}).get("metric_versions", {})
    ck.check(
        "钉版后数据集仍读旧版本 v1",
        status == 200 and versions_pinned.get("completion_rate") == v1,
        f"versions={versions_pinned}",
    )
    status, resp = c.call("GET", "/api/v1/datasets/manufacturing_overview")
    metric_rows = {m["key"]: m for m in resp["data"]["metrics"]}
    ck.check(
        "数据集详情显示 current=新版本 / pinned=旧版 / effective=旧版",
        metric_rows["completion_rate"]["current_version"] == published_new
        and metric_rows["completion_rate"]["pinned_version"] == v1
        and metric_rows["completion_rate"]["effective_version"] == v1,
        f"completion_rate={metric_rows['completion_rate']}",
    )

    # 8) 解除钉版 → 跟随 v2，并返回影响范围
    status, resp = c.call("PUT", "/api/v1/datasets/manufacturing_overview/pins", {"pins": []})
    affected = (resp.get("data") or {}).get("affected", {})
    changed = {m["metric"]: m for m in affected.get("metrics", [])}
    ck.check(
        "解除钉版返回影响范围",
        status == 200 and changed.get("completion_rate", {}).get("from_version") == v1
        and changed.get("completion_rate", {}).get("to_version") == published_new,
        f"affected={affected}",
    )
    status, resp = c.call("POST", "/api/v1/datasets/manufacturing_overview/query", qbody)
    versions_after = resp.get("data", {}).get("metric_versions", {})
    ck.check("解除钉版后读取新版本", versions_after.get("completion_rate") == published_new, f"versions={versions_after}")

    # 9) 钉到 deprecated v1 仍可执行
    status, resp = c.call(
        "PUT",
        "/api/v1/datasets/manufacturing_overview/pins",
        {"pins": [{"metric": "completion_rate", "metric_version": v1, "pinned_reason": "回退到验收版本"}]},
    )
    ck.check("可钉到 deprecated 版本", status == 200, f"http={status}")
    status, resp = c.call("POST", "/api/v1/datasets/manufacturing_overview/query", {"metrics": ["completion_rate"], **qbody})
    ck.check(
        "钉到旧版后查询返回 v1",
        status == 200 and resp["data"]["results"][0]["metric_version"] == v1,
        f"v={resp.get('data', {}).get('results', [{}])[0].get('metric_version')}",
    )
    c.call("PUT", "/api/v1/datasets/manufacturing_overview/pins", {"pins": []})

    # 10) 校验错误
    status, resp = c.call(
        "PUT",
        "/api/v1/datasets/manufacturing_overview/pins",
        {"pins": [{"metric": "completion_rate", "metric_version": 99, "pinned_reason": "x"}]},
    )
    ck.check("钉不存在的版本返回 422", status == 422, f"http={status}")
    status, resp = c.call(
        "PUT",
        "/api/v1/datasets/manufacturing_overview/pins",
        {"pins": [{"metric": "completion_rate", "metric_version": v1, "pinned_reason": ""}]},
    )
    ck.check("缺少 pinned_reason 返回 422", status == 422, f"http={status}")
    status, resp = c.call(
        "PUT",
        "/api/v1/datasets/manufacturing_overview/pins",
        {"pins": [{"metric": "not_in_dataset", "metric_version": 1, "pinned_reason": "x"}]},
    )
    ck.check("非数据集指标钉版返回 422", status == 422, f"http={status}")

    # 11) 扩展路由可用
    status, resp = c.call("GET", "/api/extensions/metric-engine/datasets/manufacturing_overview")
    ck.check("扩展路由数据集详情", status == 200 and resp["data"]["key"] == "manufacturing_overview", f"http={status}")

    print(f"RESULT: {'PASS' if not ck.failures else 'FAIL'} failures={len(ck.failures)}")
    if ck.failures:
        print("FAILED:", ", ".join(ck.failures))
    return 0 if not ck.failures else 1


if __name__ == "__main__":
    sys.exit(main())
