"""M2-04 / M2-05 冒烟：质量规则引擎 + 10 条预置规则 + 告警。"""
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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8610")
    parser.add_argument("--user", default="admin")
    parser.add_argument("--password", default="TempAdmin12345")
    args = parser.parse_args()
    c = Client(args.base)
    ck = Checker()
    st, resp = c.call("POST", "/api/v1/auth/login", {"username": args.user, "password": args.password})
    ck.check("login", st == 200, f"http={st}")
    if st != 200:
        return 1
    c.token = resp["data"]["access_token"]

    st, resp = c.call("GET", "/api/v1/quality/rules")
    rules = (resp.get("data") or {}).get("items", [])
    preset = [r for r in rules if r["key"].startswith("q_")]
    ck.check("10 条预置规则", st == 200 and len([r for r in rules if r["key"] in {
        "q_wo_order_no_notnull", "q_wo_unique", "q_wo_qty_positive", "q_wo_status_enum",
        "q_qty_le_plan", "q_oee_range", "q_inspect_denominator",
        "q_quality_defect_nonnegative", "q_output_volatility", "q_ods_freshness",
    }]) == 10, f"total={len(rules)} preset={len(preset)}")

    preset_keys = [
        "q_wo_order_no_notnull", "q_wo_unique", "q_wo_qty_positive", "q_wo_status_enum",
        "q_qty_le_plan", "q_oee_range", "q_inspect_denominator",
        "q_quality_defect_nonnegative", "q_output_volatility", "q_ods_freshness",
    ]
    statuses = {}
    for key in preset_keys:
        st, resp = c.call("POST", f"/api/v1/quality/rules/{key}/run")
        data = resp.get("data") or {}
        statuses[key] = (st, data.get("status"), data.get("checked_rows"), data.get("failed_rows"), data.get("message", "")[:60])
        if key != "q_ods_freshness":
            ck.check(
                f"预置规则执行 {key}",
                st == 200 and data.get("status") in ("pass", "fail") and data.get("status") != "error",
                f"status={data.get('status')} checked={data.get('checked_rows')} failed={data.get('failed_rows')}",
            )
    error_rules_pass = all(statuses[k][1] == "pass" for k in preset_keys[:3] + ["q_oee_range", "q_inspect_denominator", "q_quality_defect_nonnegative"])
    ck.check("预置 error 规则在干净数据上全部通过", error_rules_pass, str({k: v[1] for k, v in statuses.items()}))

    # 越界数据模拟：临时规则必然失败
    temp_key = "q_smoke_out_of_range"
    st, resp = c.call("PUT", f"/api/v1/quality/rules/{temp_key}", {"enabled": False})
    if st == 404:
        st, resp = c.call(
            "POST",
            "/api/v1/quality/rules",
            {
                "key": temp_key,
                "name": "冒烟越界规则",
                "target_table": "datahub_dws.dws_production_output_daily",
                "target_column": "finished_qty",
                "rule_type": "range",
                "expression": '{"min": 999999999}',
                "severity": "error",
                "enabled": True,
            },
        )
        ck.check("创建临时越界规则", st == 200, f"http={st}")
    else:
        c.call("PUT", f"/api/v1/quality/rules/{temp_key}", {"enabled": True})

    st, resp = c.call("POST", f"/api/v1/quality/rules/{temp_key}/run")
    data = resp.get("data") or {}
    alert = data.get("alert") or {}
    ck.check(
        "越界规则返回 fail 且带样本",
        st == 200 and data.get("status") == "fail" and data.get("failed_rows", 0) > 0 and len(data.get("sample_json", [])) > 0,
        f"status={data.get('status')} failed={data.get('failed_rows')} sample={len(data.get('sample_json', []))}",
    )
    ck.check(
        "失败触发告警分发记录",
        isinstance(alert.get("channels"), list) and "summary" in alert,
        f"alert={alert}",
    )

    st, resp = c.call("GET", f"/api/v1/quality/runs?rule={temp_key}&status=fail")
    runs = (resp.get("data") or {}).get("items", [])
    ck.check("质量结果历史可查", st == 200 and len(runs) >= 1, f"runs={len(runs)}")

    # 校验错误
    st, resp = c.call(
        "POST",
        "/api/v1/quality/rules",
        {"key": "q_bad_type", "target_table": "datahub_dws.dws_production_output_daily", "rule_type": "bad"},
    )
    ck.check("非法 rule_type 返回 422", st == 422, f"http={st}")
    st, resp = c.call("PUT", f"/api/v1/quality/rules/{temp_key}", {"enabled": False})
    ck.check("停用临时规则", st == 200 and (resp.get("data") or {}).get("enabled") is False, f"http={st}")

    # 扩展路由
    st, resp = c.call("GET", "/api/extensions/governance/quality/rules")
    ck.check("扩展路由质量规则", st == 200 and (resp.get("data") or {}).get("total", 0) >= 10, f"http={st}")

    print(f"RESULT: {'PASS' if not ck.failures else 'FAIL'} failures={len(ck.failures)}")
    if ck.failures:
        print("FAILED:", ", ".join(ck.failures))
    return 0 if not ck.failures else 1


if __name__ == "__main__":
    sys.exit(main())
