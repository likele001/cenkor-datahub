"""滑动窗口限流器。"""
from __future__ import annotations

from app.core.ratelimit import RateLimiter


def test_limiter_blocks_after_limit_and_reports_retry_after():
    limiter = RateLimiter()
    for idx in range(3):
        allowed, retry = limiter.check("login:1.2.3.4", 3, 60.0, now=100.0 + idx)
        assert allowed is True
        assert retry == 0
    allowed, retry = limiter.check("login:1.2.3.4", 3, 60.0, now=103.0)
    assert allowed is False
    assert retry >= 1


def test_limiter_window_slides():
    limiter = RateLimiter()
    assert limiter.check("k", 2, 60.0, now=0.0)[0] is True
    assert limiter.check("k", 2, 60.0, now=1.0)[0] is True
    assert limiter.check("k", 2, 60.0, now=2.0)[0] is False
    # 第一条在 60s 后滑出窗口
    assert limiter.check("k", 2, 60.0, now=60.5)[0] is True


def test_limiter_separates_keys_and_zero_limit_disables():
    limiter = RateLimiter()
    assert limiter.check("a", 1, 60.0, now=10.0)[0] is True
    assert limiter.check("a", 1, 60.0, now=10.1)[0] is False
    assert limiter.check("b", 1, 60.0, now=10.2)[0] is True
    assert limiter.check("a", 0, 60.0, now=10.3)[0] is True


def test_limiter_reset():
    limiter = RateLimiter()
    assert limiter.check("x", 1, 60.0, now=1.0)[0] is True
    assert limiter.check("x", 1, 60.0, now=2.0)[0] is False
    limiter.reset()
    assert limiter.check("x", 1, 60.0, now=3.0)[0] is True
