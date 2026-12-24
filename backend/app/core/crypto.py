"""连接凭据加密：APP_SECRET_KEY + HKDF 派生 AES-256-GCM 密钥（07 篇第 6 节）。"""
from __future__ import annotations

import base64
import json
import os
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.config import settings

_SALT = b"cenkor-datahub"
_INFO = b"connection-secret-v1"


def _derive_key() -> bytes:
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=_SALT, info=_INFO)
    return hkdf.derive(settings.APP_SECRET_KEY.encode("utf-8"))


def encrypt_json(data: dict[str, Any]) -> str:
    if not data:
        return ""
    nonce = os.urandom(12)
    plaintext = json.dumps(data, ensure_ascii=False).encode("utf-8")
    ciphertext = AESGCM(_derive_key()).encrypt(nonce, plaintext, None)
    return base64.b64encode(nonce + ciphertext).decode("ascii")


def decrypt_json(token: str) -> dict[str, Any]:
    if not token:
        return {}
    try:
        raw = base64.b64decode(token.encode("ascii"))
        nonce, ciphertext = raw[:12], raw[12:]
        plaintext = AESGCM(_derive_key()).decrypt(nonce, ciphertext, None)
        data = json.loads(plaintext.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"凭据解密失败: {exc}") from exc
