"""扩展 manifest 版本解析与市场客户端校验。"""
from __future__ import annotations

import pytest

from app.api.v1 import market
from app.config import settings
from app.core.errors import ApiError
from app.extension.manifest import ManifestError, parse_semver


def test_parse_semver():
    assert parse_semver("1.2.3") == (1, 2, 3)
    assert parse_semver("1.0.0-beta.1") == (1, 0, 0)
    with pytest.raises(ManifestError):
        parse_semver("v1.2")
    with pytest.raises(ManifestError):
        parse_semver("")


def test_is_newer_version():
    assert market._is_newer("1.0.1", "1.0.0") is True
    assert market._is_newer("1.1.0", "1.0.9") is True
    assert market._is_newer("1.0.0", "1.0.0") is False
    assert market._is_newer("0.9.9", "1.0.0") is False
    assert market._is_newer("", "1.0.0") is False


def test_hub_url_whitelist(monkeypatch):
    monkeypatch.setattr(settings, "MARKET_HUB_ALLOWED_HOSTS", "admin.cenkor.cn,cenkor.cn")
    assert market._host_allowed("admin.cenkor.cn") is True
    assert market._host_allowed("api.cenkor.cn") is True
    assert market._host_allowed("evil.example.com") is False
    market._assert_url_allowed("https://admin.cenkor.cn")
    with pytest.raises(ApiError) as exc:
        market._assert_url_allowed("https://evil.example.com")
    assert exc.value.http_status == 400
    with pytest.raises(ApiError):
        market._assert_url_allowed("ftp://admin.cenkor.cn")
    with pytest.raises(ApiError):
        market._assert_url_allowed("https://admin.cenkor.cn/path?x=1")


def test_hub_url_whitelist_wildcard(monkeypatch):
    monkeypatch.setattr(settings, "MARKET_HUB_ALLOWED_HOSTS", "*")
    assert market._host_allowed("anything.example.com") is True
