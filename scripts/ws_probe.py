"""WebSocket 探针：验证 /api/ws 升级握手与 ping/pong（CHK-12 独立脚本）。

用法：
    python scripts/ws_probe.py ws://127.0.0.1/api/ws?token=<JWT>
    python scripts/ws_probe.py wss://datahub.example.com/api/ws?token=<JWT> --timeout 5
退出码 0 = 升级成功且收到服务端 connected/pong 帧。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import socket
import ssl
import struct
import sys
from urllib.parse import urlsplit


def _masked_text_frame(payload: bytes) -> bytes:
    mask = os.urandom(4)
    header = bytes([0x81])
    length = len(payload)
    if length < 126:
        header += bytes([0x80 | length])
    elif length < 65536:
        header += bytes([0x80 | 126]) + struct.pack("!H", length)
    else:
        header += bytes([0x80 | 127]) + struct.pack("!Q", length)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return header + mask + masked


def _read_frame(sock: socket.socket, buf: bytes = b"") -> tuple[bytes, bytes]:
    """读取一个服务端帧（未掩码），返回 (payload, 剩余缓冲)。"""
    data = bytearray(buf)
    while len(data) < 2:
        chunk = sock.recv(4096)
        if not chunk:
            return b"", b""
        data.extend(chunk)
    length = data[1] & 0x7F
    offset = 2
    if length == 126:
        while len(data) < 4:
            data.extend(sock.recv(4096))
        length = struct.unpack("!H", bytes(data[2:4]))[0]
        offset = 4
    elif length == 127:
        while len(data) < 10:
            data.extend(sock.recv(4096))
        length = struct.unpack("!Q", bytes(data[2:10]))[0]
        offset = 10
    while len(data) < offset + length:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data.extend(chunk)
    return bytes(data[offset : offset + length]), bytes(data[offset + length :])


def probe(url: str, timeout: float, token: str | None) -> int:
    parts = urlsplit(url)
    if parts.scheme not in ("ws", "wss"):
        print(f"不支持的 scheme：{parts.scheme}（需 ws/wss）")
        return 2
    secure = parts.scheme == "wss"
    host = parts.hostname or "127.0.0.1"
    port = parts.port or (443 if secure else 80)
    path = parts.path or "/api/ws"
    if parts.query:
        path += "?" + parts.query
    elif token:
        path += "?token=" + token

    key = base64.b64encode(os.urandom(16)).decode()
    host_header = host if parts.port is None else f"{host}:{port}"
    request = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host_header}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n\r\n"
    )
    sock = socket.create_connection((host, port), timeout=timeout)
    try:
        if secure:
            sock = ssl._create_unverified_context().wrap_socket(sock, server_hostname=host)
        sock.sendall(request.encode())
        raw = b""
        while b"\r\n\r\n" not in raw:
            chunk = sock.recv(4096)
            if not chunk:
                break
            raw += chunk
        head, _, rest = raw.partition(b"\r\n\r\n")
        status_line = head.decode("latin-1", "replace").splitlines()[0] if head else ""
        if " 101 " not in status_line:
            print(f"WS UPGRADE FAILED: {status_line!r}")
            return 1
        print(f"WS UPGRADE OK: {status_line}")

        welcome, rest = _read_frame(sock, rest)
        print(f"WS RECV: {welcome.decode('utf-8', 'replace')}")
        sock.sendall(_masked_text_frame(json.dumps({"type": "ping"}).encode()))
        pong, _ = _read_frame(sock, rest)
        text = pong.decode("utf-8", "replace")
        print(f"WS RECV: {text}")
        if '"pong"' in text:
            print("WS PROBE PASSED")
            return 0
        print("WS PROBE FAILED: 未收到 pong")
        return 1
    finally:
        sock.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Cenkor DataHub WebSocket 探针")
    parser.add_argument("url", help="ws:// 或 wss:// 地址，例如 ws://127.0.0.1/api/ws?token=...")
    parser.add_argument("--token", default=None, help="未在 URL 中携带 token 时补充 ?token=")
    parser.add_argument("--timeout", type=float, default=5.0)
    args = parser.parse_args()
    return probe(args.url, args.timeout, args.token)


if __name__ == "__main__":
    sys.exit(main())
