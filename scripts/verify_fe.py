#!/usr/bin/env python3
"""FE-1 ~ FE-7 验收：接口可验证部分（FE-1/2/3/4），UI 部分见 docs/FE-ACCEPTANCE.md 记录。

用法：
    python verify_fe.py --base http://127.0.0.1:8610 [--psql /www/server/pgsql/bin/psql]

覆盖：
    FE-1 只读用户打开设计器被拒：无 dashboard:write 的用户创建/修改/发布看板返回 403
    FE-2 属性面板只列指标可用维度：指标详情返回 dimensions 列表
    FE-3 布局无损 + 筛选联动：保存后读回一致；不同日期筛选渲染结果不同
    FE-4 组件钉版：固定旧 metric_version 的组件渲染仍走旧版本
"""
from __future__ import annotations

import argparse
import copy
import json
import subprocess
import time
import urllib.error
import urllib.request

TMP_KEY = "fe_pin_check"
DASH_KEY = "prod_demo"


class Client:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.token = ""

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        last_err: Exception | None = None
        for attempt in range(20):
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
            except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
                # 面板托管进程重启窗口：等待后重试
                last_err = exc
                time.sleep(3)
        raise RuntimeError(f"API 不可达：{last_err}")


def login(base: str, username: str, password: str) -> Client:
    client = Client(base)
    st, resp = client.call("POST", "/api/v1/auth/login", {"username": username, "password": password})
    if st != 200:
        raise SystemExit(f"登录失败 {username}: HTTP {st} {resp}")
    client.token = resp["data"]["access_token"]
    return client


def psql(sql: str, psql_bin: str) -> None:
    proc = subprocess.run(
        [psql_bin, "-U", "datahub", "-h", "127.0.0.1", "-d", "datahub", "-Atc", sql],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[:300])


