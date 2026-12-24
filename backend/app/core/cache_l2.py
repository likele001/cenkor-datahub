"""通用 Redis L2 共享缓存封装（P1-5）。

特性：
- JSON 序列化，key 统一加业务前缀，支持按逻辑前缀非阻塞失效（SCAN + 批量 DEL）；
- 懒加载 redis 客户端（未安装 redis 包或未配置 URL 时不影响 memory 模式）；
- Redis 异常自动熔断冷却并降级本地 L1，绝不让缓存故障拖垮业务查询。
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)


class RedisL2Cache:
    def __init__(
        self,
        url: str = "",
        *,
        prefix: str = "datahub:mcache:v1:",
        timeout_ms: int = 300,
        cooldown_seconds: float = 5.0,
        client: Any = None,
    ) -> None:
        self.url = (url or "").strip()
        self.prefix = prefix or "datahub:mcache:v1:"
        self.timeout_seconds = max(0.05, int(timeout_ms or 300) / 1000.0)
        self.cooldown_seconds = max(0.1, float(cooldown_seconds))
        self._client = client
        self._client_built = client is not None
        self._lock = threading.RLock()
        self._cooldown_until = 0.0
        self._last_error_log = 0.0
        self.hits = 0
        self.errors = 0

    @property
    def enabled(self) -> bool:
        return bool(self.url or self._client is not None)

    def _redis(self) -> Any | None:
        if not self.enabled:
            return None
        with self._lock:
            if time.monotonic() < self._cooldown_until:
                return None
            if not self._client_built:
                import redis  # noqa: PLC0415 - 延迟导入，可选依赖

                self._client = redis.Redis.from_url(
                    self.url,
                    socket_timeout=self.timeout_seconds,
                    socket_connect_timeout=self.timeout_seconds,
                    decode_responses=True,
                )
                self._client_built = True
            return self._client

    def _on_error(self, exc: Exception, op: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._cooldown_until = now + self.cooldown_seconds
            self.errors += 1
            if now - self._last_error_log >= 30.0:
                self._last_error_log = now
                logger.warning(
                    "[cache-l2] Redis %s 异常，%.1fs 内降级本地缓存: %s",
                    op, self.cooldown_seconds, exc,
                )

    def _full_key(self, key: str) -> str:
        return f"{self.prefix}{key}"

    def get_json(self, key: str) -> Any | None:
        r = self._redis()
        if r is None:
            return None
        try:
            raw = r.get(self._full_key(key))
            if raw is None:
                return None
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8")
            value = json.loads(raw)
            self.hits += 1
            return value
        except Exception as exc:  # noqa: BLE001
            self._on_error(exc, "GET")
            return None

    def set_json(self, key: str, value: Any, ttl: int) -> bool:
        r = self._redis()
        if r is None:
            return False
        try:
            payload = json.dumps(value, ensure_ascii=False, default=str)
            r.setex(self._full_key(key), max(1, int(ttl)), payload)
            return True
        except Exception as exc:  # noqa: BLE001
            self._on_error(exc, "SETEX")
            return False

    def delete_prefix(self, prefix: str = "") -> int:
        r = self._redis()
        if r is None:
            return 0
        deleted = 0
        try:
            match = f"{self.prefix}{prefix}*"
            batch: list[str] = []
            for k in r.scan_iter(match=match, count=200):
                batch.append(k)
                if len(batch) >= 200:
                    deleted += int(r.delete(*batch) or 0)
                    batch.clear()
            if batch:
                deleted += int(r.delete(*batch) or 0)
            return deleted
        except Exception as exc:  # noqa: BLE001
            self._on_error(exc, "DEL")
            return deleted

    def ping(self) -> bool:
        r = self._redis()
        if r is None:
            return False
        try:
            return bool(r.ping())
        except Exception as exc:  # noqa: BLE001
            self._on_error(exc, "PING")
            return False
