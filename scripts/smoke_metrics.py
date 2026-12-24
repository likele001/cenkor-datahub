"""M1-05 / M1-06 指标 API 冒烟：CRUD / 试算 / 发布 / 版本 / 查询 / 缓存 / 错误码。

用法：
    python scripts/smoke_metrics.py [--base http://127.0.0.1:8610] [--user admin] [--password ...]
依赖：metric-engine 扩展已启用且 output_qty 已发布。
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import urllib.error
import urllib.request
from pathlib import Path


def _purge_smoke_metrics() -> int:
    """直接清理上次遗留的测试指标（metric-engine 未提供 DELETE 路由，原 API 调用无效）。

    只清理 pack_key 为空的脚本自建指标，绝不触碰官方指标包内指标。
    """
    backend_dir = str(Path(__file__).resolve().parents[1] / "backend")
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)
    from sqlalchemy import bindparam, text

    from app.db import SessionLocal

    db = SessionLocal()
    try:
        keys = ("order_fulfill_rate", "output_qty_derived", "bad_derived", "bad_metric")
        rows = db.execute(
            text("SELECT id FROM metric WHERE key IN :keys AND COALESCE(pack_key, '') = ''").bindparams(
                bindparam("keys", expanding=True)
            ),
            {"keys": list(keys)},
        ).fetchall()
        ids = [int(r[0]) for r in rows]
        if not ids:
            return 0
        id_csv = ",".join(str(i) for i in ids)
        db.execute(text(f"UPDATE metric SET current_version_id = NULL WHERE id IN ({id_csv})"))
        if db.execute(text("SELECT to_regclass('dataset_version_pin') IS NOT NULL")).scalar():
            db.execute(text(f"DELETE FROM dataset_version_pin WHERE metric_id IN ({id_csv})"))
        db.execute(text(f"DELETE FROM metric_dimension WHERE metric_id IN ({id_csv})"))
        db.execute(text(f"DELETE FROM metric_version WHERE metric_id IN ({id_csv})"))
        db.execute(text(f"DELETE FROM metric WHERE id IN ({id_csv})"))
        db.commit()
        return len(ids)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

RATIO_V1 = """
schema_version: 1
key: order_fulfill_rate
name: 工单达成率
business_domain: production
metric_type: atom
unit: "%"
precision: 2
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
  default: last_7_days
dimensions: [date, workshop, line]
"""

RATIO_V2 = RATIO_V1.replace("precision: 2", "precision: 3")

DERIVED_OK = """
schema_version: 1
key: output_qty_derived
name: 派生产量
business_domain: production
metric_type: derived
base_metric: output_qty
unit: 件
precision: 0
time_window:
  column: stat_date
  granularity: day
  default: last_7_days
