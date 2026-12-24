#!/usr/bin/env python3
"""P1-7 AI 模型模块全链路冒烟（smoke_ai_models.py）。

用法（以 www 身份运行）：
    sudo -u www PYTHONPATH=backend /www/server/pyporject_evn/datahub/bin/python \
        scripts/smoke_ai_models.py --user smoke_admin --password '...'

覆盖（全部对本地内存 mock 网关，绝不调用真实外网模型）：
1. 网关/模型/路由/能力/配额/价目 CRUD 与权限点；
2. 4+1 级解析链（显式 model_code / scene priority / capability / is_default / env 兜底 / 全空报错）
   与 model_code 改绑 model_id 业务零改动；
3. 密钥 Fernet 落库、api_key_hint=****xxxx、接口与 repr 零明文、服务器日志无明文 key；
4. 参数白名单裁剪（temperature=500→2.0、dimensions=4096→2000、结构化强制 thinking=false）；
5. 主模型 5xx 自动故障转移到同能力备用模型 + 探活失败降级与连续失败告警审计；
6. 用量归属 (scope, scope_key, model_code) + block 超配额 429 与 over_quota 流水 + warn 放行打标；
7. 成本归因按真实命中 model_id 计价（别名不建价目、别名价目不生效）与手算一致、0 价强制备注；
8. AI_PROVIDER=rule 下 HTTP 调用 /chat /test /probe 503/离线且 mock 收包数为 0（零外网请求）；
9. seed_ai_models.py 幂等且不覆盖已有密钥。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = str(ROOT / "backend")
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

GW_A = "aim-smoke-gw-a"
GW_B = "aim-smoke-gw-b"
GW_SEED = "aim-smoke-seed-gw"
FAKE_KEY_A = "sk-aimsmoke-FAKE-KEY-AAA-9f8e7d6c"
FAKE_KEY_B = "sk-aimsmoke-FAKE-KEY-BBB-1a2b3c4d"
PRICE_IDS = ["aim-real-price-model", "aim-smoke-cost", "aim-free-test"]


class MockState:
    def __init__(self) -> None:
        self.hits: list[dict[str, Any]] = []
        self.lock = threading.Lock()

    def count_model(self, model_id: str) -> int:
        with self.lock:
            return sum(1 for h in self.hits if h.get("model") == model_id)


STATE = MockState()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: Any) -> None:  # 静默，避免日志噪声
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            body = {}
        model = str(body.get("model") or "")
        with STATE.lock:
            STATE.hits.append(
                {
                    "path": self.path,
                    "model": model,
                    "body": body,
                    "auth": self.headers.get("Authorization", ""),
                }
            )
        if self.path.endswith("/chat/completions"):
            if model == "aim-broken-500":
                self._send(500, {"error": {"message": "simulated upstream 500"}})
                return
            if model == "aim-probe-down":
                self._send(503, {"error": {"message": "simulated probe down"}})
                return
            self._send(
                200,
                {
                    "id": "mock-1",
                    "object": "chat.completion",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": '{"ok": true}'}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
                },
            )
            return
        if self.path.endswith("/embeddings"):
            self._send(
                200,
                {"object": "list", "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2, 0.3]}], "usage": {"prompt_tokens": 12, "total_tokens": 12}},
            )
            return
        self._send(404, {"error": {"message": "not found"}})

    def _send(self, status: int, obj: dict[str, Any]) -> None:
        payload = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class Client:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.token = ""

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict, str]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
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
    p = argparse.ArgumentParser(description="P1-7 AI 模型模块冒烟")
    p.add_argument("--base", default="http://127.0.0.1:8610")
    p.add_argument("--user", default="smoke_admin")
    p.add_argument("--password", default="SmokeAdmin#2026")
    args = p.parse_args()

    from sqlalchemy import func

    from app.config import settings
    from app.core.secrets import decrypt_secret
    from app.db import SessionLocal
    from app.models.ai_model import AiCapability, AiGateway, AiModel, AiModelPrice, AiProbeLog, AiQuota, AiRoute, AiUsage
    from app.models.rbac import AuditLog
    from app.services import ai_client
    from app.services.ai_client import AiOfflineError, AiQuotaExceeded
    from app.services.ai_metering import attribution_context, invalidate_quota_cache
    from app.services.ai_probe import probe_model
    from app.services.ai_registry import AiNotConfiguredError, resolve_candidates, resolve_runtime

    c = Client(args.base)
    st, body, _ = c.call("POST", "/api/v1/auth/login", {"username": args.user, "password": args.password})
    assert st == 200 and body.get("code") == 0, f"login failed: {st} {body}"
    c.token = body["data"]["access_token"]

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    mock_base = f"http://127.0.0.1:{port}"

    passed: list[str] = []
    gw_ids: list[int] = []
    price_ids: list[int] = []
    orig_provider = settings.AI_PROVIDER
    orig_env = (settings.AI_BASE_URL, settings.AI_API_KEY, settings.AI_CHAT_MODEL, settings.AI_DEFAULT_MODEL)
    db = SessionLocal()

    def ok_step(cond: bool, label: str) -> None:
        if not cond:
            raise AssertionError(f"FAIL: {label}")
        passed.append(label)
        print(f"  PASS  {label}", flush=True)

    def must_create(method: str, path: str, payload: dict | None = None) -> dict:
        s, b, raw = c.call(method, path, payload)
        if s != 200 or b.get("code") != 0:
            raise RuntimeError(f"{method} {path} failed: {s} {b}")
        assert FAKE_KEY_A not in raw and FAKE_KEY_B not in raw, f"API 响应泄漏明文 key: {method} {path}"
        return b["data"]

    try:
        # ── 1. 网关与密钥安全 ─────────────────────────────────────────────
        ga = must_create("POST", "/api/v1/ai/gateways", {
            "code": GW_A, "display_name": "冒烟主网关", "base_url": mock_base,
            "api_key": FAKE_KEY_A, "max_retries": 0, "timeout_seconds": 10,
        })
        gb = must_create("POST", "/api/v1/ai/gateways", {
            "code": GW_B, "display_name": "冒烟备网关", "base_url": mock_base + "/v1",
            "api_key": FAKE_KEY_B, "max_retries": 0, "timeout_seconds": 10,
        })
        gw_a_id, gw_b_id = int(ga["id"]), int(gb["id"])
        gw_ids += [gw_a_id, gw_b_id]
        ok_step(ga["api_key_hint"] == "****" + FAKE_KEY_A[-4:] and ga["has_api_key"], "网关创建返回 ****xxxx 掩码")

        gws_st, gws_b, gws_raw = c.call("GET", "/api/v1/ai/gateways")
        ok_step(gws_st == 200 and "api_key_enc" not in gws_raw and FAKE_KEY_A not in gws_raw and "****" in gws_raw, "GET /gateways 不含密文与明文 key")

        # 空 key 更新不影响原 key；显式 api_key 才换 key
        must_create("PUT", f"/api/v1/ai/gateways/{gw_a_id}", {"display_name": "冒烟主网关-改名"})
        db.expire_all()
        gw_a_row = db.get(AiGateway, gw_a_id)
        ok_step(
            gw_a_row is not None and gw_a_row.api_key_enc.startswith("gAAAA")
            and decrypt_secret(gw_a_row.api_key_enc) == FAKE_KEY_A
            and FAKE_KEY_A not in gw_a_row.api_key_enc,
            "api_key_enc Fernet 密文落库且留空更新不清除密钥",
        )

        # ── 2. 模型 CRUD 与 4+1 级解析链 ───────────────────────────────────
        m_alias = must_create("POST", "/api/v1/ai/models", {
            "gateway_id": gw_a_id, "code": "aim-smoke-alias", "model_id": "aim-real-v1", "capability": "chat", "sort_order": 1,
        })
        m_cap = must_create("POST", "/api/v1/ai/models", {
            "gateway_id": gw_a_id, "code": "aim-smoke-cap", "model_id": "aim-cap-model", "capability": "aimsmoke_cap", "sort_order": 1,
        })
        m_pri = must_create("POST", "/api/v1/ai/models", {
            "gateway_id": gw_a_id, "code": "aim-smoke-pri", "model_id": "aim-broken-500", "capability": "chat", "sort_order": 2,
        })
        m_bak = must_create("POST", "/api/v1/ai/models", {
            "gateway_id": gw_a_id, "code": "aim-smoke-bak", "model_id": "aim-backup-ok", "capability": "chat", "sort_order": 3,
        })
        m_emb = must_create("POST", "/api/v1/ai/models", {
            "gateway_id": gw_a_id, "code": "aim-smoke-embed", "model_id": "aim-embed-model", "capability": "embedding", "sort_order": 1,
        })
        m_cost = must_create("POST", "/api/v1/ai/models", {
            "gateway_id": gw_a_id, "code": "aim-smoke-cost", "model_id": "aim-real-price-model", "capability": "chat", "sort_order": 9,
        })
        m_def = must_create("POST", "/api/v1/ai/models", {
            "gateway_id": gw_a_id, "code": "aim-smoke-def", "model_id": "aim-default-model-x", "capability": "aimsmoke_def", "is_default": True,
        })
        m_b = must_create("POST", "/api/v1/ai/models", {
            "gateway_id": gw_b_id, "code": "aim-smoke-b-route", "model_id": "aim-gw-b-model", "capability": "chat", "sort_order": 1,
        })

        r1 = resolve_runtime(db, model_code="aim-smoke-alias")
        assert r1.model_id == "aim-real-v1"
        assert FAKE_KEY_A not in repr(r1)
        must_create("PUT", f"/api/v1/ai/models/{m_alias['id']}", {"model_id": "aim-real-v2"})
        db.expire_all()
        r2 = resolve_runtime(db, model_code="aim-smoke-alias")
        _, rb, rawb = c.call("GET", "/api/v1/ai/resolve?model_code=aim-smoke-alias")
        assert FAKE_KEY_A not in rawb and "api_key_enc" not in rawb
        ok_step(
            r2.model_id == "aim-real-v2" and r2.model_code == "aim-smoke-alias" and rb["data"]["primary"]["model_id"] == "aim-real-v2",
            "显式 model_code 解析且改绑 model_id 后 model_code 零改动",
        )

        must_create("POST", "/api/v1/ai/routes", {"scene": "aim_smoke_scene", "provider_id": gw_b_id, "model": "aim-smoke-b-route", "priority": 20})
        must_create("POST", "/api/v1/ai/routes", {"scene": "aim_smoke_scene", "provider_id": gw_a_id, "model": "aim-smoke-bak", "priority": 5})
        rs = resolve_candidates(db, scene="aim_smoke_scene")
        ok_step(len(rs) >= 2 and rs[0].model_code == "aim-smoke-bak" and rs[1].model_code == "aim-smoke-b-route", "scene 路由按 priority 命中并保留故障转移候选")

        must_create("PUT", "/api/v1/ai/capabilities/aimsmoke_cap", {
            "provider_id": gw_a_id, "model": "aim-smoke-alias", "params": {"temperature": 0.7, "evil": 1}, "enabled": True,
        })
        rc = resolve_runtime(db, capability="aimsmoke_cap")
        ok_step(rc.model_code == "aim-smoke-alias" and rc.params == {"temperature": 0.7}, "capability 能力默认命中并裁剪参数")

        rd = resolve_runtime(db, capability="aimsmoke_def")
        ok_step(rd.model_code == "aim-smoke-def", "is_default 默认模型级命中")

        settings.AI_BASE_URL = "http://env-fallback.invalid/v1"
        settings.AI_CHAT_MODEL = "env-chat-model-x"
        settings.AI_DEFAULT_MODEL = "env-default-model-x"
        re_env = resolve_runtime(db, capability="aimsmoke_env_none")
        settings.AI_BASE_URL, settings.AI_API_KEY, settings.AI_CHAT_MODEL, settings.AI_DEFAULT_MODEL = orig_env
        ok_step(re_env.gateway_code == "env-fallback" and re_env.model_id == "env-default-model-x", ".env 兜底键解析命中")

        settings.AI_BASE_URL = ""
        settings.AI_CHAT_MODEL = ""
        settings.AI_DEFAULT_MODEL = ""
        try:
            resolve_runtime(db, capability="aimsmoke_env_none")
            ok_step(False, "全空应抛 AiNotConfiguredError")
        except AiNotConfiguredError:
            ok_step(True, "全部未命中抛 AiNotConfiguredError")
        finally:
            settings.AI_BASE_URL, settings.AI_API_KEY, settings.AI_CHAT_MODEL, settings.AI_DEFAULT_MODEL = orig_env

        # ── 3. rule 离线零外网（HTTP 层） ──────────────────────────────────
        st_ov, b_ov, _ = c.call("GET", "/api/v1/ai/overview")
        assert st_ov == 200 and b_ov.get("code") == 0, f"overview failed: {st_ov} {b_ov}"
        ov = b_ov["data"]
        ok_step(ov["ai_provider"] == "rule" and ov["offline"] is True, "服务默认 AI_PROVIDER=rule 离线模式")
        before_hits = len(STATE.hits)
        st_chat, body_chat, _ = c.call("POST", "/api/v1/ai/chat", {"messages": [{"role": "user", "content": "你好"}], "scene": "nl2sql"})
        st_gt, body_gt, _ = c.call("POST", f"/api/v1/ai/gateways/{gw_a_id}/test", {})
        st_mp, body_mp, _ = c.call("POST", f"/api/v1/ai/models/{m_pri['id']}/probe")
        ok_step(
            st_chat == 503 and body_chat["data"].get("error") == "AI_PROVIDER_OFFLINE"
            and st_gt == 200 and body_gt["data"]["offline"] is True
            and st_mp == 200 and body_mp["data"]["offline"] is True
            and len(STATE.hits) == before_hits,
            "AI_PROVIDER=rule 下 /chat、/test、/probe 零外网请求（mock 收包 0）",
        )

        # ── 4. 参数白名单、model_code 调用与故障转移（llm 模式对本机 mock） ──
        settings.AI_PROVIDER = "llm"
        ai_client._BROKEN.clear()
        res_chat = ai_client.chat(
            [{"role": "user", "content": "测试裁剪"}],
            model_code="aim-smoke-alias",
            scene="nl2sql",
            params={"temperature": 500, "max_tokens": 999999, "top_p": -1, "evil_param": "drop_me", "thinking": True},
        )
        with STATE.lock:
            chat_hits = [h for h in STATE.hits if h["model"] == "aim-real-v2"]
        sent = chat_hits[-1]["body"]
        ok_step(
            res_chat["model_code"] == "aim-smoke-alias" and res_chat["model_id"] == "aim-real-v2"
            and sent.get("temperature") == 2.0 and sent.get("max_tokens") == 32000
            and sent.get("top_p") == 0.0 and sent.get("thinking") is False and "evil_param" not in sent,
            "参数白名单：temperature=500→2.0、结构化强制 thinking=false、未知参数剔除",
        )

        ai_client.embed("ping", model_code="aim-smoke-embed", params={"dimensions": 4096})
        with STATE.lock:
            emb_hits = [h for h in STATE.hits if h["path"].endswith("/embeddings")]
        ok_step(bool(emb_hits) and emb_hits[-1]["body"].get("dimensions") == 2000, "embedding dimensions=4096 裁剪到 2000")

        must_create("POST", "/api/v1/ai/routes", {"scene": "aim_smoke_failover", "provider_id": gw_a_id, "model": "aim-smoke-pri", "priority": 1})
        must_create("POST", "/api/v1/ai/routes", {"scene": "aim_smoke_failover", "provider_id": gw_a_id, "model": "aim-smoke-bak", "priority": 2})
        pri_before = STATE.count_model("aim-broken-500")
        r_fail = ai_client.chat([{"role": "user", "content": "failover"}], scene="aim_smoke_failover")
        ok_step(
            r_fail["model_code"] == "aim-smoke-bak" and r_fail["fallback"] is True
            and STATE.count_model("aim-broken-500") == pri_before + 1,
            "主模型 5xx 自动故障转移到备用模型且失败已记账",
        )

        m_pri_orm = db.get(AiModel, int(m_pri["id"]))
        p_res1 = probe_model(db, m_pri_orm)
        p_res2 = probe_model(db, m_pri_orm)
        p_res3 = probe_model(db, m_pri_orm)
        alert_audit = db.query(AuditLog).filter(AuditLog.action == "ai_model.probe_alert", AuditLog.target_key == "aim-smoke-pri").count()
        ok_step(
            p_res1["ok"] is False and bool(p_res3["fallback_model_code"]) and p_res3["consecutive_failures"] >= 3 and alert_audit >= 1,
            "模型探活失败自动定位降级备用模型并在连续失败 3 次写告警审计",
        )
        ok_step(p_res1["model_id"] == "aim-broken-500", "探活命中真实 model_id")

        # ── 5. 用量归属与配额门禁 ──────────────────────────────────────────
        with attribution_context(scope="extension", scope_key="aim_smoke_ext", source="extension:aim-smoke", scene="nl2sql"):
            ai_client.chat([{"role": "user", "content": "归属测试"}], model_code="aim-smoke-alias")
        u_row = db.query(AiUsage).filter(AiUsage.scope_key == "aim_smoke_ext").order_by(AiUsage.id.desc()).first()
        ok_step(
            u_row is not None and u_row.scope == "extension" and u_row.model_code == "aim-smoke-alias"
            and u_row.tokens_in == 100 and u_row.tokens_out == 50,
            "用量按 ContextVar 归属写入 (scope, scope_key, model_code, tokens_in/out)",
        )

        q_created = must_create("POST", "/api/v1/ai/quota", {
            "scope": "extension", "scope_key": "aim_smoke_q", "month_token_limit": 150, "policy": "block", "enabled": True,
        })
        qid = int(q_created["id"])
        r_ok = ai_client.chat([{"role": "user", "content": "第一次"}], model_code="aim-smoke-alias", scope="extension", scope_key="aim_smoke_q", source="smoke")
        hits_before_block = len(STATE.hits)
        try:
            ai_client.chat([{"role": "user", "content": "第二次"}], model_code="aim-smoke-alias", scope="extension", scope_key="aim_smoke_q", source="smoke")
            ok_step(False, "block 配额第二次应抛 429")
        except AiQuotaExceeded as exc:
            ok_step(exc.http_status == 429 and exc.error == "QUOTA_EXCEEDED", "block 月度配额超限抛 HTTP 429 QUOTA_EXCEEDED")
        ovq_rows = db.query(AiUsage).filter(AiUsage.scope_key == "aim_smoke_q", AiUsage.over_quota.is_(True), AiUsage.ok.is_(False)).count()
        ok_step(ovq_rows >= 1 and len(STATE.hits) == hits_before_block, "block 拒绝写 over_quota=True 流水且不发起模型调用")

        must_create("PUT", f"/api/v1/ai/quota/{qid}", {"policy": "warn"})
        invalidate_quota_cache()
        r_warn = ai_client.chat([{"role": "user", "content": "warn放行"}], model_code="aim-smoke-alias", scope="extension", scope_key="aim_smoke_q", source="smoke")
        warn_row = db.query(AiUsage).filter(AiUsage.scope_key == "aim_smoke_q", AiUsage.over_quota.is_(True), AiUsage.ok.is_(True)).first()
        ok_step(r_warn["over_quota"] is True and warn_row is not None, "warn 策略超额放行并打 over_quota=True")
        must_create("DELETE", f"/api/v1/ai/quota/{qid}")
        assert r_ok["model_code"] == "aim-smoke-alias"

        # ── 6. 成本归因与 0 价备注纪律 ──────────────────────────────────────
        st_np, b_np, _ = c.call("POST", "/api/v1/ai/prices", {
            "model_id": "aim-free-test", "input_price_per_1m": 0, "output_price_per_1m": 0, "note": "",
        })
        ok_step(st_np == 400 and b_np.get("data", {}).get("error") == "PRICE_NOTE_REQUIRED", "0 价模型缺备注被 400 PRICE_NOTE_REQUIRED 拒绝")
        pf = must_create("POST", "/api/v1/ai/prices", {
            "model_id": "aim-free-test", "input_price_per_1m": 0, "output_price_per_1m": 0, "note": "官方限时免费，恢复刊例价以供应商公告为准",
        })
        price_ids.append(int(pf["id"]))

        pa = must_create("POST", "/api/v1/ai/prices", {
            "model_id": "aim-real-price-model", "input_price_per_1m": 10, "output_price_per_1m": 20, "note": "冒烟手算价目",
        })
        pb_poison = must_create("POST", "/api/v1/ai/prices", {
            "model_id": "aim-smoke-cost", "input_price_per_1m": 999999, "output_price_per_1m": 999999, "note": "别名干扰价目-不应生效",
        })
        price_ids += [int(pa["id"]), int(pb_poison["id"])]
        now_utc = datetime.now(timezone.utc)
        for _ in range(2):
            db.add(AiUsage(
                created_at=now_utc, scope="extension", scope_key="aim_smoke_cost", source="smoke",
                model_code="aim-smoke-cost", model_id="aim-real-price-model", gateway_code=GW_A,
                capability="chat", scene="nl2sql", tokens_in=1000, tokens_out=500, total_tokens=1500,
                latency_ms=12, ok=True,
            ))
        db.commit()
        sc, bc, _ = c.call("GET", "/api/v1/ai/usage/cost?scope_key=aim_smoke_cost")
        cost_items = [i for i in bc["data"]["items"] if i["model_id"] == "aim-real-price-model"]
        expected_cost = 2 * (1000 / 1e6 * 10 + 500 / 1e6 * 20)
        ok_step(
            sc == 200 and len(cost_items) == 1 and abs(cost_items[0]["cost"] - expected_cost) < 1e-8
            and cost_items[0]["tokens_in"] == 2000 and abs(bc["data"]["summary"]["total_cost"] - expected_cost) < 1e-8,
            f"成本归因按真实命中 model_id 计价（{cost_items[0]['cost'] if cost_items else 'N/A'} == 手算 {expected_cost}）且别名干扰价目不生效",
        )

        # ── 7. seed 幂等与密钥不覆盖 ────────────────────────────────────────
        spec = importlib.util.spec_from_file_location("seed_ai_models", ROOT / "scripts" / "seed_ai_models.py")
        assert spec and spec.loader
        seed_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(seed_mod)
        s1 = seed_mod.seed(mock_base, gateway_code=GW_SEED, api_key=FAKE_KEY_A)
        s2 = seed_mod.seed(mock_base, gateway_code=GW_SEED, api_key="")
        s3 = seed_mod.seed(mock_base, gateway_code=GW_SEED, api_key="")
        db.expire_all()
        g_seed = db.query(AiGateway).filter(AiGateway.code == GW_SEED).first()
        assert g_seed is not None
        gw_ids.append(int(g_seed.id))
        ok_step(
            s1["created"]["models"] == 6 and s2["created"]["models"] == 0 and s3["created"]["routes"] == 0
            and decrypt_secret(g_seed.api_key_enc) == FAKE_KEY_A,
            "seed_ai_models.py 幂等（6 模型）且重跑不覆盖已有密钥",
        )

        # ── 8. 服务器日志无明文 key ─────────────────────────────────────────
        log_hits = []
        for pattern_dir in (Path("/www/wwwlogs/python"), Path(settings.LOG_DIR), Path("/www/wwwroot/datahub/data/logs")):
            if not pattern_dir.exists():
                continue
            try:
                for f in pattern_dir.rglob("*.log"):
                    try:
                        tail = f.read_bytes()[-300000:].decode("utf-8", errors="ignore")
                    except OSError:
                        continue
                    if FAKE_KEY_A in tail or FAKE_KEY_B in tail:
                        log_hits.append(str(f))
            except OSError:
                continue
        ok_step(not log_hits, f"服务日志 grep 无明文 API Key（命中文件：{log_hits}）")

    finally:
        settings.AI_PROVIDER = orig_provider
        settings.AI_BASE_URL, settings.AI_API_KEY, settings.AI_CHAT_MODEL, settings.AI_DEFAULT_MODEL = orig_env
        httpd.shutdown()
        for q in db.query(AiQuota).filter(AiQuota.scope_key.like("aim_smoke%")).all():
            db.delete(q)
        db.query(AiRoute).filter(AiRoute.scene.like("aim_smoke%")).delete(synchronize_session=False)
        db.query(AiCapability).filter(AiCapability.capability.like("aimsmoke%")).delete(synchronize_session=False)
        db.query(AiUsage).filter(
            (AiUsage.scope_key.like("aim_smoke%"))
            | (AiUsage.model_code.like("aim-smoke%"))
            | (AiUsage.model_id.like("aim-%"))
        ).delete(synchronize_session=False)
        db.query(AiProbeLog).filter(
            (AiProbeLog.model_code.like("aim-smoke%")) | (AiProbeLog.gateway_code.like("aim-smoke%"))
        ).delete(synchronize_session=False)
        db.query(AiModelPrice).filter(AiModelPrice.model_id.in_(PRICE_IDS)).delete(synchronize_session=False)
        db.query(AiModel).filter(AiModel.code.like("aim-smoke%")).delete(synchronize_session=False)
        for gid in gw_ids:
            row = db.get(AiGateway, gid)
            if row is not None:
                db.query(AiCapability).filter(AiCapability.provider_id == gid).delete(synchronize_session=False)
                db.delete(row)
        db.query(AuditLog).filter(
            (AuditLog.target_key.like("aim-smoke%")) | (AuditLog.target_key.like("aim_smoke%"))
        ).delete(synchronize_session=False)
        db.commit()
        invalidate_quota_cache()
        ai_client._BROKEN.clear()
        db.close()
        print(f"CLEANUP done; total PASS={len(passed)}", flush=True)

    print(f"RESULT: ALL PASS ({len(passed)} 项)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
