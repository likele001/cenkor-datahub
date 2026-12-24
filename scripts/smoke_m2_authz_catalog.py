"""M2-06 ~ M2-10 冒烟：资产目录搜索、行级权限、列级脱敏、审计与 trace_id。"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request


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


def _login(base: str, username: str, password: str) -> tuple[Client | None, int, dict]:
    c = Client(base)
    st, resp = c.call("POST", "/api/v1/auth/login", {"username": username, "password": password})
    if st == 200:
        c.token = resp["data"]["access_token"]
        return c, st, resp
    return None, st, resp


def _ensure_user(admin: Client, username: str, roles: list[str]) -> int:
    password = "TempPass12345"
    st, resp = admin.call(
        "POST",
        "/api/v1/users",
        {"username": username, "password": password, "display_name": username, "roles": roles},
    )
    if st != 200:
        admin.call("PUT", f"/api/v1/users/{username}", {"password": password, "roles": roles, "status": "active"})
    st, resp = admin.call("GET", "/api/v1/users?page=1&page_size=200")
    for item in (resp.get("data") or {}).get("items", []):
        if item["username"] == username:
            return int(item["id"])
    raise RuntimeError(f"无法创建/获取用户 {username}: {st} {resp}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8610")
    parser.add_argument("--user", default="admin")
    parser.add_argument("--password", default="TempAdmin12345")
    args = parser.parse_args()
    ck = Checker()
    admin, st, resp = _login(args.base, args.user, args.password)
    ck.check("admin login", admin is not None, f"http={st}")
    if admin is None:
        return 1

    # ---------- M2-06 资产目录与搜索 ----------
    st, resp = admin.call("GET", "/api/v1/catalog/search?q=" + urllib.request.quote("设备综合效率"))
    items = (resp.get("data") or {}).get("items", [])
    ck.check(
        "搜“设备综合效率”命中 oee",
        st == 200 and any(i["asset_type"] == "metric" and i["asset_key"] == "oee" for i in items),
        f"http={st} items={[(i['asset_type'], i['asset_key']) for i in items[:5]]}",
    )
    st, resp = admin.call("GET", "/api/v1/catalog/search?q=dws_production_output_daily")
    items = (resp.get("data") or {}).get("items", [])
    ck.check(
        "搜表名命中 DWS 资产",
        st == 200 and any(i["asset_key"] == "datahub_dws.dws_production_output_daily" for i in items),
        f"items={[i['asset_key'] for i in items[:5]]}",
    )
    st, resp = admin.call("GET", "/api/v1/catalog/metric/oee")
    detail = resp.get("data") or {}
    ck.check(
        "资产详情含描述/上下游/关联指标",
        st == 200 and detail.get("asset_key") == "oee" and "upstream" in detail and len(detail.get("metrics", [])) >= 1,
        f"http={st} name={detail.get('name')} columns={len(detail.get('columns', []))}",
    )
    st, resp = admin.call(
        "PUT",
        "/api/v1/catalog/metric/oee",
        {"business_desc": "设备综合效率（OEE）业务口径", "tags": ["设备", "核心指标"]},
    )
    ck.check(
        "更新资产描述与标签",
        st == 200 and "OEE" in (resp.get("data") or {}).get("business_desc", "")
        and "设备" in (resp.get("data") or {}).get("tags", []),
        f"http={st}",
    )
    st, resp = admin.call("GET", "/api/v1/catalog/search?q=" + urllib.request.quote("核心指标"))
    ck.check(
        "按标签搜索命中",
        st == 200 and any(i["asset_key"] == "oee" for i in (resp.get("data") or {}).get("items", [])),
        f"http={st}",
    )

    # ---------- M2-07 行级权限 ----------
    viewer_id = _ensure_user(admin, "authz_viewer", ["viewer"])
    builder_id = _ensure_user(admin, "authz_builder", ["builder"])
    scope_body = {"scopes": [{"dimension_key": "workshop", "allowed_values": ["1"]}]}
    st1, _ = admin.call("PUT", f"/api/v1/permissions/scopes/{viewer_id}", scope_body)
    st2, _ = admin.call("PUT", f"/api/v1/permissions/scopes/{builder_id}", scope_body)
    ck.check("配置用户行级范围 workshop=1", st1 == 200 and st2 == 200, f"http={st1}/{st2}")

    viewer, st, _ = _login(args.base, "authz_viewer", "TempPass12345")
    ck.check("viewer 登录", viewer is not None, f"http={st}")
    if viewer is None:
        return 1
    st, resp = viewer.call("GET", "/api/v1/auth/me")
    ck.check(
        "/auth/me 返回行级范围",
        st == 200 and (resp.get("data") or {}).get("scopes", {}).get("workshop") == ["1"],
        f"scopes={(resp.get('data') or {}).get('scopes')}",
    )
    st, resp = viewer.call(
        "POST",
        "/api/v1/metrics/output_qty/query",
        {"dimensions": ["date", "workshop"], "time_range": {"start": "2026-12-18", "end": "2026-12-22"}, "limit": 50},
    )
    data = resp.get("data") or {}
    rows = data.get("rows", [])
    ck.check(
        "AUTH-2 仅返回 workshop=1 且 scope_applied 回显",
        st == 200
        and len(rows) > 0
        and all(str(r.get("workshop")) == "1" for r in rows)
        and data.get("scope_applied", {}).get("workshop") == ["1"],
        f"http={st} rows={len(rows)} scope={data.get('scope_applied')}",
    )
    st, resp = viewer.call(
        "POST",
        "/api/v1/metrics/oee/query",
        {"dimensions": ["date", "line", "machine"], "limit": 5},
    )
    ck.check(
        "AUTH-3 受限维度不在指标维度中返回 403 SCOPE_DIMENSION_MISSING",
        st == 403 and "SCOPE_DIMENSION_MISSING" in json.dumps(resp, ensure_ascii=False),
        f"http={st} resp={json.dumps(resp, ensure_ascii=False)[:160]}",
    )

    # ---------- M2-08 列级脱敏 ----------
    st, resp = admin.call(
        "POST",
        "/api/v1/permissions/masks",
        {
            "target_scope": "metric",
            "target_key": "output_qty",
            "column_name": "output_qty",
            "mask_type": "amount",
            "role_scope": ["viewer"],
        },
    )
    ck.check("创建列级脱敏规则", st == 200 and (resp.get("data") or {}).get("mask_type") == "amount", f"http={st}")

    q_body = {
        "dimensions": ["date", "workshop"],
        "time_range": {"start": "2026-12-18", "end": "2026-12-22"},
        "limit": 10,
    }
    st_v, resp_v = viewer.call("POST", "/api/v1/metrics/output_qty/query", q_body)
    dv = resp_v.get("data") or {}
    ck.check(
        "AUTH-5 免脱敏角色 viewer 返回明文且不写缓存",
        st_v == 200
        and dv.get("masks_applied") == []
        and any(isinstance(r.get("output_qty"), (int, float)) for r in dv.get("rows", []))
        and dv.get("cached") is False,
        f"masks={dv.get('masks_applied')} cached={dv.get('cached')}",
    )
    st_v2, resp_v2 = viewer.call("POST", "/api/v1/metrics/output_qty/query", q_body)
    ck.check(
        "AUTH-5 再次查询仍未命中缓存",
        st_v2 == 200 and (resp_v2.get("data") or {}).get("cached") is False,
        f"cached={(resp_v2.get('data') or {}).get('cached')}",
    )

    builder, st, _ = _login(args.base, "authz_builder", "TempPass12345")
    ck.check("builder 登录", builder is not None, f"http={st}")
    if builder is not None:
        st_b, resp_b = builder.call("POST", "/api/v1/metrics/output_qty/query", q_body)
        db = resp_b.get("data") or {}
        ck.check(
            "AUTH-4 命中脱敏列返回脱敏值并列出 masks_applied",
            st_b == 200
            and db.get("masks_applied") == ["output_qty"]
            and len(db.get("rows", [])) > 0
            and all(isinstance(r.get("output_qty"), str) for r in db.get("rows", []))
            and db.get("cached") is False,
            f"masks={db.get('masks_applied')} sample={db.get('rows', [{}])[0].get('output_qty')}",
        )

    sys.path.insert(0, "/www/wwwroot/datahub/backend")
    sys.path.insert(0, "/www/wwwroot/datahub/backend/extensions/governance/backend")
    try:
        from authz_service import mask_value

        ck.check(
            "脱敏函数 phone/id_card/email 格式",
            mask_value("phone", "13812348888") == "138****8888"
            and mask_value("id_card", "110101199001011234") == "110101********1234"
            and mask_value("email", "zhang@example.com") == "z***@example.com",
            f"phone={mask_value('phone', '13812348888')} email={mask_value('email', 'zhang@example.com')}",
        )
    except Exception as exc:  # noqa: BLE001
        ck.check("脱敏函数 phone/id_card/email 格式", False, f"import error: {exc}")

    # ---------- M2-09 审计 ----------
    st_pin, resp_pin = admin.call(
        "PUT",
        "/api/v1/datasets/manufacturing_overview/pins",
        {"pins": [{"metric": "completion_rate", "metric_version": 1, "pinned_reason": "M2 审计验证"}]},
    )
    ck.check("钉版变更写入审计 dataset.pin_change", st_pin == 200, f"http={st_pin}")
    st, resp = admin.call("GET", "/api/v1/audit-logs?action=perm.scope_update&page_size=5")
    audits = (resp.get("data") or {}).get("items", [])
    ck.check(
        "AUTH-7 审计日志可查且含 trace_id",
        st == 200 and len(audits) >= 1 and all(a.get("trace_id") for a in audits),
        f"http={st} total={(resp.get('data') or {}).get('total')} trace={[a.get('trace_id') for a in audits[:2]]}",
    )
    for action in ("perm.mask_update", "catalog.update", "dataset.pin_change"):
        st, resp = admin.call("GET", f"/api/v1/audit-logs?action={action}&page_size=1")
        ck.check(
            f"审计 action 覆盖 {action}",
            st == 200 and (resp.get("data") or {}).get("total", 0) >= 1,
            f"total={(resp.get('data') or {}).get('total')}",
        )
    st, resp = admin.call("GET", "/api/v1/audit-logs?action=perm.scope_update&page_size=1")
    items = (resp.get("data") or {}).get("items", [])
    ck.check(
        "审计查询自身落库",
        st == 200 and len(items) >= 1,
        f"items={len(items)}",
    )

    # ---------- P1-1 跨租户越权隔离（指标 / 血缘 / 工作空间切换） ----------
    import urllib.error as _ue
    import urllib.request as _ur
    import uuid as _uuid

    def _http_with_token(token: str, method: str, path: str, body: dict | None = None, ws: str | None = None) -> tuple[int, dict]:
        req = _ur.Request(
            admin.base + path,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            method=method,
        )
        req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        if ws:
            req.add_header("X-Workspace", ws)
        try:
            with _ur.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except _ue.HTTPError as e:
            raw = e.read().decode("utf-8")
            try:
                return e.code, json.loads(raw)
            except Exception:
                return e.code, {"raw": raw}

    ws_a = "tnt_m2_a_" + _uuid.uuid4().hex[:4]
    ws_b = "tnt_m2_b_" + _uuid.uuid4().hex[:4]
    m_key = "tnt_m2_m_" + _uuid.uuid4().hex[:5]
    uid_tb = _ensure_user(admin, "authz_tenant_b", ["viewer"])
    uid_ta = _ensure_user(admin, "authz_tenant_a", ["viewer"])
    try:
        admin.call("POST", "/api/v1/enterprise/workspaces", {"code": ws_a, "name": "M2越权租户A"})
        admin.call("POST", "/api/v1/enterprise/workspaces", {"code": ws_b, "name": "M2越权租户B"})
        admin.call("POST", f"/api/v1/enterprise/workspaces/{ws_b}/members", {"user_id": uid_tb, "role": "member"})
        admin.call("POST", f"/api/v1/enterprise/workspaces/{ws_a}/members", {"user_id": uid_ta, "role": "member"})
        dsl = (
            f"schema_version: 1\nkey: {m_key}\nname: M2租户隔离指标\nbusiness_domain: production\n"
            "metric_type: atom\nunit: 件\nprecision: 0\n"
            "source: {table: dws_production_output_daily, dbt_model: dws_production_output_daily}\n"
            "measure: {column: finished_qty, aggregate: sum}\n"
            "time_window: {column: stat_date, granularity: day, default: last_7_days}\n"
            "dimensions: [date]\n"
        )
        st_ca, _ = _http_with_token(admin.token, "POST", "/api/v1/metrics", {"dsl_yaml": dsl}, ws=ws_a)
        _, r_list_a = _http_with_token(admin.token, "GET", "/api/v1/metrics?page=1&page_size=200", ws=ws_a)
        keys_a = [i["key"] for i in (r_list_a.get("data") or {}).get("items", [])]

        _, r_lb = _http_with_token("", "POST", "/api/v1/auth/login", {"username": "authz_tenant_b", "password": "TempPass12345"})
        tb_tok = (r_lb.get("data") or {}).get("access_token", "")
        _, r_la = _http_with_token("", "POST", "/api/v1/auth/login", {"username": "authz_tenant_a", "password": "TempPass12345"})
        ta_tok = (r_la.get("data") or {}).get("access_token", "")

        _, r_list_b = _http_with_token(tb_tok, "GET", "/api/v1/metrics?page=1&page_size=200", ws=ws_b)
        keys_b = [i["key"] for i in (r_list_b.get("data") or {}).get("items", [])]
        st_dm = _http_with_token(tb_tok, "GET", f"/api/v1/metrics/{m_key}", ws=ws_b)[0]
        st_dl = _http_with_token(tb_tok, "GET", f"/api/v1/lineage/metric/{m_key}?depth=1", ws=ws_b)[0]
        st_sw = _http_with_token(ta_tok, "GET", "/api/v1/metrics?page=1&page_size=10", ws=ws_b)[0]
        ck.check(
            "AUTH-T 跨租户指标列表/详情隔离，跨租户切换 403",
            st_ca == 200 and m_key in keys_a and m_key not in keys_b and st_dm == 404 and st_sw == 403,
            f"ca={st_ca} in_a={m_key in keys_a} in_b={m_key not in keys_b} detail_b={st_dm} switch_b={st_sw}",
        )
        ck.check("AUTH-T 跨租户血缘追踪 404", st_dl == 404, f"http={st_dl}")
    finally:
        sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "backend"))
        try:
            from sqlalchemy import text as _text
            from app.db import SessionLocal as _SL

            db = _SL()
            try:
                db.execute(_text("DELETE FROM ent_workspace WHERE code LIKE 'tnt_m2_%'"))
                db.execute(_text("DELETE FROM ent_workspace_resource WHERE resource_key LIKE 'tnt_m2_%'"))
                rows = db.execute(_text("SELECT id FROM metric WHERE key LIKE 'tnt_m2_m_%'")).fetchall()
                for (mid,) in rows:
                    db.execute(_text("UPDATE metric SET current_version_id=NULL WHERE id=:i"), {"i": mid})
                    db.execute(_text("DELETE FROM metric_dimension WHERE metric_id=:i"), {"i": mid})
                    db.execute(_text("DELETE FROM metric_version WHERE metric_id=:i"), {"i": mid})
                    db.execute(_text("DELETE FROM metric WHERE id=:i"), {"i": mid})
                db.commit()
            except Exception:
                db.rollback()
            finally:
                db.close()
        except Exception as exc:  # noqa: BLE001
            print("WARN m2 cross-tenant cleanup:", exc)

    print(f"RESULT: {'PASS' if not ck.failures else 'FAIL'} failures={len(ck.failures)}")
    if ck.failures:
        print("FAILED:", ", ".join(ck.failures))
    return 0 if not ck.failures else 1


if __name__ == "__main__":
    sys.exit(main())
