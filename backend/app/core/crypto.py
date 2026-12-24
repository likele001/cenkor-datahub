"""连接凭据加密：APP_SECRET_KEY + HKDF 派生 AES-256-GCM 密钥（07 篇第 6 节 + P1-1 租户密钥派生）。

- 默认（不传 workspace）密钥派生方式与历史版本完全一致，存量密文无需重加密；
- 指定 workspace 时派生租户独立密钥，密文带 `w1$<base64(ws)>.` 头自描述，解密自动路由对应租户密钥；
- `decrypt_json(token, workspace=...)` 额外校验密文归属租户，防跨租户串用。
"""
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
_WS_PREFIX = "w1$"


def _derive_key(workspace_code: str | None = None) -> bytes:
    ws = (workspace_code or "").strip()
    info = _INFO if not ws else _INFO + b":" + ws.encode("utf-8")
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=_SALT, info=info)
    return hkdf.derive(settings.APP_SECRET_KEY.encode("utf-8"))


def derive_tenant_key(workspace_code: str, purpose: str = "tenant-secret") -> bytes:
    """按租户 code + 用途派生 32 字节独立密钥（用于签名 / 加密等场景）。"""
    ws = (workspace_code or "default").strip()
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_SALT,
        info=f"{purpose}:{ws}".encode("utf-8"),
    )
    return hkdf.derive(settings.APP_SECRET_KEY.encode("utf-8"))


def encrypt_json(data: dict[str, Any], *, workspace: str | None = None) -> str:
    if not data:
        return ""
    ws = (workspace or "").strip()
    nonce = os.urandom(12)
    plaintext = json.dumps(data, ensure_ascii=False).encode("utf-8")
    ciphertext = AESGCM(_derive_key(ws or None)).encrypt(nonce, plaintext, None)
    encoded = base64.b64encode(nonce + ciphertext).decode("ascii")
    if ws:
        ws_b64 = base64.urlsafe_b64encode(ws.encode("utf-8")).decode("ascii").rstrip("=")
        return f"{_WS_PREFIX}{ws_b64}.{encoded}"
    return encoded


def decrypt_json(token: str, *, workspace: str | None = None) -> dict[str, Any]:
    if not token:
        return {}
    try:
        ws_from_token = ""
        raw_token = token
        if token.startswith(_WS_PREFIX):
            head, raw_token = token[len(_WS_PREFIX):].split(".", 1)
            pad = "=" * (-len(head) % 4)
            ws_from_token = base64.urlsafe_b64decode((head + pad).encode("ascii")).decode("utf-8")
            expected = (workspace or "").strip()
            if expected and expected != ws_from_token:
                raise ValueError(f"密文属于工作空间 {ws_from_token}，不允许在工作空间 {expected} 解密")
        raw = base64.b64decode(raw_token.encode("ascii"))
        nonce, ciphertext = raw[:12], raw[12:]
        plaintext = AESGCM(_derive_key(ws_from_token or None)).decrypt(nonce, ciphertext, None)
        data = json.loads(plaintext.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"凭据解密失败: {exc}") from exc