class Checker:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.passed = 0

    def check(self, name: str, cond: bool, detail: str = "") -> None:
        if cond:
            self.passed += 1
        else:
            self.failures.append(name)
        print(f"{'PASS' if cond else 'FAIL'} {name}" + (f" | {detail}" if detail else ""))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8610")
    parser.add_argument("--psql", default="/www/server/pgsql/bin/psql")
    args = parser.parse_args()
    ck = Checker()

    admin = login(args.base, "admin", "TempAdmin12345")

    # ---------------- FE-1 只读用户不可写 ----------------
    print("\n== FE-1 无写权限打开设计器 ==")
    viewer = login(args.base, "authz_viewer", "TempPass12345")
    st, resp = viewer.call("GET", "/api/v1/auth/me")
    perms = set(((resp.get("data") or {}).get("permissions") or []))
    ck.check(
        "FE-1 只读用户权限含 dashboard:read、不含 write/publish",
        st == 200 and "datahub:dashboard:read" in perms and "datahub:dashboard:write" not in perms
        and "datahub:dashboard:publish" not in perms,
        f"http={st} perms={sorted(p for p in perms if 'dashboard' in p)}",
    )
    st, resp = viewer.call("GET", f"/api/v1/dashboards/{DASH_KEY}")
    ck.check("FE-1 只读用户可查看看板（read 允许）", st == 200, f"http={st}")
    st_put, resp_put = viewer.call(
        "PUT", f"/api/v1/dashboards/{DASH_KEY}", {"layout_json": {"schema_version": 1, "components": []}}
    )
    st_pub, resp_pub = viewer.call("POST", f"/api/v1/dashboards/{DASH_KEY}/publish")
    st_new, resp_new = viewer.call(
        "POST",
        "/api/v1/dashboards",
        {"key": "fe_viewer_try", "layout_json": {"schema_version": 1, "canvas": {"cols": 12}, "components": []}},
    )
    ck.check(
        "FE-1 只读用户修改/发布/新建看板均 403",
        st_put == 403 and st_pub == 403 and st_new == 403,
        f"put={st_put} publish={st_pub} create={st_new}",
    )

    # ---------------- FE-2 指标可用维度 ----------------
    print("\n== FE-2 属性面板只列指标可用维度 ==")
    st, resp = admin.call("GET", "/api/v1/metrics/oee")
    detail = resp.get("data") or {}
    dims = [d.get("key") if isinstance(d, dict) else d for d in (detail.get("dimensions") or [])]
    ck.check(
        "FE-2 指标详情返回可用维度列表",
        st == 200 and len(dims) >= 1 and all(isinstance(d, str) and d for d in dims),
        f"http={st} dimensions={dims}",
    )
    st2, resp2 = admin.call("GET", "/api/v1/metrics?page=1&page_size=100")
    items = (resp2.get("data") or {}).get("items", [])
    sample = items[:3]
    sample_dims = {}
    for item in sample:
        s3, r3 = admin.call("GET", f"/api/v1/metrics/{item['key']}")
        if s3 == 200:
            dd = (r3.get("data") or {}).get("dimensions") or []
            sample_dims[item["key"]] = [x.get("key") if isinstance(x, dict) else x for x in dd]
    ck.check(
        "FE-2 抽检指标维度来自指标定义（非前端硬编码）",
        len(sample_dims) >= 1 and all(len(v) >= 1 for v in sample_dims.values()),
        f"sample={sample_dims}",
    )

    # ---------------- FE-3 布局无损 + 筛选联动 ----------------
    print("\n== FE-3 布局无损与筛选联动 ==")
    st, resp = admin.call("GET", f"/api/v1/dashboards/{DASH_KEY}")
    board = resp.get("data") or {}
    layout = board.get("layout_json") or {}
    comp_ids = [c["id"] for c in layout.get("components", [])]
    st_save, resp_save = admin.call(
        "PUT", f"/api/v1/dashboards/{DASH_KEY}", {"layout_json": layout, "changelog": "FE-3 验收回写"}
    )
    st_get, resp_get = admin.call("GET", f"/api/v1/dashboards/{DASH_KEY}")
    layout_after = (resp_get.get("data") or {}).get("layout_json") or {}
    ck.check(
        "FE-3 保存后读回布局与设计完全一致（无损）",
        st == 200 and st_save == 200 and st_get == 200 and layout_after == layout and len(comp_ids) >= 3,
        f"components={comp_ids}",
    )
    st_r1, resp_r1 = admin.call(
        "POST", f"/api/v1/dashboards/{DASH_KEY}/render", {"filters": {"date": "last_7_days"}}
    )
    st_r2, resp_r2 = admin.call(
        "POST", f"/api/v1/dashboards/{DASH_KEY}/render", {"filters": {"date": "last_30_days"}}
    )
    r1 = (resp_r1.get("data") or {}).get("components", {})
    r2 = (resp_r2.get("data") or {}).get("components", {})
    ck.check(
        "FE-3 全部组件渲染成功",
        st_r1 == 200 and st_r2 == 200 and set(r1.keys()) == set(comp_ids)
        and all(v.get("ok") for v in r1.values()) and all(v.get("ok") for v in r2.values()),
        f"ok={sum(1 for v in r1.values() if v.get('ok'))}/{len(comp_ids)}",
    )
    ck.check(
        "FE-3 日期筛选联动生效（7 天 vs 30 天渲染结果不同）",
        json.dumps(r1, sort_keys=True) != json.dumps(r2, sort_keys=True),
        f"keys={sorted(r1.keys())}",
    )

    # ---------------- FE-4 组件钉版 ----------------
    print("\n== FE-4 组件钉版（旧版本口径不变） ==")
    st, resp = admin.call("GET", "/api/v1/metrics/completion_rate/versions")
    versions = (resp.get("data") or {}).get("items", [])
    version_nos = sorted(int(v.get("version_no") or v.get("version")) for v in versions if (v.get("version_no") or v.get("version")))
    latest = max(version_nos) if version_nos else 0
    old = min(version_nos) if version_nos else 0
    ck.check(
        "FE-4 指标 completion_rate 存在多个历史版本",
        st == 200 and len(version_nos) >= 2,
        f"versions={version_nos}",
    )
    psql(
        f"DELETE FROM dashboard_version WHERE dashboard_id IN (SELECT id FROM dashboard WHERE key='{TMP_KEY}');"
        f"DELETE FROM dashboard WHERE key='{TMP_KEY}';",
        args.psql,
    )
    layout_pin = {
        "schema_version": 1,
        "mode": "normal",
        "theme": "light",
        "canvas": {"cols": 12, "row_height": 40, "gap": 12},
        "filters": [],
        "components": [
            {
                "id": "old_pin",
                "type": "bar",
                "title": "旧版口径",
                "layout": {"x": 0, "y": 0, "w": 6, "h": 4},
                "data": {"source": "metric", "metric_key": "completion_rate", "dimensions": ["date"],
                         "metric_version": old, "time_range": "last_7_days"},
            },
            {
                "id": "new_pin",
                "type": "bar",
                "title": "最新口径",
                "layout": {"x": 6, "y": 0, "w": 6, "h": 4},
                "data": {"source": "metric", "metric_key": "completion_rate", "dimensions": ["date"],
                         "metric_version": latest, "time_range": "last_7_days"},
            },
        ],
    }
    st_c, resp_c = admin.call(
        "POST", "/api/v1/dashboards", {"key": TMP_KEY, "name": "FE-4 钉版校验", "layout_json": layout_pin}
    )
    st_p, resp_p = admin.call("POST", f"/api/v1/dashboards/{TMP_KEY}/publish")
    st_r, resp_r = admin.call(
        "POST", f"/api/v1/dashboards/{TMP_KEY}/render", {"filters": {"date": "last_7_days"}}
    )
    comps = (resp_r.get("data") or {}).get("components", {})
    ck.check(
        "FE-4 同一看板两组件分别按 v%d / v%d 渲染" % (old, latest),
        st_c == 200 and st_p == 200 and st_r == 200
        and (comps.get("old_pin") or {}).get("metric_version") == old
        and (comps.get("new_pin") or {}).get("metric_version") == latest
        and (comps.get("old_pin") or {}).get("ok") and (comps.get("new_pin") or {}).get("ok"),
        f"old={comps.get('old_pin', {}).get('metric_version')} new={comps.get('new_pin', {}).get('metric_version')}",
    )
    # 直接按版本查询指标，验证看板渲染值与指定版本查询一致
    tr = {"start": "2026-12-16", "end": "2026-12-22"}
    st_o, resp_o = admin.call(
        "POST", "/api/v1/metrics/completion_rate/query",
        {"dimensions": ["date"], "filters": [], "time_range": tr, "version": old, "limit": 500},
    )
    st_n, resp_n = admin.call(
        "POST", "/api/v1/metrics/completion_rate/query",
        {"dimensions": ["date"], "filters": [], "time_range": tr, "version": latest, "limit": 500},
    )
    rows_old = sorted((resp_o.get("data") or {}).get("rows", []), key=lambda r: json.dumps(r, sort_keys=True))
    rows_new = sorted((resp_n.get("data") or {}).get("rows", []), key=lambda r: json.dumps(r, sort_keys=True))
    render_old = sorted((comps.get("old_pin") or {}).get("rows", []), key=lambda r: json.dumps(r, sort_keys=True))
    render_new = sorted((comps.get("new_pin") or {}).get("rows", []), key=lambda r: json.dumps(r, sort_keys=True))
    ck.check(
        "FE-4 看板渲染结果与指定版本指标查询一致",
        st_o == 200 and st_n == 200 and rows_old == render_old and rows_new == render_new,
        f"old_rows={len(rows_old)} new_rows={len(rows_new)}",
    )
    psql(
        f"DELETE FROM dashboard_version WHERE dashboard_id IN (SELECT id FROM dashboard WHERE key='{TMP_KEY}');"
        f"DELETE FROM dashboard WHERE key='{TMP_KEY}';",
        args.psql,
    )

    total = ck.passed + len(ck.failures)
    print(f"\nRESULT: {'PASS' if not ck.failures else 'FAIL'} ({ck.passed}/{total})")
    return 0 if not ck.failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
