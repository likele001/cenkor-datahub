"""认证与安全基线：密码策略、哈希校验、JWT 签发/解析。"""
from __future__ import annotations

import jwt
import pytest

from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    password_policy_errors,
    verify_password,
)


@pytest.mark.parametrize(
    "password",
    ["short1", "onlyletters", "1234567890", "abcdefghij"],
)
def test_password_policy_rejects_weak(password):
    assert password_policy_errors(password), f"弱密码应被拒绝: {password}"


@pytest.mark.parametrize(
    "password",
    ["TempAdmin12345", "Datahub2026x", "a1b2c3d4e5"],
)
def test_password_policy_accepts_strong(password):
    assert password_policy_errors(password) == []


def test_password_hash_and_verify():
    hashed = hash_password("Datahub2026x")
    assert hashed != "Datahub2026x"
    assert verify_password("Datahub2026x", hashed)
    assert not verify_password("WrongPass123", hashed)
    assert not verify_password("Datahub2026x", "not-a-valid-hash")


def test_access_token_roundtrip():
    token, expires_in = create_access_token(7, "admin", True)
    assert expires_in > 0
    payload = decode_access_token(token)
    assert payload["sub"] == "7"
    assert payload["username"] == "admin"
    assert payload["su"] is True
    assert payload["jti"]


def test_decode_rejects_tampered_token():
    token, _ = create_access_token(1, "admin", True)
    with pytest.raises(jwt.PyJWTError):
        decode_access_token(token + "tampered")
