"""M3 冒烟：看板设计器/版本/发布/渲染/模板/大屏、预警规则评估与静默、看板血缘。"""
from __future__ import annotations

import argparse
import copy
import json
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROD_KEY = "prod_board_smoke"
SCREEN_KEY = "equip_screen_smoke"
BAD_KEY = "bad_board_smoke"
ALERT_KEY = "smoke_alert_output_qty"
WEBHOOK_PORT = 18999
WEBHOOK_URL = f"http://127.0.0.1:{WEBHOOK_PORT}/hook"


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


def psql(sql: str, psql_bin: str) -> str:
    proc = subprocess.run(
        [psql_bin, "-U", "datahub", "-h", "127.0.0.1", "-d", "datahub", "-Atc", sql],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"psql 失败：{proc.stderr[:300]}")
    return proc.stdout.strip()


def login(base: str, username: str, password: str) -> Client | None:
    c = Client(base)
    st, resp = c.call("POST", "/api/v1/auth/login", {"username": username, "password": password})
    if st == 200:
        c.token = resp["data"]["access_token"]
        return c
    return None


def setup_app_setting(psql_bin: str) -> None:
    payload = json.dumps({"webhook:test": WEBHOOK_URL}, ensure_ascii=False).replace("'", "''")
    psql(
        "DELETE FROM app_setting WHERE key = 'alert.channels';"
        f"INSERT INTO app_setting(key, value_json, remark, updated_at) VALUES ('alert.channels', '{payload}'::jsonb, 'smoke m3', now());",
        psql_bin,
    )


