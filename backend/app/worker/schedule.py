"""调度增强（C-05）纯函数：重试退避、补数日期区间、DAG 依赖环检测。"""
from __future__ import annotations

from datetime import date, timedelta

DEFAULT_MAX_RETRIES = 3
DEFAULT_RETRY_BACKOFF_SEC = 5
DEFAULT_TIMEOUT_SEC = 3600
RETRY_DELAY_CAP_SEC = 300.0


def resolve_retry_delays(
    max_retries: int,
    backoff_sec: int,
    cap: float = RETRY_DELAY_CAP_SEC,
) -> tuple[float, ...]:
    """指数退避：backoff, backoff*2, backoff*4 ... 单次等待不超过 cap 秒。"""
    retries = max(int(max_retries or 0), 0)
    if retries <= 0:
        return ()
    base = max(float(backoff_sec or 0), 0.0)
    if base <= 0:
        return tuple(0.0 for _ in range(retries))
    return tuple(min(base * (2 ** idx), cap) for idx in range(retries))


def parse_iso_date(value: str | None) -> date | None:
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None


def backfill_dates(start: date, end: date, max_days: int = 366) -> list[date]:
    if end < start:
        raise ValueError("结束日期不能早于开始日期")
    days = (end - start).days + 1
    if max_days > 0 and days > max_days:
        raise ValueError(f"补数区间过长（{days} 天），单次最多 {max_days} 天")
    return [start + timedelta(days=offset) for offset in range(days)]


def has_dependency_cycle(edges: dict[int, set[int]]) -> bool:
    """edges: job_id -> 其依赖的上游 job_id 集合；存在环返回 True。"""
    state: dict[int, int] = {}

    def visit(node: int) -> bool:
        current = state.get(node, 0)
        if current == 1:
            return True
        if current == 2:
            return False
        state[node] = 1
        for upstream in edges.get(node, ()):
            if visit(upstream):
                return True
        state[node] = 2
        return False

    return any(visit(node) for node in list(edges))
