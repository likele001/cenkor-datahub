"""请求来源 IP 解析：优先反向代理头，其次 socket 对端（限流/登录锁定/指标鉴权共用）。"""
from __future__ import annotations

from fastapi import Request


def client_ip(request: Request) -> str:
    real = (request.headers.get("x-real-ip") or "").strip()
    if real:
        return real[:64]
    forwarded = (request.headers.get("x-forwarded-for") or "").strip()
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first[:64]
    host = request.client.host if request.client else ""
    return (host or "")[:64]
