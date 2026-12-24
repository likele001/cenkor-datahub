"""cron 校验、下次触发与匹配。"""
from __future__ import annotations

from datetime import datetime

from app.worker.cron import cron_matches, next_fire, validate_cron


def test_validate_cron_accepts_standard_expressions():
    assert validate_cron("0 2 * * *") is None
    assert validate_cron("*/5 * * * *") is None
    assert validate_cron("0 0 1,15 * 1-5") is None
    assert validate_cron("30 8 * * 0") is None


def test_validate_cron_rejects_bad_expressions():
    assert validate_cron("0 2 * *") is not None
    assert validate_cron("60 2 * * *") is not None
    assert validate_cron("0 24 * * *") is not None
    assert validate_cron("0 2 0 * *") is not None
    assert validate_cron("*/0 * * * *") is not None
    assert validate_cron("abc * * * *") is not None


def test_next_fire_returns_future_minute():
    now = datetime(2026, 12, 23, 1, 30, 15)
    fired = next_fire("0 2 * * *", now)
    assert fired == datetime(2026, 12, 23, 2, 0)


def test_next_fire_every_five_minutes():
    now = datetime(2026, 12, 23, 10, 2, 0)
    assert next_fire("*/5 * * * *", now) == datetime(2026, 12, 23, 10, 5)


def test_next_fire_invalid_returns_none():
    assert next_fire("bad cron", datetime(2026, 12, 23, 1, 0)) is None


def test_cron_matches_weekday_and_time():
    # 2026-12-23 是周三（cron dow=3）
    dt = datetime(2026, 12, 23, 2, 0)
    assert cron_matches("0 2 * * *", dt)
    assert cron_matches("0 2 * * 3", dt)
    assert not cron_matches("0 2 * * 1", dt)
    assert not cron_matches("1 2 * * *", dt)
