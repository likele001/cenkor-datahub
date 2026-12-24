"""最小冒烟：不依赖数据库，验证应用可导入、核心路由可用。

用法（容器内，PYTHONPATH=backend）：
    python scripts/smoke.py
退出码 0 = 通过。
"""
from __future__ import annotations

import sys


def main() -> int:
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)

    health = client.get("/api/v1/health")
    assert health.status_code == 200, health.text
    body = health.json()
    assert body["code"] == 0 and body["data"]["status"] == "ok", body
    print("HEALTH ok", body["data"]["version"])

    deep = client.get("/api/v1/health/deep")
    payload = deep.json()["data"]
    assert len(payload["checks"]) == 16, payload
    assert deep.status_code in (200, 503), deep.status_code
    ok_count = sum(1 for c in payload["checks"].values() if c["ok"])
    pending = sum(1 for c in payload["checks"].values() if c["detail"] == "not_implemented")
    print(f"DEEP status={deep.status_code} all_ok={payload['all_ok']} ok={ok_count}/16 pending={pending}")

    trace = client.get("/api/v1/health")
    assert trace.headers.get("X-Trace-Id"), "缺少 X-Trace-Id 响应头"
    print("TRACE ok", trace.headers["X-Trace-Id"])

    print("SMOKE PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
