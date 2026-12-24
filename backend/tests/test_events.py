"""P1-3 事件订阅签名与退避/参数校验纯单元测试（不依赖网络或 DB）。"""
from __future__ import annotations

import pytest

from app.core.errors import ApiError
from app.services.event_delivery import (
    build_signature,
    retry_delay_seconds,
    verify_signature,
)


def test_hmac_signature_format_and_verify():
    body = b'{"type":"metric.published","data":{"key":"output_qty"}}'
    sig = build_signature("whsec_test_secret_123", body)
    assert sig.startswith("sha256=") and len(sig) == 7 + 64
    assert verify_signature("whsec_test_secret_123", body, sig)
    assert not verify_signature("wrong_secret", body, sig)
    assert not verify_signature("whsec_test_secret_123", body + b" ", sig)
    assert not verify_signature("whsec_test_secret_123", body, "sha256=bad")


def test_retry_delay_exponential_schedule():
    # 默认基数 2s：第 1/2/3 次失败后分别等待 2 / 4 / 8 秒（对应 3 次重试）
    assert retry_delay_seconds(1, 2.0) == 2.0
    assert retry_delay_seconds(2, 2.0) == 4.0
    assert retry_delay_seconds(3, 2.0) == 8.0
    assert retry_delay_seconds(1, 1.0) == 1.0
    assert retry_delay_seconds(4, 1.0) == 8.0


def test_webhook_url_and_header_validation():
    from app.api.v1.events import _validate_headers, _validate_url

    assert _validate_url("http://127.0.0.1:18080/hook") == "http://127.0.0.1:18080/hook"
    assert _validate_url("https://example.com/api/webhook") == "https://example.com/api/webhook"
    for bad in ("ftp://example.com/x", "file:///etc/passwd", "not-a-url", "http://user:pass@example.com/hook", ""):
        with pytest.raises(ApiError):
            _validate_url(bad)

    assert _validate_headers({"X-Custom": "v1"}) == {"X-Custom": "v1"}
    with pytest.raises(ApiError):
        _validate_headers({"X-DataHub-Signature": "sha256=fake"})
    with pytest.raises(ApiError):
        _validate_headers({"content-type": "text/plain"})
    with pytest.raises(ApiError):
        _validate_headers({"bad header name": "x"})
