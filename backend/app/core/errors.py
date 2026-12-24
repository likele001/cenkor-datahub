"""业务异常：由 main.py 统一转成契约错误包。"""
from __future__ import annotations

from typing import Any


class ApiError(Exception):
    def __init__(self, http_status: int, error: str, message: str, extra: dict[str, Any] | None = None):
        super().__init__(message)
        self.http_status = http_status
        self.error = error
        self.message = message
        self.extra = extra or {}

    def data(self) -> dict[str, Any]:
        return {"error": self.error, **self.extra}
