"""可观测性接口：鉴权规则与 /metrics 输出、健康检查不退化。"""
from __future__ import annotations

from fastapi.testclient import TestClient
from starlette.requests import Request

from app.api.v1 import observability
from app.config import settings
from app.main import app


def _request(client=("8.8.8.8", 12345), headers: dict[str, str] | None = None) -> Request:
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/metrics",
        "headers": raw_headers,
        "client": client,
        "scheme": "http",
        "server": ("testserver", 80),
        "query_string": b"",
    }
    return Request(scope)


def test_metrics_authorized_internal_ip():
    assert observability.metrics_authorized(_request(("127.0.0.1", 1))) is True
    assert observability.metrics_authorized(_request(("10.0.0.5", 1))) is True


def test_metrics_authorized_external_requires_token(monkeypatch):
    monkeypatch.setattr(settings, "METRICS_TOKEN", "s3cret")
    assert observability.metrics_authorized(_request(("8.8.8.8", 1))) is False
    assert observability.metrics_authorized(_request(("8.8.8.8", 1), {"authorization": "Bearer s3cret"})) is True
    assert observability.metrics_authorized(_request(("8.8.8.8", 1), {"x-metrics-token": "s3cret"})) is True
    assert observability.metrics_authorized(_request(("8.8.8.8", 1), {"authorization": "Bearer wrong"})) is False


def test_metrics_endpoint_returns_prometheus_text(monkeypatch):
    monkeypatch.setattr(settings, "METRICS_TOKEN", "")
    monkeypatch.setattr(settings, "METRICS_ENABLED", True)
    monkeypatch.setattr(
        observability,
        "collect_metrics_text",
        lambda: "# HELP datahub_up API process is up.\n# TYPE datahub_up gauge\ndatahub_up 1\n",
    )
    client = TestClient(app, client=("127.0.0.1", 54321))
    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain")
    assert "# HELP datahub_up" in resp.text
    api_resp = client.get("/api/v1/system/metrics")
    assert api_resp.status_code == 200
    assert "datahub_up 1" in api_resp.text


def test_metrics_endpoint_rejects_external_without_token(monkeypatch):
    monkeypatch.setattr(settings, "METRICS_TOKEN", "s3cret")
    monkeypatch.setattr(settings, "METRICS_ENABLED", True)
    monkeypatch.setattr(observability, "collect_metrics_text", lambda: "datahub_up 1\n")
    client = TestClient(app, client=("8.8.8.8", 54321))
    resp = client.get("/metrics")
    assert resp.status_code == 403
    assert client.get("/metrics?token=s3cret").status_code == 200


def test_metrics_disabled_returns_404(monkeypatch):
    monkeypatch.setattr(settings, "METRICS_ENABLED", False)
    client = TestClient(app, client=("127.0.0.1", 54321))
    resp = client.get("/metrics")
    assert resp.status_code == 404


def test_health_endpoint_ok():
    client = TestClient(app, client=("127.0.0.1", 54321))
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["code"] == 0
    assert payload["data"]["status"] == "ok"
    assert payload["data"]["version"] == settings.version
