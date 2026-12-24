"""P1-1 多租户配额 / 密钥派生 / 跨租户隔离与审计冒烟。

用法：
    python scripts/smoke_tenant_quota.py [--user smoke_admin --password ...]
覆盖：
- 同步任务/指标/看板/月查询量四类配额门禁（超限返回 HTTP 429 + data.error=QUOTA_EXCEEDED）
- 租户级 APP_SECRET_KEY 派生（跨租户不可互解、存量密文兼容）
- A/B 租户在指标/看板/数据源/血缘/配额/审计上的越权全部 403/404
- 配额与审计变更写入租户维度审计且可按 workspace 检索
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = str(ROOT / "backend")
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

WS_A = "tnt_smoke_a"
WS_B = "tnt_smoke_b"
M1, M2 = "tnt_smoke_m1", "tnt_smoke_m2"
D1, D2 = "tnt_smoke_d1", "tnt_smoke_d2"
SRC = "tnt_smoke_src"
J1, J2 = "tnt_smoke_j1", "tnt_smoke_j2"
UA, UB = "tnt_smoke_user_a", "tnt_smoke_user_b"
USER_PW = "TntSmoke#2026"


class Client:
    def __init__(self, base: str, ws: str = ""):
        self.base = base.rstrip("/")
        self.token = ""
        self.ws = ws

    def call(self, method: str, path: str, body: dict | None = None, ws: str | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        token = self.token
        if token:
            req.add_header("Authorization", "Bearer " + token)
        use_ws = self.ws if ws is None else ws
        if use_ws:
            req.add_header("X-Workspace", use_ws)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            try:
                return exc.code, json.loads(raw)
            except json.JSONDecodeError:
                return exc.code, {"raw": raw}


def _login(base: str, username: str, password: str) -> Client:
    c = Client(base)
    st, resp = c.call("POST", "/api/v1/auth/login", {"username": username, "password": password})
    if st != 200:
        raise RuntimeError(f"login failed {username}: {st} {resp}")
    c.token = resp["data"]["access_token"]
    return c


def _dsl(key: str) -> str:
    return f"""
schema_version: 1
key: {key}
name: 租户配额冒烟指标
business_domain: production
metric_type: atom
unit: 件
precision: 0
source:
  table: dws_production_output_daily
  dbt_model: dws_production_output_daily
measure:
  column: finished_qty
  aggregate: sum
time_window:
  column: stat_date
  granularity: day
  default: last_7_days