dimensions: [date]
"""

DERIVED_MISSING_BASE = """
schema_version: 1
key: bad_derived
name: 非法派生
business_domain: production
metric_type: derived
base_metric: no_such_metric
"""

BAD_AGG_YAML = """
schema_version: 1
key: bad_metric
name: 非法聚合
business_domain: production
metric_type: atom
source: {table: dws_production_output_daily, dbt_model: dws_production_output_daily}
measure: {column: finished_qty, aggregate: median}
time_window: {column: stat_date, granularity: day}
dimensions: [date]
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
            with urllib.request.urlopen(req, timeout=60) as resp:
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

    # 清理历史测试指标（直连 DB 清理 pack_key 为空的自建指标，保证可重入）
    purged = _purge_smoke_metrics()
    if purged:
        print(f"INFO 已清理上次遗留测试指标 {purged} 个")

    status, resp = c.call("GET", "/api/v1/metrics?page=1&page_size=50")
    keys = [item["key"] for item in resp.get("data", {}).get("items", [])]
    ck.check("基线 output_qty 已发布", status == 200 and "output_qty" in keys, f"keys={keys}")

    # 1) 创建草稿
    status, resp = c.call("POST", "/api/v1/metrics", {"dsl_yaml": RATIO_V1, "changelog": "初始草稿"})
    data = resp.get("data") or {}
    ck.check(
        "创建指标草稿 v1",
        status == 200 and data.get("status") == "draft" and (data.get("draft_version") or {}).get("version_no") == 1,
        f"http={status} status={data.get('status')}",
    )

    # 重复 key → 409
    status, resp = c.call("POST", "/api/v1/metrics", {"dsl_yaml": RATIO_V1})
    ck.check("重复 key 返回 409", status == 409, f"http={status}")

    # 草稿不可直接查询
    status, resp = c.call("POST", "/api/v1/metrics/order_fulfill_rate/query", {"dimensions": ["date"]})
    ck.check("草稿查询被拒 422", status == 422, f"http={status}")

    # 2) 试算（不落库、最多 100 行）
    status, resp = c.call(
        "POST",
        "/api/v1/metrics/order_fulfill_rate/preview",
        {"dimensions": ["date"], "limit": 5},
    )
    preview = resp.get("data") or {}
    ck.check(
        "试算返回样本",
        status == 200 and preview.get("row_count", 999) <= 5 and "round(if(sum(plan_qty)" in preview.get("sql", ""),
        f"http={status} rows={preview.get('row_count')}",
    )
    status, resp = c.call("GET", "/api/v1/metrics/order_fulfill_rate/versions")
    ck.check("试算不落库", status == 200 and resp["data"]["total"] == 1, f"versions={resp['data']['total']}")

    # 3) 发布 v1
    status, resp = c.call("POST", "/api/v1/metrics/order_fulfill_rate/publish", {"changelog": "发布 v1"})
    data = resp.get("data") or {}
    current = data.get("current_version_detail") or {}
    ck.check(
        "发布 v1",
        status == 200 and data.get("status") == "published" and data.get("current_version") == 1
        and bool(current.get("compiled_hash")) and bool(current.get("compiled_sql")),
        f"http={status} hash={str(current.get('compiled_hash'))[:12]}",
    )

    # 4) 查询 + 缓存命中
    # limit 取运行期随机值（< QUERY_MAX_ROWS）：避免命中 API 进程内 300s TTL 的旧同名 v1 缓存
    qbody = {
        "dimensions": ["date"],
        "time_range": {"start": "2026-12-18", "end": "2026-12-22"},
        "limit": random.randint(11, 4999),
    }
    status, resp = c.call("POST", "/api/v1/metrics/order_fulfill_rate/query", qbody)
    q1 = resp.get("data") or {}
    status2, resp2 = c.call("POST", "/api/v1/metrics/order_fulfill_rate/query", qbody)
    q2 = resp2.get("data") or {}
    ck.check(
        "查询首次未命中、二次命中缓存",
        status == 200 and status2 == 200 and q1.get("cached") is False and q2.get("cached") is True
        and q1.get("rows") == q2.get("rows") and q1.get("row_count", 0) > 0,
        f"rows={q1.get('row_count')} cached={q1.get('cached')}->{q2.get('cached')}",
    )

    # 5) 更新草稿 v2，当前查询仍走 v1
    status, resp = c.call("PUT", "/api/v1/metrics/order_fulfill_rate", {"dsl_yaml": RATIO_V2, "changelog": "调整精度"})
    data = resp.get("data") or {}
    ck.check(
        "更新生成草稿 v2",
        status == 200 and data.get("current_version") == 1 and (data.get("draft_version") or {}).get("version_no") == 2,
        f"http={status}",
    )
    status, resp = c.call("POST", "/api/v1/metrics/order_fulfill_rate/query", qbody)
    ck.check("发布前查询仍读 v1", status == 200 and resp["data"]["metric_version"] == 1, f"v={resp.get('data', {}).get('metric_version')}")

    # 6) 发布 v2：v1 deprecated，缓存失效
    status, resp = c.call("POST", "/api/v1/metrics/order_fulfill_rate/publish", {"changelog": "发布 v2"})
    ck.check("发布 v2", status == 200 and resp["data"]["current_version"] == 2, f"http={status}")
    status, resp = c.call("GET", "/api/v1/metrics/order_fulfill_rate/versions")
    versions = {v["version_no"]: v["status"] for v in resp["data"]["items"]}
    ck.check("旧版自动 deprecated", versions.get(1) == "deprecated" and versions.get(2) == "published", f"{versions}")
    status, resp = c.call("POST", "/api/v1/metrics/order_fulfill_rate/query", qbody)
    q3 = resp.get("data") or {}
    ck.check(
        "发布后缓存自动失效",
        status == 200 and q3.get("cached") is False and q3.get("metric_version") == 2,
        f"cached={q3.get('cached')} v={q3.get('metric_version')}",
    )

    # 7) 指定旧版本查询（钉版可执行）
    status, resp = c.call("POST", "/api/v1/metrics/order_fulfill_rate/query", {**qbody, "version": 1})
    ck.check(
        "deprecated 版本可指定查询",
        status == 200 and resp["data"]["metric_version"] == 1,
        f"http={status}",
    )

    # 8) 派生指标
    status, resp = c.call("POST", "/api/v1/metrics", {"dsl_yaml": DERIVED_OK})
    ck.check("创建派生指标", status == 200, f"http={status}")
    status, resp = c.call("POST", "/api/v1/metrics/output_qty_derived/publish", {})
    ck.check("发布派生指标", status == 200 and resp["data"]["status"] == "published", f"http={status}")
    status, resp = c.call("POST", "/api/v1/metrics/output_qty_derived/query", {"dimensions": ["date"], "limit": 3})
    ck.check("查询派生指标", status == 200 and resp["data"]["row_count"] > 0, f"rows={resp.get('data', {}).get('row_count')}")

    # 9) 校验错误码
    status, resp = c.call("POST", "/api/v1/metrics", {"dsl_yaml": BAD_AGG_YAML})
    codes = [e.get("code") for e in (resp.get("data") or {}).get("errors", [])]
    ck.check("非法聚合返回 AGG_NOT_ALLOWED", status == 422 and "AGG_NOT_ALLOWED" in codes, f"http={status} codes={codes}")

    status, resp = c.call("POST", "/api/v1/metrics", {"dsl_yaml": DERIVED_MISSING_BASE})
    codes = [e.get("code") for e in (resp.get("data") or {}).get("errors", [])]
    ck.check("未发布基础指标返回 BASE_METRIC_UNPUBLISHED", status == 422 and "BASE_METRIC_UNPUBLISHED" in codes, f"codes={codes}")

    status, resp = c.call("POST", "/api/v1/metrics/no_such/query", {"dimensions": ["date"]})
    ck.check("不存在指标返回 404", status == 404, f"http={status}")

    # 10) 扩展路由同样可用
    status, resp = c.call("GET", "/api/extensions/metric-engine/metrics?page_size=5")
    ck.check("扩展路由 /api/extensions/metric-engine/metrics", status == 200 and resp["data"]["total"] >= 2, f"total={resp.get('data', {}).get('total')}")
    status, resp = c.call("GET", "/api/v1/dimensions")
    ck.check("维度列表", status == 200 and len(resp["data"]["items"]) >= 3, f"items={len(resp.get('data', {}).get('items', []))}")

    print(f"RESULT: {'PASS' if not ck.failures else 'FAIL'} failures={len(ck.failures)}")
    if ck.failures:
        print("FAILED:", ", ".join(ck.failures))
    return 0 if not ck.failures else 1


if __name__ == "__main__":
    sys.exit(main())
