"""敏感凭据对称加密（Fernet）：AI 网关 API Key 等落库加密，内存使用完即弃。

密钥由 APP_SECRET_KEY 经 HKDF(SHA-256) 派生，格式标准 Fernet（gAAAA...），支持密钥轮换多 token 解密扩展。
"""
from __future__ import annotations

import base64

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.config import settings

_SALT = b"cenkor-datahub-ai-secrets"
_INFO = b"fernet-v1"


def _fernet() -> Fernet:
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=_SALT, info=_INFO)
    key = base64.urlsafe_b64encode(hkdf.derive(settings.APP_SECRET_KEY.encode("utf-8")))
    return Fernet(key)


def encrypt_secret(plain: str) -> str:
    if not plain:
        return ""
    return _fernet().encrypt(plain.encode("utf-8")).decode("ascii")


def decrypt_secret(token: str) -> str:
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("密钥密文无法解密（APP_SECRET_KEY 可能已变更）") from exc


def mask_secret(plain: str) -> str:
    if not plain:
        return ""
    tail = plain[-4:] if len(plain) >= 4 else plain
    return f"****{tail}"
