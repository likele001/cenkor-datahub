"""密码哈希（argon2id）、密码策略与 JWT 签发/校验。"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.config import settings

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_policy_errors(password: str) -> list[str]:
    """密码策略：长度 ≥ 10，且同时包含字母与数字。"""
    errors: list[str] = []
    if len(password) < 10:
        errors.append("长度至少 10 位")
    if not re.search(r"[A-Za-z]", password):
        errors.append("必须包含字母")
    if not re.search(r"\d", password):
        errors.append("必须包含数字")
    return errors


def create_access_token(user_id: int, username: str, is_superuser: bool) -> tuple[str, int]:
    now = datetime.now(timezone.utc)
    expires_in = settings.JWT_EXPIRE_MINUTES * 60
    payload = {
        "sub": str(user_id),
        "username": username,
        "su": bool(is_superuser),
        "jti": uuid.uuid4().hex,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.JWT_EXPIRE_MINUTES)).timestamp()),
    }
    token = jwt.encode(payload, settings.APP_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return token, expires_in


def decode_access_token(token: str) -> dict:
    return jwt.decode(
        token,
        settings.APP_SECRET_KEY,
        algorithms=[settings.JWT_ALGORITHM],
        options={"require": ["exp", "iat", "sub", "jti"]},
    )
