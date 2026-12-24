"""P1-5 RedisL2Cache 单元测试（FakeRedis 模拟，不依赖真实 Redis 服务）。"""
from __future__ import annotations

import fnmatch
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.cache_l2 import RedisL2Cache  # noqa: E402


class FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.fail = False
        self.calls = 0

    def _maybe_fail(self) -> None:
        self.calls += 1
        if self.fail:
            raise ConnectionError("fake redis down")

    def get(self, key: str):
        self._maybe_fail()
        return self.store.get(key)

    def setex(self, key: str, ttl: int, value: str):
        self._maybe_fail()
        self.store[key] = value
        self.ttls[key] = ttl
        return True

    def scan_iter(self, match: str = "*", count: int = 200):
        self._maybe_fail()
        for k in list(self.store):
            if fnmatch.fnmatch(k, match):
                yield k

    def delete(self, *keys: str):
        self._maybe_fail()
        n = 0
        for k in keys:
            if k in self.store:
                del self.store[k]
                self.ttls.pop(k, None)
                n += 1
        return n

    def ping(self):
        self._maybe_fail()
        return True


def test_set_get_roundtrip_and_prefix():
    fake = FakeRedis()
    a = RedisL2Cache(prefix="ns:", client=fake)
    assert a.set_json("k1", {"rows": [1, 2], "s": "中文"}, ttl=120) is True
    assert a.get_json("k1") == {"rows": [1, 2], "s": "中文"}
    assert fake.ttls["ns:k1"] == 120
    # 不同业务前缀互不影响
    b = RedisL2Cache(prefix="other:", client=fake)
    assert b.get_json("k1") is None


def test_delete_prefix_scans_and_deletes_only_matching():
    fake = FakeRedis()
    c = RedisL2Cache(prefix="ns:", client=fake)
    c.set_json("m:foo:v1:aaa", {"v": 1}, 60)
    c.set_json("m:foo:v1:bbb", {"v": 1}, 60)
    c.set_json("m:bar:v1:ccc", {"v": 1}, 60)
    c.set_json("mlist::", {"items": []}, 60)
    deleted = c.delete_prefix("m:foo:")
    assert deleted == 2
    assert c.get_json("m:bar:v1:ccc") == {"v": 1}
    assert c.get_json("mlist::") == {"items": []}


def test_fail_open_and_cooldown_recovery():
    fake = FakeRedis()
    c = RedisL2Cache(prefix="ns:", cooldown_seconds=0.2, client=fake)
    c.set_json("k", 1, 10)
    fake.fail = True
    assert c.get_json("k") is None
    assert c.set_json("k", 2, 10) is False
    assert c.ping() is False
    calls_after_fail = fake.calls
    # 冷却期内不再访问 Redis
    assert c.get_json("k") is None
    assert fake.calls == calls_after_fail
    time.sleep(0.25)
    fake.fail = False
    assert c.get_json("k") == 1


def test_disabled_without_url_and_client():
    c = RedisL2Cache(url="", prefix="ns:")
    assert c.enabled is False
    assert c.get_json("k") is None
    assert c.set_json("k", 1, 10) is False
    assert c.delete_prefix("k") == 0
