"""进程内滑动窗口限流（C-03）：按桶 + 来源 IP 计数，超限返回 retry_after 秒。"""
from __future__ import annotations

import math
import threading
import time
from collections import deque


class RateLimiter:
    def __init__(self, max_keys: int = 5000) -> None:
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}
        self._max_keys = max_keys

    def check(self, key: str, limit: int, window_seconds: float = 60.0, now: float | None = None) -> tuple[bool, int]:
        """返回 (是否允许, 超限时建议重试秒数)。limit<=0 视为不限制。"""
        if limit <= 0:
            return True, 0
        current = time.monotonic() if now is None else float(now)
        cutoff = current - window_seconds
        with self._lock:
            dq = self._hits.get(key)
            if dq is None:
                dq = deque()
                self._hits[key] = dq
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry = max(1, int(math.ceil(dq[0] + window_seconds - current)))
                return False, retry
            dq.append(current)
            if len(self._hits) > self._max_keys:
                self._prune_locked(cutoff)
            return True, 0

    def _prune_locked(self, cutoff: float) -> None:
        stale = [k for k, dq in self._hits.items() if not dq or dq[-1] <= cutoff]
        for k in stale:
            self._hits.pop(k, None)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


LIMITER = RateLimiter()
