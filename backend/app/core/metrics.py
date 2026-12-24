"""进程内 Prometheus 指标注册表（C-01）：计数器与直方图，无第三方依赖。

指标命名统一 `datahub_` 前缀；输出为 Prometheus 文本格式 0.0.4。
"""
from __future__ import annotations

import math
import threading
from collections import defaultdict
from typing import Iterable

BUCKETS: tuple[float, ...] = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


def escape_label(value: object) -> str:
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _format_value(value: float) -> str:
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "+Inf" if value > 0 else "-Inf"
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.9g}"


def _labels(labels: dict[str, object]) -> str:
    if not labels:
        return ""
    inner = ",".join(f'{k}="{escape_label(v)}"' for k, v in sorted(labels.items()))
    return "{" + inner + "}"


def _key(labels: dict[str, object]) -> tuple[tuple[str, str], ...]:
    return tuple((k, str(v)) for k, v in sorted(labels.items()))


class MetricsRegistry:
    """线程安全的极简指标注册表：counter / histogram。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._meta: dict[str, tuple[str, str]] = {}
        self._counters: dict[tuple[str, tuple], float] = defaultdict(float)
        self._histograms: dict[tuple[str, tuple], list] = {}

    def _ensure_meta(self, name: str, mtype: str, help_text: str) -> None:
        if name not in self._meta:
            self._meta[name] = (mtype, help_text)

    def inc(self, name: str, help_text: str, amount: float = 1.0, **labels: object) -> None:
        with self._lock:
            self._ensure_meta(name, "counter", help_text)
            self._counters[(name, _key(labels))] += float(amount)

    def observe(self, name: str, help_text: str, value: float, **labels: object) -> None:
        with self._lock:
            self._ensure_meta(name, "histogram", help_text)
            entry = self._histograms.get((name, _key(labels)))
            if entry is None:
                entry = [[0] * len(BUCKETS), 0.0, 0]
                self._histograms[(name, _key(labels))] = entry
            v = max(0.0, float(value))
            entry[1] += v
            entry[2] += 1
            for idx, bound in enumerate(BUCKETS):
                if v <= bound:
                    entry[0][idx] += 1
                    break

    def render(self) -> str:
        lines: list[str] = []
        with self._lock:
            meta = dict(self._meta)
            counters = dict(self._counters)
            histograms = {k: [list(v[0]), v[1], v[2]] for k, v in self._histograms.items()}
        for name in sorted(meta):
            mtype, help_text = meta[name]
            if mtype == "counter":
                series = [(k[1], v) for k, v in counters.items() if k[0] == name]
                if not series:
                    continue
                lines.append(f"# HELP {name} {help_text}")
                lines.append(f"# TYPE {name} counter")
                for label_tuple, value in sorted(series):
                    lines.append(f"{name}{_labels(dict(label_tuple))} {_format_value(value)}")
            elif mtype == "histogram":
                series = [(k[1], v) for k, v in histograms.items() if k[0] == name]
                if not series:
                    continue
                lines.append(f"# HELP {name} {help_text}")
                lines.append(f"# TYPE {name} histogram")
                for label_tuple, (bucket_counts, total, count) in sorted(series):
                    base = dict(label_tuple)
                    cumulative = 0
                    for idx, bound in enumerate(BUCKETS):
                        cumulative += bucket_counts[idx]
                        labels = {**base, "le": _format_value(bound)}
                        lines.append(f"{name}_bucket{_labels(labels)} {cumulative}")
                    labels = {**base, "le": "+Inf"}
                    lines.append(f"{name}_bucket{_labels(labels)} {count}")
                    lines.append(f"{name}_sum{_labels(base)} {_format_value(total)}")
                    lines.append(f"{name}_count{_labels(base)} {count}")
        return "\n".join(lines) + ("\n" if lines else "")

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
            self._histograms.clear()


REGISTRY = MetricsRegistry()

HTTP_REQUESTS = "datahub_http_requests_total"
HTTP_REQUESTS_HELP = "Total HTTP requests handled by the DataHub API."
HTTP_DURATION = "datahub_http_request_duration_seconds"
HTTP_DURATION_HELP = "HTTP request duration in seconds."


def record_http_request(method: str, path: str, status: int, duration: float) -> None:
    REGISTRY.inc(HTTP_REQUESTS, HTTP_REQUESTS_HELP, method=method, path=path, status=str(status))
    REGISTRY.observe(HTTP_DURATION, HTTP_DURATION_HELP, duration, method=method, path=path)


def render_gauges(
    name: str,
    help_text: str,
    samples: Iterable[tuple[dict[str, object], float | int | None]],
) -> str:
    """把一组 gauge 样本渲染为 Prometheus 文本；None 值跳过。"""
    rows = [(labels, value) for labels, value in samples if value is not None]
    if not rows:
        return ""
    lines = [f"# HELP {name} {help_text}", f"# TYPE {name} gauge"]
    for labels, value in rows:
        lines.append(f"{name}{_labels(labels)} {_format_value(float(value))}")
    return "\n".join(lines) + "\n"