def cleanup(psql_bin: str) -> None:
    psql(
        f"DELETE FROM alert_rule WHERE key = '{ALERT_KEY}';"
        f"DELETE FROM audit_log WHERE target_key IN ('{ALERT_KEY}', '{PROD_KEY}', '{SCREEN_KEY}', '{BAD_KEY}');"
        f"DELETE FROM dashboard_version WHERE dashboard_id IN (SELECT id FROM dashboard WHERE key IN ('{PROD_KEY}', '{SCREEN_KEY}', '{BAD_KEY}'));"
        f"DELETE FROM dashboard WHERE key IN ('{PROD_KEY}', '{SCREEN_KEY}', '{BAD_KEY}');"
        "DELETE FROM app_setting WHERE key = 'alert.channels';",
        psql_bin,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8610")
    parser.add_argument("--user", default="admin")
    parser.add_argument("--password", default="TempAdmin12345")
    parser.add_argument("--psql", default="/www/server/pgsql/bin/psql")
    args = parser.parse_args()
    ck = Checker()

    admin = login(args.base, args.user, args.password)
    ck.check("admin 登录", admin is not None)
    if admin is None:
        return 1

    cleanup(args.psql)
    setup_app_setting(args.psql)

    # ---------- M3-07 模板 ----------
    st, resp = admin.call("GET", "/api/v1/dashboards/templates")
    templates = (resp.get("data") or {}).get("items", [])
    tpl_keys = {t["key"] for t in templates}
    ck.check(
        "M3-07 三套行业模板",
        st == 200 and {"production_overview", "quality_overview", "equipment_screen"} <= tpl_keys,
        f"http={st} keys={sorted(tpl_keys)}",
    )

    # ---------- M3-04 模板导入 / 保存 / 版本 / 发布 ----------
    st, resp = admin.call(
        "POST",
        "/api/v1/dashboards/from-template",
        {"template_key": "production_overview", "key": PROD_KEY, "name": "生产看板（冒烟）"},
    )
    created = resp.get("data") or {}
    ck.check(
        "由模板导入看板（指标钉版）",
        st == 200
        and created.get("key") == PROD_KEY
        and created.get("version") == 1
        and len((created.get("layout_json") or {}).get("components", [])) == 5
        and all(
            isinstance((c.get("data") or {}).get("metric_version"), int)
            for c in (created.get("layout_json") or {}).get("components", [])
        ),
        f"http={st} version={created.get('version')}",
    )
    layout1 = created.get("layout_json") or {}

    st, resp = admin.call("GET", f"/api/v1/dashboards/{PROD_KEY}")
    got = resp.get("data") or {}
    ck.check(
        "读取看板布局无损",
        st == 200 and got.get("layout_json") == layout1,
        f"http={st}",
    )

    # M3-03 渲染 + 筛选
    st, resp = admin.call(
        "POST",
        f"/api/v1/dashboards/{PROD_KEY}/render",
        {"filters": {"date": "last_7_days"}, "refresh_cache": True},
    )
    rendered = (resp.get("data") or {}).get("components", {})
    c1 = rendered.get("c1") or {}
    c2 = rendered.get("c2") or {}
    c5 = rendered.get("c5") or {}
    ck.check(
        "M3-03 渲染 5 个组件均成功且有数据",
        st == 200
        and len(rendered) == 5
        and all((rendered.get(cid) or {}).get("ok") for cid in ("c1", "c2", "c3", "c4", "c5"))
        and len(c1.get("rows", [])) > 0
        and len(c2.get("rows", [])) > 0
        and len(c5.get("rows", [])) > 0,
        f"http={st} ok={[k for k, v in rendered.items() if v.get('ok')]} rows c1={len(c1.get('rows', []))} c2={len(c2.get('rows', []))}",
    )
    ck.check(
        "渲染响应带指标钉版版本",
        isinstance(c1.get("metric_version"), int) and c1.get("metric_version") == layout1["components"][0]["data"]["metric_version"],
        f"metric_version={c1.get('metric_version')}",
    )

    # 钉旧版本：c4 改回 v1，保存生成 v2，渲染 c4 仍走 v1
    layout2 = copy.deepcopy(layout1)
    c4 = next(c for c in layout2["components"] if c["id"] == "c4")
    c4["data"]["metric_version"] = 1
    c4["layout"]["x"] = 0
    c4["layout"]["y"] = 8
    st, resp = admin.call(
        "PUT",
        f"/api/v1/dashboards/{PROD_KEY}",
        {"layout_json": layout2, "changelog": "钉旧版 c4=1 + 移动位置"},
    )
    updated = resp.get("data") or {}
    ck.check(
        "M3-04 保存生成新版本并回到草稿",
        st == 200 and updated.get("version") == 2 and updated.get("status") == "draft",
        f"http={st} version={updated.get('version')} status={updated.get('status')}",
    )
    st, resp = admin.call(
        "POST",
        f"/api/v1/dashboards/{PROD_KEY}/render",
        {"filters": {"date": "last_7_days"}, "components": ["c4"]},
    )
    comps = (resp.get("data") or {}).get("components", {})
    ck.check(
        "组件钉版：c4 渲染使用 metric_version=1",
        st == 200 and set(comps.keys()) == {"c4"} and (comps.get("c4") or {}).get("metric_version") == 1,
        f"http={st} c4={json.dumps(comps.get('c4'), ensure_ascii=False)[:160]}",
    )
    st, resp = admin.call("GET", f"/api/v1/dashboards/{PROD_KEY}/versions")
    versions = (resp.get("data") or {}).get("items", [])
    ck.check(
        "版本列表含 v1/v2",
        st == 200 and {v["version"] for v in versions} >= {1, 2},
        f"http={st} versions={[v['version'] for v in versions]}",
    )

    st, resp = admin.call("POST", f"/api/v1/dashboards/{PROD_KEY}/publish")
    pub = resp.get("data") or {}
    ck.check(
        "M3-04 发布成功（status=published）",
        st == 200 and pub.get("status") == "published",
        f"http={st} resp={json.dumps(resp, ensure_ascii=False)[:200]}",
    )
    st, resp = admin.call("GET", f"/api/v1/dashboards/{PROD_KEY}")
    after_pub = resp.get("data") or {}
    ck.check(
        "发布后查看布局与设计一致",
        st == 200 and after_pub.get("layout_json") == layout2 and after_pub.get("status") == "published",
        f"http={st} status={after_pub.get('status')}",
    )

    # 发布校验：未发布/不存在的指标 422
    bad_layout = {
        "schema_version": 1,
        "mode": "normal",
        "canvas": {"cols": 12},
        "components": [
            {
                "id": "x1",
                "type": "line",
                "title": "坏指标",
                "layout": {"x": 0, "y": 0, "w": 6, "h": 4},
                "data": {"source": "metric", "metric_key": "no_such_metric"},
            }
        ],
    }
    st, _ = admin.call("POST", "/api/v1/dashboards", {"key": BAD_KEY, "name": "校验用", "layout_json": bad_layout})
    st2, resp2 = admin.call("POST", f"/api/v1/dashboards/{BAD_KEY}/publish")
    ck.check(
        "发布校验：引用不存在指标返回 422",
        st == 200 and st2 == 422 and "VALIDATION" in json.dumps(resp2, ensure_ascii=False),
        f"create={st} publish={st2}",
    )

    # 非法布局校验：越界 / 禁止 sql
    bad2 = {
        "schema_version": 1,
        "canvas": {"cols": 12},
        "components": [
            {"id": "x1", "type": "line", "layout": {"x": 10, "y": 0, "w": 6, "h": 4}, "data": {"source": "metric", "metric_key": "oee"}}
        ],
    }
    st, _ = admin.call("POST", "/api/v1/dashboards", {"key": BAD_KEY + "_2", "layout_json": bad2})
    ck.check("布局校验：超出 12 栅格被拒绝", st == 422, f"http={st}")
    psql(f"DELETE FROM dashboard WHERE key = '{BAD_KEY}_2';", args.psql)

    # ---------- M3-05 大屏 ----------
    st, resp = admin.call(
        "POST",
        "/api/v1/dashboards/from-template",
        {"template_key": "equipment_screen", "key": SCREEN_KEY, "name": "设备大屏（冒烟）"},
    )
    screen = resp.get("data") or {}
    st2, _ = admin.call("POST", f"/api/v1/dashboards/{SCREEN_KEY}/publish")
    st3, resp3 = admin.call(
        "POST",
        f"/api/v1/dashboards/{SCREEN_KEY}/render",
        {"filters": {"date": "last_7_days"}},
    )
    sc = (resp3.get("data") or {}).get("components", {})
    ck.check(
        "M3-05 大屏模板导入/发布/渲染 6 组件",
        st == 200
        and screen.get("mode") == "screen"
        and st2 == 200
        and st3 == 200
        and len(sc) == 6
        and all(v.get("ok") for v in sc.values())
        and len((sc.get("c6") or {}).get("rows", [])) > 0,
        f"http={st}/{st2}/{st3} mode={screen.get('mode')} rows c6={len((sc.get('c6') or {}).get('rows', []))}",
    )

    # ---------- 血缘：metric -> dashboard ----------
    st, resp = admin.call("GET", "/api/v1/lineage/metric/output_qty?direction=down&depth=4")
    lin = resp.get("data") or {}
    ck.check(
        "看板血缘：metric output_qty 下游含看板",
        st == 200 and PROD_KEY in (lin.get("impacted_dashboards") or []),
        f"http={st} impacted_dashboards={lin.get('impacted_dashboards')}",
    )
    st, resp = admin.call("GET", f"/api/v1/lineage/dashboard/{PROD_KEY}?direction=up&depth=3")
    lin2 = resp.get("data") or {}
    keys = {(n["asset_type"], n["asset_key"]) for n in lin2.get("nodes", [])}
    ck.check(
        "看板血缘：dashboard 上游含指标",
        st == 200 and ("dashboard", PROD_KEY) in keys and ("metric", "output_qty") in keys,
        f"http={st} nodes={sorted(keys)[:8]}",
    )
    st, resp = admin.call("POST", "/api/v1/lineage/rebuild")
    types = ((resp.get("data") or {}).get("nodes_by_type") or {})
    ck.check(
        "lineage rebuild 含 dashboard 类型",
        st == 200 and types.get("dashboard", 0) >= 2,
        f"http={st} types={types}",
    )

    # ---------- M3-06 预警 ----------
    webhook_hits: list[dict] = []

    class HookHandler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            try:
                webhook_hits.append(json.loads(raw))
            except json.JSONDecodeError:
                webhook_hits.append({"raw": raw})
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"code":0}')

        def log_message(self, *a):  # noqa: D401
            return

    server = ThreadingHTTPServer(("127.0.0.1", WEBHOOK_PORT), HookHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    st, resp = admin.call(
        "POST",
        "/api/v1/alerts",
        {
            "key": ALERT_KEY,
            "metric_key": "output_qty",
            "comparator": "gt",
            "threshold": -1,
            "silence_min": 30,
            "channels": ["webhook:test"],
            "enabled": True,
        },
    )
    ck.check(
        "M3-06 创建预警规则",
        st == 200 and (resp.get("data") or {}).get("key") == ALERT_KEY,
        f"http={st} resp={json.dumps(resp, ensure_ascii=False)[:160]}",
    )
    st_bad, _ = admin.call(
        "POST",
        "/api/v1/alerts",
        {"key": ALERT_KEY + "_bad", "metric_key": "output_qty", "comparator": "gt", "threshold": 1, "channels": ["nope"]},
    )
    ck.check("未配置通道被拒绝 422", st_bad == 422, f"http={st_bad}")

    st, resp = admin.call("POST", "/api/v1/alerts/evaluate")
    ev = resp.get("data") or {}
    rule_res = next((r for r in ev.get("results", []) if r.get("rule") == ALERT_KEY), {})
    ck.check(
        "预警评估触发并推送 Webhook",
        st == 200
        and ev.get("triggered", 0) >= 1
        and rule_res.get("status") == "fired"
        and rule_res.get("triggered") is True
        and len(webhook_hits) >= 1
        and (rule_res.get("channels") or {}).get("sent") == ["webhook:test"],
        f"http={st} status={rule_res.get('status')} hits={len(webhook_hits)}",
    )
    hits_after_first = len(webhook_hits)
    audit_count = psql(
        f"SELECT count(*) FROM audit_log WHERE action = 'alert.fired' AND target_key = '{ALERT_KEY}';",
        args.psql,
    )
    ck.check("触发写入审计 alert.fired", audit_count.isdigit() and int(audit_count) >= 1, f"count={audit_count}")

    st, resp = admin.call("GET", "/api/v1/alerts?page=1&page_size=50")
    items = (resp.get("data") or {}).get("items", [])
    rule_item = next((i for i in items if i.get("key") == ALERT_KEY), {})
    ck.check(
        "规则列表回显最近触发与静默状态",
        st == 200 and bool(rule_item.get("last_fired_at")) and rule_item.get("silenced") is True,
        f"http={st} last_fired={rule_item.get('last_fired_at')} silenced={rule_item.get('silenced')}",
    )

    st, resp = admin.call("POST", "/api/v1/alerts/evaluate")
    ev2 = resp.get("data") or {}
    rule_res2 = next((r for r in ev2.get("results", []) if r.get("rule") == ALERT_KEY), {})
    ck.check(
        "静默期内不重复推送",
        st == 200
        and rule_res2.get("status") == "silenced"
        and rule_res2.get("silenced") is True
        and len(webhook_hits) == hits_after_first,
        f"status={rule_res2.get('status')} hits={len(webhook_hits)}/{hits_after_first}",
    )

    st, resp = admin.call(
        "PUT",
        f"/api/v1/alerts/{ALERT_KEY}",
        {"comparator": "gt", "threshold": 999999999999, "enabled": True},
    )
    st2, resp2 = admin.call("POST", "/api/v1/alerts/evaluate")
    rule_res3 = next(
        (r for r in (resp2.get("data") or {}).get("results", []) if r.get("rule") == ALERT_KEY), {}
    )
    ck.check(
        "更新阈值后不再触发",
        st == 200 and st2 == 200 and rule_res3.get("status") == "ok" and rule_res3.get("triggered") is False,
        f"http={st}/{st2} status={rule_res3.get('status')}",
    )
    server.shutdown()

    # ---------- 权限：只读用户不可写 ----------
    viewer = login(args.base, "authz_viewer", "TempPass12345")
    if viewer is not None:
        st, resp = viewer.call(
            "POST",
            "/api/v1/dashboards",
            {"key": "viewer_try", "name": "越权", "layout_json": {"schema_version": 1, "canvas": {"cols": 12}, "components": []}},
        )
        ck.check(
            "无 dashboard:write 用户创建看板 403",
            st == 403,
            f"http={st} resp={json.dumps(resp, ensure_ascii=False)[:120]}",
        )
    else:
        ck.check("只读用户登录", False, "authz_viewer 不可用")

    cleanup(args.psql)
    print(f"\n{'ALL PASS' if not ck.failures else 'FAILED: ' + ', '.join(ck.failures)}")
    return 0 if not ck.failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
