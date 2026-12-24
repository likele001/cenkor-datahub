"""统一响应包：{code, message, data, trace_id}（契约见 datahub-design/06-API契约.md 第 1 节）。"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import Request


def new_trace_id() -> str:
    return uuid.uuid4().hex[:16]


def ok(data: Any = None, message: str = "ok", trace_id: str | None = None) -> dict:
    return {"code": 0, "message": message, "data": data, "trace_id": trace_id or new_trace_id()}


def fail(code: int, message: str, data: Any = None, trace_id: str | None = None) -> dict:
    return {"code": code, "message": message, "data": data, "trace_id": trace_id or new_trace_id()}


def request_trace_id(request: Request) -> str:
    return getattr(request.state, "trace_id", None) or request.headers.get("X-Trace-Id") or new_trace_id()