dimensions: [date, workshop]
"""


def _cleanup() -> None:
    from sqlalchemy import text

    from app.db import SessionLocal

    db = SessionLocal()
    try:
        ws_rows = db.execute(
            text("SELECT id FROM ent_workspace WHERE code IN (:a, :b)"), {"a": WS_A, "b": WS_B}
        ).fetchall()
        ids = [int(r[0]) for r in ws_rows]
        if ids:
            id_csv = ",".join(str(i) for i in ids)
            db.execute(text(f"DELETE FROM ent_workspace_monthly_usage WHERE workspace_id IN ({id_csv})"))
            db.execute(text(f"DELETE FROM ent_workspace_quota WHERE workspace_id IN ({id_csv})"))
        db.execute(text("DELETE FROM ent_workspace WHERE code LIKE 'tnt_smoke_%'"))
        # 清理测试资源的租户映射（含软删残留）
        db.execute(text("DELETE FROM ent_workspace_resource WHERE resource_key LIKE 'tnt_smoke_%'"))
        # 同步任务与数据源做软删，避免外键引用（sync_run 等）冲突
        db.execute(text("UPDATE sync_job SET deleted_at = now(), enabled = false WHERE key LIKE 'tnt_smoke_%'"))
        db.execute(text("UPDATE data_source SET deleted_at = now(), status = 'paused' WHERE key LIKE 'tnt_smoke_%'"))
        # 指标硬清理（先解除 current_version_id 引用）
        mrows = db.execute(text("SELECT id FROM metric WHERE key LIKE 'tnt_smoke_m%'")).fetchall()
        if mrows:
            mid_csv = ",".join(str(int(r[0])) for r in mrows)
            db.execute(text(f"UPDATE metric SET current_version_id = NULL WHERE id IN ({mid_csv})"))
            if db.execute(text("SELECT to_regclass('dataset_version_pin') IS NOT NULL")).scalar():
                db.execute(text(f"DELETE FROM dataset_version_pin WHERE metric_id IN ({mid_csv})"))
            db.execute(text(f"DELETE FROM metric_dimension WHERE metric_id IN ({mid_csv})"))
            db.execute(text(f"DELETE FROM metric_version WHERE metric_id IN ({mid_csv})"))
            db.execute(text(f"DELETE FROM metric WHERE id IN ({mid_csv})"))
        # 看板硬清理（dashboard_version / alert_rule 外键 CASCADE）
        if db.execute(text("SELECT to_regclass('dashboard') IS NOT NULL")).scalar():
            db.execute(text("DELETE FROM dashboard WHERE key LIKE 'tnt_smoke_d%'"))
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _ensure_user(admin: Client, username: str) -> int:
    st, _ = admin.call(
        "POST", "/api/v1/users",
        {"username": username, "password": USER_PW, "display_name": username, "roles": ["viewer"]},
    )
    if st != 200:
        admin.call("PUT", f"/api/v1/users/{username}", {"password": USER_PW, "roles": ["viewer"], "status": "active"})
    st, resp = admin.call("GET", "/api/v1/users?page=1&page_size=200")
    for item in (resp.get("data") or {}).get("items", []):
        if item["username"] == username:
            return int(item["id"])
    raise RuntimeError(f"user ensure failed: {username}")


def _quota_err(resp: dict) -> str:
    return str(((resp.get("data") or {}).get("error")) or "")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8610")
    ap.add_argument("--user", default="smoke_admin")
    ap.add_argument("--password", default="SmokeAdmin#2026")
    args = ap.parse_args()

    from app.core.crypto import decrypt_json, derive_tenant_key, encrypt_json

    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(f"{'PASS' if ok else 'FAIL'} {name}" + (f" | {detail}" if detail else ""))
        if not ok:
            failures.append(name)

    _cleanup()
    admin = _login(args.base, args.user, args.password)
    admin.ws = ""

    try:
        # 0) 租户密钥派生单测级检查
        t1, t2 = encrypt_json({"pw": "secret"}, workspace=WS_A), encrypt_json({"pw": "secret"}, workspace=WS_B)
        legacy = encrypt_json({"pw": "secret"})
        check(
            "租户密钥派生隔离且自描述解密正确",
            t1 != t2 and t1.startswith("w1$") and decrypt_json(t1) == {"pw": "secret"}
            and decrypt_json(t1, workspace=WS_A) == {"pw": "secret"},
        )
        cross_fail = False
        try:
            decrypt_json(t1, workspace=WS_B)
        except ValueError:
            cross_fail = True
        legacy_ok = not legacy.startswith("w1$") and decrypt_json(legacy) == {"pw": "secret"}
        check("跨租户密钥不可互解且存量密文兼容", cross_fail and legacy_ok and derive_tenant_key(WS_A) != derive_tenant_key(WS_B))

        # 1) 建两个工作空间与两个非超管成员用户
        for code, name in ((WS_A, "冒烟租户A"), (WS_B, "冒烟租户B")):
            st, resp = admin.call("POST", "/api/v1/enterprise/workspaces", {"code": code, "name": name})
            check(f"创建工作空间 {code}", st == 200, f"http={st}")
        uid_a = _ensure_user(admin, UA)
        uid_b = _ensure_user(admin, UB)
        admin.call("POST", f"/api/v1/enterprise/workspaces/{WS_A}/members", {"user_id": uid_a, "role": "member"})
        admin.call("POST", f"/api/v1/enterprise/workspaces/{WS_B}/members", {"user_id": uid_b, "role": "member"})

        # 2) 配额上限设置
        st, resp = admin.call(
            "PUT", f"/api/v1/enterprise/workspaces/{WS_A}/quota",
            {"max_sync_jobs": 1, "max_metrics": 1, "max_dashboards": 1, "monthly_query_limit": 2},
        )
        check("设置 A 租户配额上限", st == 200 and resp["data"]["limits"]["max_metrics"] == 1, f"http={st}")

        # 3) 在 X-Workspace: A 下创建资源并验证配额门禁
        st, resp = admin.call("POST", "/api/v1/sources", {
            "key": SRC, "name": "冒烟源", "source_type": "mysql",
            "connection": {"name": "default", "conn_role": "source", "config": {"host": "127.0.0.1", "port": 3306, "database": "dummy", "user": "ro"}, "secret": {"password": "dummy"}},
        }, ws=WS_A)
        check("A 租户下创建数据源", st == 200, f"http={st} {str(resp)[:120]}")

        jbase = {"source_key": SRC, "connection_name": "default", "mode": "incremental", "source_table": "orders", "target_table": "tnt_smoke_ods_x", "enabled": False}
        st, _ = admin.call("POST", "/api/v1/sync-jobs", {"key": J1, "name": "J1", **jbase}, ws=WS_A)
        st2, resp2 = admin.call("POST", "/api/v1/sync-jobs", {"key": J2, "name": "J2", **jbase}, ws=WS_A)
        check("同步任务数配额：第 1 个成功、第 2 个 429 QUOTA_EXCEEDED", st == 200 and st2 == 429 and _quota_err(resp2) == "QUOTA_EXCEEDED", f"st={st}/{st2} err={_quota_err(resp2)}")

        st, _ = admin.call("POST", "/api/v1/metrics", {"dsl_yaml": _dsl(M1)}, ws=WS_A)
        admin.call("POST", f"/api/v1/metrics/{M1}/publish", {"changelog": "v1"}, ws=WS_A)
        st2, resp2 = admin.call("POST", "/api/v1/metrics", {"dsl_yaml": _dsl(M2)}, ws=WS_A)
        check("指标数配额：第 1 个成功、第 2 个 429 QUOTA_EXCEEDED", st == 200 and st2 == 429 and _quota_err(resp2) == "QUOTA_EXCEEDED", f"st={st}/{st2} err={_quota_err(resp2)}")

        layout_ok = {"schema_version": 1, "canvas": {"cols": 12}, "components": []}
        st, _ = admin.call("POST", "/api/v1/dashboards", {"key": D1, "name": "看板1", "layout_json": layout_ok}, ws=WS_A)
        st2, resp2 = admin.call("POST", "/api/v1/dashboards", {"key": D2, "name": "看板2", "layout_json": layout_ok}, ws=WS_A)
        check("看板数配额：第 1 个成功、第 2 个 429 QUOTA_EXCEEDED", st == 200 and st2 == 429 and _quota_err(resp2) == "QUOTA_EXCEEDED", f"st={st}/{st2} err={_quota_err(resp2)}")

        # 4) 月度查询配额（limit 递增保证非缓存查询）
        codes = []
        for lim in (101, 102, 103):
            qs, qr = admin.call("POST", f"/api/v1/metrics/{M1}/query", {"dimensions": ["date"], "time_range": {"start": "2026-12-18", "end": "2026-12-22"}, "limit": lim}, ws=WS_A)
            codes.append((qs, _quota_err(qr)))
        st, resp = admin.call("GET", f"/api/v1/enterprise/workspaces/{WS_A}/quota")
        used_q = (resp.get("data", {}).get("usage") or {}).get("monthly_query_used")
        check(
            "月度查询配额：前 2 次放行、第 3 次 429 QUOTA_EXCEEDED",
            codes[:2] == [(200, ""), (200, "")] and codes[2][0] == 429 and codes[2][1] == "QUOTA_EXCEEDED" and used_q == 2,
            f"codes={codes} used={used_q}",
        )

        # 5) 跨租户隔离（非超管 viewer A / viewer B）
        va = _login(args.base, UA, USER_PW)
        vb = _login(args.base, UB, USER_PW)
        st, resp = vb.call("GET", "/api/v1/metrics?page=1&page_size=200", ws=WS_B)
        b_metric_keys = [i["key"] for i in (resp.get("data") or {}).get("items", [])]
        _, r_dm = vb.call("GET", f"/api/v1/metrics/{M1}", ws=WS_B)
        st_dm, _ = vb.call("GET", f"/api/v1/metrics/{M1}", ws=WS_B)
        st_dd, _ = vb.call("GET", f"/api/v1/dashboards/{D1}", ws=WS_B)
        st_ds, _ = vb.call("GET", f"/api/v1/sources/{SRC}", ws=WS_B)
        st_dl, r_dl = vb.call("GET", f"/api/v1/lineage/metric/{M1}?direction=down&depth=3", ws=WS_B)
        st_sw, _ = vb.call("GET", "/api/v1/metrics?page=1&page_size=20", ws=WS_A)
        check(
            "B 租户不可见 A 指标/看板/数据源，切到 A 工作空间被拒",
            M1 not in b_metric_keys and st_dm == 404 and st_dd == 404 and st_ds == 404 and st_sw == 403,
            f"m1_in_list={M1 in b_metric_keys} st={st_dm}/{st_dd}/{st_ds}/switch={st_sw}",
        )
        check("B 租户不可追踪 A 指标血缘", st_dl == 404, f"http={st_dl}")

        st_qa, _ = vb.call("GET", f"/api/v1/enterprise/workspaces/{WS_A}/quota", ws=WS_B)
        st_aa, _ = vb.call("GET", f"/api/v1/enterprise/workspaces/{WS_A}/audit-logs", ws=WS_B)
        check("B 租户不可读 A 配额与 A 审计日志", st_qa == 403 and st_aa == 403, f"http={st_qa}/{st_aa}")

        # 6) 租户维度审计（X-Workspace 头自动落 detail.workspace_code + workspace 过滤）
        st, resp = admin.call("GET", f"/api/v1/audit-logs?workspace={WS_A}&page_size=50")
        a_audits = (resp.get("data") or {}).get("items", [])
        has_ws_tag = any((a.get("detail") or {}).get("workspace_code") == WS_A for a in a_audits)
        st, resp = admin.call("GET", f"/api/v1/enterprise/workspaces/{WS_A}/audit-logs?page_size=50")
        t_items = (resp.get("data") or {}).get("items", [])
        all_tagged = bool(t_items) and all((i.get("detail") or {}).get("workspace_code") == WS_A for i in t_items)
        check("审计日志支持按租户检索且租户内全部归属该租户", st == 200 and has_ws_tag and all_tagged, f"items={len(t_items)}")

        # A 成员可查自己配额
        st, _ = va.call("GET", f"/api/v1/enterprise/workspaces/{WS_A}/quota", ws=WS_A)
        check("A 租户成员可读本租户配额用量", st == 200, f"http={st}")
    finally:
        _cleanup()

    print(f"RESULT: {'PASS' if not failures else 'FAIL'} failures={len(failures)}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
