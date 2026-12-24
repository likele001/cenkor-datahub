"""P1-7 AI 模型模块单元测试：密钥加密、repr 脱敏、参数白名单、rule 零外呼。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings  # noqa: E402
from app.core.secrets import decrypt_secret, encrypt_secret, mask_secret  # noqa: E402
from app.services import ai_client  # noqa: E402
from app.services.ai_client import AiOfflineError, _endpoint  # noqa: E402
from app.services.ai_registry import ResolvedModel, filter_params  # noqa: E402


def test_secret_roundtrip_and_mask():
    plain = "sk-test-9f8e7d6c5b4a"
    token = encrypt_secret(plain)
    assert token != plain and plain not in token
    assert token.startswith("gAAAA")
    assert decrypt_secret(token) == plain
    assert mask_secret(plain) == "****5b4a"
    assert mask_secret("ab") == "****ab"
    assert decrypt_secret("") == "" and encrypt_secret("") == ""


def test_resolved_model_repr_hides_api_key():
    m = ResolvedModel(
        model_code="default-chat",
        model_id="MiniMax-M3",
        gateway_code="gw",
        base_url="http://127.0.0.1:8008/v1",
        api_key="super-secret-key-123456",
    )
    s = repr(m)
    assert "super-secret-key-123456" not in s
    assert m.api_key == "super-secret-key-123456"


def test_filter_params_whitelist_and_structured_thinking():
    out = filter_params(
        "chat",
        {"temperature": 500, "max_tokens": 999999, "top_p": -3, "evil": 1, "thinking": True},
        structured=True,
    )
    assert out["temperature"] == 2.0
    assert out["max_tokens"] == 32000
    assert out["top_p"] == 0.0
    assert "evil" not in out
    assert out["thinking"] is False

    emb = filter_params("embedding", {"dimensions": 4096, "batch": 9999, "bad": "x"})
    assert emb == {"dimensions": 2000, "batch": 256}


def test_endpoint_normalization():
    assert _endpoint("http://h:8008", "/chat/completions") == "http://h:8008/v1/chat/completions"
    assert _endpoint("http://h:8008/v1/", "/chat/completions") == "http://h:8008/v1/chat/completions"
    assert _endpoint("http://h:8008/v1/chat/completions", "/chat/completions") == "http://h:8008/v1/chat/completions"
    assert _endpoint("http://h/v2", "/chat/completions") == "http://h/v2/chat/completions"


def test_rule_provider_makes_zero_http_requests(monkeypatch):
    cand = ResolvedModel(
        model_code="c1", model_id="m1", gateway_code="g1",
        base_url="http://127.0.0.1:9/v1", api_key="k",
    )
    monkeypatch.setattr(settings, "AI_PROVIDER", "rule")
    monkeypatch.setattr(ai_client, "resolve_candidates", lambda *a, **kw: [cand])
    monkeypatch.setattr(ai_client, "check_quota", lambda *a, **kw: False)
    monkeypatch.setattr(ai_client, "_BROKEN", {(cand.gateway_code, cand.model_code): 999999999.0})

    class _ForbiddenClient:
        def __init__(self, *a, **kw):
            raise AssertionError("AI_PROVIDER=rule 下禁止创建 httpx.Client")

    monkeypatch.setattr(ai_client.httpx, "Client", _ForbiddenClient)
    with pytest.raises(AiOfflineError) as ei:
        ai_client.chat([{"role": "user", "content": "hi"}], scene="nl2sql")
    assert ei.value.http_status == 503
    assert ei.value.error == "AI_PROVIDER_OFFLINE"
