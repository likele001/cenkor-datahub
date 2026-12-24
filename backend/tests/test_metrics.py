"""Prometheus 指标注册表与渲染。"""
from __future__ import annotations

from app.core.metrics import (
    BUCKETS,
    HTTP_DURATION,
    HTTP_REQUESTS,
    MetricsRegistry,
    escape_label,
    record_http_request,
    render_gauges,
)


def test_counter_and_histogram_render_prometheus_text():
    registry = MetricsRegistry()
    registry.inc("demo_requests_total", "Total demo requests.", method="GET", path="/x")
    registry.inc("demo_requests_total", "Total demo requests.", 2, method="GET", path="/x")
    registry.observe("demo_duration_seconds", "Demo latency.", 0.03, method="GET", path="/x")
    registry.observe("demo_duration_seconds", "Demo latency.", 2.0, method="GET", path="/x")
    text = registry.render()
    assert "# HELP demo_requests_total Total demo requests." in text
    assert "# TYPE demo_requests_total counter" in text
    assert 'demo_requests_total{method="GET",path="/x"} 3' in text
    assert "# TYPE demo_duration_seconds histogram" in text
    assert 'demo_duration_seconds_count{method="GET",path="/x"} 2' in text
    assert 'demo_duration_seconds_sum{method="GET",path="/x"} 2.03' in text
    # 0.03 落在 0.05 桶，2.0 落在 2.5 桶
    lines = text.splitlines()
    assert any(line.startswith('demo_duration_seconds_bucket{le="0.05",method="GET",path="/x"}') and line.endswith(" 1") for line in lines)
    assert any(line.startswith('demo_duration_seconds_bucket{le="2.5",method="GET",path="/x"}') and line.endswith(" 2") for line in lines)
    inf_line = [line for line in lines if line.startswith('demo_duration_seconds_bucket{le="+Inf",method="GET",path="/x"}')]
    assert inf_line and inf_line[0].endswith(" 2")
    assert len(BUCKETS) >= 10


def test_label_escaping_and_gauges():
    assert escape_label('a"b\\c\nd') == 'a\\"b\\\\c\\nd'
    text = render_gauges(
        "demo_up",
        "Demo up.",
        [({"component": "postgres"}, 1), ({"component": "missing"}, None)],
    )
    assert "# TYPE demo_up gauge" in text
    assert 'demo_up{component="postgres"} 1' in text
    assert "missing" not in text
    assert render_gauges("demo_empty", "Empty.", []) == ""


def test_record_http_request_populates_global_registry():
    from app.core.metrics import REGISTRY

    REGISTRY.reset()
    record_http_request("GET", "/api/v1/health", 200, 0.012)
    text = REGISTRY.render()
    assert HTTP_REQUESTS in text
    assert HTTP_DURATION in text
    assert 'path="/api/v1/health"' in text
    REGISTRY.reset()
