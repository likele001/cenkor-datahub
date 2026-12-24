#!/usr/bin/env python3
"""P1-7 AI 模型幂等种子：cenkor-gateway + 6 个业务 model_code + 能力默认 + 场景路由。

用法（以 www 身份执行）：
    PYTHONPATH=backend python scripts/seed_ai_models.py \
        --base-url http://127.0.0.1:8008/v1 [--api-key 显式指定才更新密钥]

纪律：
- 业务只引用 model.code（如 default-chat），真实上游模型标识写在 model.model_id；
- 未传 --api-key 时绝不覆盖网关已有密钥密文；脚本本身不修改 .env 与 AI_PROVIDER。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.secrets import encrypt_secret, mask_secret  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models.ai_model import AiCapability, AiGateway, AiModel, AiRoute  # noqa: E402

SEED_MODELS: list[tuple[str, str, str, str, bool, bool, int]] = [
    # (code, model_id, display_name, capability, is_vision, is_default, sort_order)
    ("default-chat", "MiniMax-M3", "默认对话模型", "chat", False, True, 10),
    ("reasoning-chat", "deepseek-v4-pro", "强推理对话模型", "chat", False, False, 20),
    ("fast-chat", "agnes-2.5-flash", "快速对话模型", "chat", False, False, 30),
    ("embedding", "BAAI/bge-m3", "向量嵌入模型", "embedding", False, True, 10),
    ("rerank", "BAAI/bge-reranker-v2-m3", "重排序模型", "rerank", False, True, 10),
    ("vision", "qwen3.8-flash", "视觉理解模型", "vision", True, True, 10),
]

SEED_CAPABILITIES: list[tuple[str, str, dict]] = [
    ("chat", "default-chat", {"temperature": 0.3}),
    ("embedding", "embedding", {}),
    ("rerank", "rerank", {"top_n": 5}),
    ("vision", "vision", {"detail": "auto"}),
]

SEED_ROUTES: list[tuple[str, str, int, dict]] = [
    ("nl2sql", "reasoning-chat", 10, {"temperature": 0.1}),
    ("metric_explain", "default-chat", 20, {"temperature": 0.2}),
    ("anomaly_reason", "default-chat", 20, {"temperature": 0.2}),
    ("lineage_summary", "default-chat", 20, {"temperature": 0.2}),
    ("asset_search", "embedding", 20, {}),
]


def seed(base_url: str, gateway_code: str = "cenkor-gateway", api_key: str = "") -> dict:
    db = SessionLocal()
    created = {"models": 0, "capabilities": 0, "routes": 0, "key_updated": False}
    try:
        gw = db.query(AiGateway).filter(AiGateway.code == gateway_code).first()
        if gw is None:
            gw = AiGateway(code=gateway_code, display_name="cenkor-gateway 统一模型网关", enabled=True, is_default=True)
            db.add(gw)
        gw.base_url = base_url.rstrip("/")
        if api_key:
            gw.api_key_enc = encrypt_secret(api_key)
            gw.api_key_hint = mask_secret(api_key)
            created["key_updated"] = True
        db.commit()

        for code, model_id, display, cap, is_vision, is_default, sort_order in SEED_MODELS:
            m = db.query(AiModel).filter(AiModel.gateway_id == gw.id, AiModel.code == code).first()
            if m is None:
                m = AiModel(gateway_id=gw.id, code=code)
                db.add(m)
                created["models"] += 1
            m.model_id = model_id
            m.display_name = display
            m.capability = cap
            m.is_vision = is_vision
            m.is_default = is_default
            m.sort_order = sort_order
            m.is_active = True
        db.commit()

        for cap, model_code, params in SEED_CAPABILITIES:
            row = db.get(AiCapability, cap)
            if row is None:
                row = AiCapability(
                    capability=cap, provider_id=gw.id, model=model_code, params=params, enabled=True
                )
                db.add(row)
                created["capabilities"] += 1
        db.commit()

        for scene, model_code, priority, params in SEED_ROUTES:
            dup = (
                db.query(AiRoute)
                .filter(AiRoute.scene == scene, AiRoute.provider_id == gw.id, AiRoute.model == model_code)
                .first()
            )
            if dup is None:
                db.add(
                    AiRoute(
                        scene=scene, provider_id=gw.id, model=model_code,
                        priority=priority, params=params, enabled=True,
                    )
                )
                created["routes"] += 1
        db.commit()
        return {
            "gateway_id": int(gw.id),
            "gateway_code": gw.code,
            "base_url": gw.base_url,
            "has_api_key": bool(gw.api_key_enc),
            "api_key_hint": gw.api_key_hint,
            "created": created,
        }
    finally:
        db.close()


def main() -> None:
    p = argparse.ArgumentParser(description="P1-7 AI 模型模块幂等种子")
    p.add_argument("--base-url", default="http://127.0.0.1:8008/v1", help="网关 OpenAI 兼容 base_url")
    p.add_argument("--gateway-code", default="cenkor-gateway")
    p.add_argument("--api-key", default="", help="非空才加密覆盖网关 api_key_enc；留空保留现有密钥")
    args = p.parse_args()
    print(json.dumps(seed(args.base_url, args.gateway_code, args.api_key), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
