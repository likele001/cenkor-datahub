"""P1-1 租户密钥派生单元测试。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.crypto import decrypt_json, derive_tenant_key, encrypt_json  # noqa: E402


def test_legacy_ciphertext_compatible():
    token = encrypt_json({"password": "abc"})
    assert not token.startswith("w1$")
    assert decrypt_json(token) == {"password": "abc"}


def test_tenant_key_isolated_and_self_describing():
    t_a = encrypt_json({"password": "abc"}, workspace="tenant_a")
    t_b = encrypt_json({"password": "abc"}, workspace="tenant_b")
    assert t_a != t_b and t_a.startswith("w1$")
    assert decrypt_json(t_a) == {"password": "abc"}
    assert decrypt_json(t_a, workspace="tenant_a") == {"password": "abc"}
    with pytest.raises(ValueError):
        decrypt_json(t_a, workspace="tenant_b")
    with pytest.raises(ValueError):
        decrypt_json(t_a.replace("w1$", "w1$x"), workspace="tenant_a")


def test_derive_tenant_key_purpose_domain_separation():
    assert derive_tenant_key("a", "sign") != derive_tenant_key("b", "sign")
    assert derive_tenant_key("a", "sign") != derive_tenant_key("a", "enc")
    assert len(derive_tenant_key("a")) == 32
