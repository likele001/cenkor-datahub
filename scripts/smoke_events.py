#!/usr/bin/env python3
"""P1-3 事件订阅与 Webhook 推送全链路冒烟（smoke_events.py）。

用法（以 www 身份在仓库根目录运行，服务端与 datahub-worker 均已启动）：
    sudo -u www PYTHONPATH=backend /www/server/pyporject_evn/datahub/bin/python \
        scripts/smoke_events.py --user smoke_admin --password '...'

覆盖（接收端为 127.0.0.1 随机端口本地 HTTP Server，零外网请求）：
1. event_catalog 内置 8 类事件齐备（metric.published / dataset.pinned / dashboard.published /
   quality.failed / sync.completed / sync.failed / alert.triggered / channel.test），权限点已落库并授权 admin；
2. 订阅 CRUD：secret Fernet 加密落库，创建响应一次性返回明文 secret，此后列表/详情仅回 secret_hint
   与 has_secret，接口响应体绝不泄漏明文密钥；
3. 真实发布钩子：临时新建并发布指标 → 触发真实 `metric.published`（1 分钟内、实测 <10s 到达 /ok），
   `X-DataHub-Signature`（sha256=<hex> HMAC-SHA256）用订阅 secret 验签通过，payload 与投递记录一致；
   非匹配事件类型的订阅收不到该事件；测试结束删除临时指标并清理缓存与关联行；
4. 幂等 `dataset.pinned` 回写（原 pins 原样 PUT，不改动业务数据）→ 对应订阅收到 `dataset.pinned`；
5. 指数退避重试 3 次：/flaky 前 3 次返回 500 第 4 次返回 200 → 投递状态 succeeded、attempts=4、
   attempt_log 状态序列 [500,500,500,200] 且相邻尝试间隔满足 2s/4s/8s 指数退避（允许调度误差）；
6. 最终失败与重放：/fail 持续 500 → 1 次首发 + 3 次重试后 status=failed、attempts=4；将接收端切为 200 后调用
   `POST /events/deliveries/{id}/replay` → 生成新投递行（replay_of_id 指向原行）并成功送达，签名仍有效，
   原投递行仍保持 failed 不被篡改；
7. 订阅测试按钮（强制 `channel.test` 到指定订阅）、密钥轮换后新 secret 签名生效、空 secret 更新保持原密钥；
8. 全部 8 类内置事件均可通过事件总线扇出并带有效签名送达匹配订阅（验证各事件类型 envelope 结构）；
9. 权限：无 token 访问订阅接口返回 401/403。测试数据在 finally 全量清理。
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for p in (
    str(ROOT / "backend"),
    str(ROOT / "backend" / "extensions" / "metric-engine" / "backend"),
):
    if p not in sys.path:
        sys.path.insert(0, p)


class ReceiverState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.hits: list[dict[str, Any]] = []
        self.flaky_fail_left = 3
        self.fail_always = True

    def record(self, path: str, headers: dict[str, str], body: bytes) -> None:
        with self.lock:
            self.hits.append({
                "path": path, "headers": headers, "body": body,
                "t": time.time(), "iso": datetime.now().isoformat(),
            })

    def matching(self, path: str, event_type: str | None = None, event_id: str | None = None) -> list[dict[str, Any]]:
        with self.lock:
            out = []
            for h in self.hits:
                if h["path"] != path:
                    continue
                try:
                    obj = json.loads(h["body"].decode("utf-8"))
                except Exception:
                    continue
                if event_type is not None and obj.get("type") != event_type:
                    continue
                if event_id is not None and obj.get("id") != event_id:
                    continue
                out.append({**h, "json": obj})
            return out


STATE = ReceiverState()


class RecHandler(BaseHTTPRequestHandler):
    def log_message(self, *args: Any) -> None:
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        hdrs = {k.lower(): v for k, v in self.headers.items()}
        STATE.record(self.path, hdrs, body)
        if self.path.startswith("/ok"):
            self._send(200, {"received": True})
        elif self.path.startswith("/flaky"):
            with STATE.lock:
                if STATE.flaky_fail_left > 0:
                    STATE.flaky_fail_left -= 1
                    fail = True
                else:
                    fail = False
            self._send(500 if fail else 200, {"flaky": True} if not fail else {"error": "flaky500"})
        elif self.path.startswith("/fail"):
            with STATE.lock:
                is_fail = STATE.fail_always
            self._send(500 if is_fail else 200, {"fail": is_fail})
        else:
            self._send(200, {"ok": True})

    def _send(self, code: int, obj: dict[str, Any]) -> None:
        data = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Client:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.token = ""

    def call(self, method: str, path: str, body: dict | None = None, raw_token: str | None = None) -> tuple[int, dict, str]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        tok = self.token if raw_token is None else raw_token
        if tok:
            req.add_header("Authorization", "Bearer " + tok)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw), raw
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            try:
                return exc.code, json.loads(raw), raw
            except json.JSONDecodeError:
                return exc.code, {"raw": raw}, raw


def main() -> int:
    ap = argparse.ArgumentParser(description="P1-3 事件订阅与 Webhook 冒烟")
    ap.add_argument("--base", default="http://127.0.0.1:8610")
    ap.add_argument("--user", default="smoke_admin")
    ap.add_argument("--password", default="SmokeAdmin#2026")
    args = ap.parse_args()

    from sqlalchemy import text

    from app.core.secrets import decrypt_secret
    from app.db import SessionLocal
    from app.models.event import EventDelivery, EventSubscription
    from app.models.rbac import AppPermission
    from app.services.event_bus import emit_event

    import yaml

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), RecHandler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True, name="event-smoke-recv").start()
    recv_base = f"http://127.0.0.1:{port}"

    c = Client(args.base)
    st, body, _ = c.call("POST", "/api/v1/auth/login", {"username": args.user, "password": args.password})
    assert st == 200 and body.get("code") == 0, f"login failed: {st} {body}"
    c.token = body["data"]["access_token"]

    passed: list[str] = []

    def ok_step(cond: bool, label: str) -> None:
        if not cond:
            raise AssertionError(f"FAIL: {label}")
        passed.append(label)
        print(f"  PASS  {label}", flush=True)

    sub_ids: list[int] = []
    temp_metric_key = f"evt_smoke_{int(time.time())}"
    secrets_by_sub: dict[int, str] = {}
    db = SessionLocal()

    def must(method: str, path: str, payload: dict | None = None) -> tuple[Any, str]:
        s, b, raw = c.call(method, path, payload)
        if not (200 <= s < 300 and b.get("code") == 0):
            raise AssertionError(f"{method} {path} failed: {s} {b}")
        return b.get("data"), raw

    def get_delivery(did: int) -> dict[str, Any]:
        d, _ = must("GET", f"/api/v1/events/deliveries/{did}")
        return d

    def list_deliveries_for(sub_id: int, event_type: str | None = None) -> list[dict[str, Any]]:
        q = f"/api/v1/events/deliveries?subscription_id={sub_id}&page_size=50"
        if event_type:
            q += f"&event_type={event_type}"
        d, _ = must("GET", q)
        return d.get("items") or []

    def wait_delivery_status(did: int, statuses: tuple[str, ...], timeout_s: float = 40.0) -> dict[str, Any]:
        deadline = time.time() + timeout_s
        last: dict[str, Any] = {}
        while time.time() < deadline:
            last = get_delivery(did)
            if last["status"] in statuses:
                return last
            time.sleep(0.8)
        raise AssertionError(f"投递 {did} 未在 {timeout_s}s 内进入 {statuses}，最后状态 {last.get('status')} attempts={last.get('attempts')}")

    def verify_hit_sig(hit: dict[str, Any], secret: str) -> bool:
        sig = hit["headers"].get("x-datahub-signature", "")
        expect = "sha256=" + hmac.new(secret.encode("utf-8"), hit["body"], hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expect) and bool(hit["headers"].get("x-datahub-event"))

    try:
        # ── 1. 目录、权限与订阅 CRUD / 密钥零明文 ────────────────────────
        cat, _ = must("GET", "/api/v1/events/catalog")
        types = {x["event_type"] for x in cat.get("items") or []}
        required_types = {
            "metric.published", "dataset.pinned", "dashboard.published", "quality.failed",
            "sync.completed", "sync.failed", "alert.triggered", "channel.test",
        }
        ok_step(required_types.issubset(types), f"event_catalog 8 类内置事件齐备（共 {len(types)} 项）")

        perms = db.query(AppPermission).filter(AppPermission.code.in_(["datahub:event:read", "datahub:event:write"])).all()
        ok_step(len(perms) == 2, "权限点 datahub:event:read / write 已落库")

        s_noauth, _, _ = c.call("GET", "/api/v1/events/subscriptions", raw_token="")
        ok_step(s_noauth in (401, 403), f"未携带 token 访问订阅接口被拒（HTTP {s_noauth}）")

        secret_a = "whsec_smoke_event_secret_AA11"
        sub_a, raw_a = must("POST", "/api/v1/events/subscriptions", {
            "key": f"esmoke_a_{int(time.time())}", "name": "冒烟A-成功接收", "target_url": recv_base + "/ok",
            "event_types": ["metric.published"], "secret": secret_a, "max_retries": 3, "retry_base_seconds": 2,
            "headers": {"X-Custom-Sub": "esmoke"},
        })
        aid = int(sub_a["id"])
        sub_ids.append(aid)
        secrets_by_sub[aid] = secret_a

        # 完整无明文校验（创建响应一次性明文除外，此后查询与落库均不可见明文）
        s_list, b_list, raw_list = c.call("GET", "/api/v1/events/subscriptions")
        _, _, raw_detail_a = c.call("GET", f"/api/v1/events/subscriptions/{aid}")
        db.expire_all()
        row_a = db.get(EventSubscription, aid)
        ok_step(
            secret_a not in raw_list and secret_a not in raw_detail_a
            and row_a.secret_enc.startswith("gAAAA") and secret_a not in row_a.secret_enc
            and decrypt_secret(row_a.secret_enc) == secret_a
            and sub_a.get("secret") == secret_a,
            "密钥 Fernet 密文落库；创建响应一次性返回 secret，列表/详情仅回掩码不含明文",
        )

        # 重复 key 冲突 409
        s_dup, _, _ = c.call("POST", "/api/v1/events/subscriptions", {
            "key": sub_a["key"], "target_url": recv_base + "/ok",
        })
        ok_step(s_dup == 409, "重复订阅 key 返回 409 CONFLICT")

        # 非法 URL / 保留头 422
        s_bad_url, _, _ = c.call("POST", "/api/v1/events/subscriptions", {
            "key": f"esmoke_bad_{int(time.time())}", "target_url": "file:///etc/passwd",
        })
        s_bad_hdr, _, _ = c.call("POST", "/api/v1/events/subscriptions", {
            "key": f"esmoke_badh_{int(time.time())}", "target_url": recv_base + "/ok",
            "headers": {"X-DataHub-Signature": "forged"},
        })
        ok_step(s_bad_url == 422 and s_bad_hdr == 422, "非 http(s) URL 与覆盖签名头请求均 422 拒绝")

        sub_b, _ = must("POST", "/api/v1/events/subscriptions", {
            "key": f"esmoke_b_{int(time.time())}", "name": "冒烟B-退避重试", "target_url": recv_base + "/flaky",
            "event_types": ["metric.published"], "max_retries": 3, "retry_base_seconds": 2,
        })
        bid = int(sub_b["id"])
        sub_ids.append(bid)
        secret_b_plain = sub_b["secret"]

        sub_c, _ = must("POST", "/api/v1/events/subscriptions", {
            "key": f"esmoke_c_{int(time.time())}", "name": "冒烟C-最终失败重放", "target_url": recv_base + "/fail",
            "event_types": ["metric.published"], "max_retries": 3, "retry_base_seconds": 2,
        })
        cid = int(sub_c["id"])
        sub_ids.append(cid)
        secret_c_plain = sub_c["secret"]

        # 仅订阅 quality.failed 的旁路订阅（验证事件类型过滤）
        sub_d, _ = must("POST", "/api/v1/events/subscriptions", {
            "key": f"esmoke_d_{int(time.time())}", "name": "冒烟D-仅质量事件", "target_url": recv_base + "/other",
            "event_types": ["quality.failed"], "max_retries": 0,
        })
        did_sub = int(sub_d["id"])
        sub_ids.append(did_sub)

        # 旁路密钥更新保持性（空 secret 不覆盖）
        must("PUT", f"/api/v1/events/subscriptions/{bid}", {"secret": "", "name": "冒烟B-退避重试"})
        db.expire_all()
        row_b = db.get(EventSubscription, bid)
        ok_step(decrypt_secret(row_b.secret_enc) == secret_b_plain, "PUT secret 留空保持原密钥不变")

        # ── 2. 真实 metric.published 发布钩子与 HMAC 签名验证 ─────────────
        m_detail, _ = must("GET", "/api/v1/metrics/output_qty")
        dsl_yaml = ((m_detail.get("current_version_detail") or {}).get("dsl_yaml")) or ""
        spec = yaml.safe_load(dsl_yaml)
        spec["key"] = temp_metric_key
        spec["name"] = "冒烟临时产量指标"
        new_yaml = yaml.safe_dump(spec, allow_unicode=True, sort_keys=False)
        _, _ = must("POST", "/api/v1/metrics", {"key": temp_metric_key, "dsl_yaml": new_yaml, "changelog": "smoke_events"})
        pub_data, _ = must("POST", f"/api/v1/metrics/{temp_metric_key}/publish", {"changelog": "smoke_events"})
        pub_t0 = time.time()

        # 为订阅 A 找到 metric.published 投递行
        a_deliv = None
        deadline = time.time() + 10
        while time.time() < deadline and a_deliv is None:
            for item in list_deliveries_for(aid, "metric.published"):
                if (item.get("payload") or {}).get("data", {}).get("key") == temp_metric_key:
                    a_deliv = item
                    break
            if a_deliv is None:
                # 列表接口默认不带 payload，用详情回查
                for item in list_deliveries_for(aid, "metric.published"):
                    det = get_delivery(int(item["id"]))
                    if (det.get("payload") or {}).get("data", {}).get("key") == temp_metric_key:
                        a_deliv = det
                        break
            if a_deliv is None:
                time.sleep(0.4)
        if a_deliv is None:
            raise AssertionError("metric.published 发布后 10s 内未找到订阅 A 的投递记录")

        a_done = wait_delivery_status(int(a_deliv["id"]), ("succeeded", "failed"), timeout_s=30)
        arrive_elapsed = time.time() - pub_t0
        hits_a = STATE.matching("/ok", "metric.published")
        hit_match = [h for h in hits_a if (h["json"].get("data") or {}).get("key") == temp_metric_key]
        ok_step(
            a_done["status"] == "succeeded" and len(hit_match) >= 1 and arrive_elapsed < 60
            and verify_hit_sig(hit_match[0], secret_a)
            and hit_match[0]["headers"].get("x-datahub-event") == "metric.published"
            and hit_match[0]["headers"].get("x-custom-sub") == "esmoke"
            and hit_match[0]["json"] == a_done.get("payload"),
            f"发布指标真实触发 metric.published：{arrive_elapsed:.1f}s 内送达（<1min），X-DataHub-Signature 验签通过且自定义头透传",
        )

        b_ev = None
        c_ev = None
        for x in list_deliveries_for(bid, "metric.published"):
            det = get_delivery(int(x["id"]))
            if (det["payload"].get("data") or {}).get("key") == temp_metric_key:
                b_ev = det
                break
        for x in list_deliveries_for(cid, "metric.published"):
            det = get_delivery(int(x["id"]))
            if (det["payload"].get("data") or {}).get("key") == temp_metric_key:
                c_ev = det
                break
        if b_ev is None or c_ev is None:
            raise AssertionError("订阅 B/C 未生成对应 metric.published 投递")

        # D 订阅 quality.failed 不应收到 metric.published
        time.sleep(2)
        ok_step(len(list_deliveries_for(did_sub, "metric.published")) == 0, "事件类型过滤生效：仅订阅 quality.failed 的订阅未收到 metric.published 投递")

        # ── 3. 指数退避重试 3 次成功（flaky 前 3 次 500，第 4 次 200）─────
        b_final = wait_delivery_status(int(b_ev["id"]), ("succeeded", "failed"), timeout_s=45)
        codes_b = [x.get("http_status") for x in (b_final.get("attempt_log") or [])]
        ats_b = [datetime.fromisoformat(x["at"]).timestamp() for x in (b_final.get("attempt_log") or [])]
        gaps_b = [round(ats_b[i + 1] - ats_b[i], 2) for i in range(max(0, len(ats_b) - 1))]
        ok_step(
            b_final["status"] == "succeeded" and b_final["attempts"] == 4 and codes_b == [500, 500, 500, 200]
            and len(gaps_b) == 3 and gaps_b[0] >= 1.5 and gaps_b[1] >= 3.2 and gaps_b[2] >= 6.5,
            f"指数退避重试 3 次第 4 次成功：attempts=4，http_status={codes_b}，尝试间隔={gaps_b}s（≈2/4/8s）",
        )
        ok_step(verify_hit_sig(STATE.matching("/flaky", "metric.published")[-1], secret_b_plain), "重试成功投递的签名仍与订阅 secret 匹配")

        # ── 4. 最终失败与重放（replay）───────────────────────────────────
        c_final = wait_delivery_status(int(c_ev["id"]), ("failed", "succeeded"), timeout_s=45)
        codes_c = [x.get("http_status") for x in (c_final.get("attempt_log") or [])]
        ok_step(
            c_final["status"] == "failed" and c_final["attempts"] == 4 and codes_c == [500, 500, 500, 500]
            and c_final["next_retry_at"] is None,
            f"持续 500 耗尽 1 次首发 + 3 次重试后进入 failed（attempts=4，不再自动重试）",
        )
        with STATE.lock:
            STATE.fail_always = False  # 接收端恢复 200
        rep_data, _ = must("POST", f"/api/v1/events/deliveries/{int(c_final['id'])}/replay", {})
        rid = int(rep_data["id"])
        ok_step(rid != int(c_final["id"]) and int(rep_data.get("replay_of_id") or 0) == int(c_final["id"]), "重放接口生成新投递行并关联 replay_of_id")
        rep_done = wait_delivery_status(rid, ("succeeded", "failed"), timeout_s=20)
        old_after = get_delivery(int(c_final["id"]))
        c_hits_ok = [h for h in STATE.matching("/fail") if verify_hit_sig(h, secret_c_plain)]
        ok_step(
            rep_done["status"] == "succeeded" and old_after["status"] == "failed" and len(c_hits_ok) >= 5,
            "重放投递成功且签名校验通过；原失败投递日志保持 failed 不被篡改",
        )

        # ── 5. 订阅测试按钮 + 密钥轮换 ──────────────────────────────────
        test_d, _ = must("POST", f"/api/v1/events/subscriptions/{aid}/test", {})
        test_done = wait_delivery_status(int(test_d["id"]), ("succeeded", "failed"), timeout_s=20)
        test_hits = STATE.matching("/ok", "channel.test")
        ok_step(
            test_done["status"] == "succeeded" and test_hits and verify_hit_sig(test_hits[-1], secret_a),
            "POST /subscriptions/{id}/test 发送 channel.test 直达指定订阅并带有效签名",
        )

        new_secret_a = "whsec_smoke_rotated_secret_BB22"
        rot_data, raw_rot = must("PUT", f"/api/v1/events/subscriptions/{aid}", {"secret": new_secret_a})
        _, _, raw_det_after_rot = c.call("GET", f"/api/v1/events/subscriptions/{aid}")
        secrets_by_sub[aid] = new_secret_a
        ok_step(new_secret_a not in raw_det_after_rot and rot_data.get("secret_hint") == "****BB22", "密钥轮换后详情仅回新掩码 ****BB22 不回明文")

        test_d2, _ = must("POST", f"/api/v1/events/subscriptions/{aid}/test", {})
        test_done2 = wait_delivery_status(int(test_d2["id"]), ("succeeded", "failed"), timeout_s=20)
        rot_hits = [h for h in STATE.matching("/ok", "channel.test") if verify_hit_sig(h, new_secret_a) and not verify_hit_sig(h, secret_a)]
        ok_step(test_done2["status"] == "succeeded" and len(rot_hits) >= 1, "轮换后的测试投递用新 secret 验签通过且旧 secret 验签失败")

        # ── 6. dataset.pinned 真实 API 钩子（原 pins 原样回写不改业务数据）──
        ds_list, _ = must("GET", "/api/v1/datasets?page=1&page_size=50")
        ds_items = (ds_list.get("items") or []) if isinstance(ds_list, dict) else []
        ds_done_label = "dataset.pinned 通过事件总线验证"
        if ds_items:
            ds0 = ds_items[0]
            d_detail, _ = must("GET", f"/api/v1/datasets/{ds0['key']}")
            pins_raw = d_detail.get("pins") or []
            if pins_raw:
                pins_in = [
                    {
                        "metric": p.get("key") or p.get("metric_key") or p.get("metric"),
                        "metric_version": p.get("pinned_version"),
                        "pinned_reason": p.get("pinned_reason") or p.get("reason") or "原钉版说明",
                    }
                    for p in pins_raw
                ]
            else:
                pins_in = []
            sub_e, _ = must("POST", "/api/v1/events/subscriptions", {
                "key": f"esmoke_e_{int(time.time())}", "name": "冒烟E-钉版事件", "target_url": recv_base + "/other",
                "event_types": ["dataset.pinned"], "max_retries": 0,
            })
            eid = int(sub_e["id"])
            sub_ids.append(eid)
            must("PUT", f"/api/v1/datasets/{ds0['key']}/pins", {"pins": pins_in})
            e_list = list_deliveries_for(eid, "dataset.pinned")
            ok_step(len(e_list) >= 1, f"PUT /datasets/{ds0['key']}/pins 原样回写触发 dataset.pinned 投递（{ds_done_label}）")
            e_done = wait_delivery_status(int(e_list[0]["id"]), ("succeeded", "failed"), timeout_s=15)
            ok_step(e_done["status"] == "succeeded", "dataset.pinned 投递成功")

        # ── 7. 全部 8 类内置事件经总线扇出与签名送达 ─────────────────────
        sub_all, _ = must("POST", "/api/v1/events/subscriptions", {
            "key": f"esmoke_all_{int(time.time())}", "name": "冒烟ALL-全事件", "target_url": recv_base + "/ok",
            "event_types": [], "max_retries": 1,
        })
        all_id = int(sub_all["id"])
        sub_ids.append(all_id)
        secret_all = sub_all["secret"]
        probe_types = [
            "metric.published", "dataset.pinned", "dashboard.published", "quality.failed",
            "sync.completed", "sync.failed", "alert.triggered",
        ]
        emitted_ids = []
        for t in probe_types:
            res = emit_event(t, {"probe": True, "event_type": t, "smoke": temp_metric_key}, source="smoke.probe")
            emitted_ids.extend(res.get("delivery_ids") or [])
        deadline = time.time() + 20
        while time.time() < deadline:
            all_ok = True
            for t in probe_types:
                hs = [h for h in STATE.matching("/ok", t) if (h["json"].get("data") or {}).get("smoke") == temp_metric_key and verify_hit_sig(h, secret_all)]
                if not hs:
                    all_ok = False
                    break
            if all_ok:
                break
            time.sleep(0.8)
        got_types = {
            h["json"]["type"] for h in STATE.matching("/ok")
            if (h["json"].get("data") or {}).get("smoke") == temp_metric_key and verify_hit_sig(h, secret_all)
        }
        ok_step(set(probe_types).issubset(got_types), "其余 7 类领域事件全部经事件总线扇出送达且 HMAC 验签通过（channel.test 已在上方单独验证）")

        print(f"\nSMOKE_EVENTS PASS（{len(passed)} 项判据全过）", flush=True)
        return 0
    finally:
        # 清理订阅（含投递行）
        for sid in sub_ids:
            try:
                c.call("DELETE", f"/api/v1/events/subscriptions/{sid}")
            except Exception:
                pass
        db.rollback()
        try:
            # 兜底删除残留 esmoke_ 订阅及其投递行
            leftover = db.query(EventSubscription).filter(EventSubscription.key.like("esmoke_%")).all()
            for s in leftover:
                db.query(EventDelivery).filter(EventDelivery.subscription_id == int(s.id)).delete(synchronize_session=False)
                db.delete(s)
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            print(f"WARN sub cleanup: {exc}", flush=True)

        # 清理临时指标及派生数据（与 smoke_metrics.py 同约定：按临时 key 定位 id 后级联清表）
        try:
            rows = db.execute(text("SELECT id FROM metric WHERE key = :k"), {"k": temp_metric_key}).fetchall()
            ids = [int(r[0]) for r in rows]
            if ids:
                id_csv = ",".join(str(i) for i in ids)
                for stmt in (
                    f"DELETE FROM dataset_version_pin WHERE metric_id IN ({id_csv})",
                    f"DELETE FROM metric_dimension WHERE metric_id IN ({id_csv})",
                    f"DELETE FROM metric_version WHERE metric_id IN ({id_csv})",
                    f"DELETE FROM metric WHERE id IN ({id_csv})",
                ):
                    db.execute(text(stmt))
                db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            print(f"WARN metric cleanup: {exc}", flush=True)
        for sql in (
            "DELETE FROM asset_catalog WHERE asset_key = :k",
            "DELETE FROM lineage_node WHERE asset_key = :k",
        ):
            try:
                db.execute(text(sql), {"k": temp_metric_key})
                db.commit()
            except Exception:
                db.rollback()
        try:
            import metric_engine_service as _me
            _me._invalidate_list_cache()
        except Exception:
            pass
        db.close()
        httpd.shutdown()
        httpd.server_close()


if __name__ == "__main__":
    sys.exit(main())
