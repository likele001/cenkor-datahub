"""CDC 批次辅助：按 row op 拆分插入/删除、字段映射与事件延迟计算（P1-6）。"""
from __future__ import annotations

import time
from typing import Any, Sequence


def split_batch_rows(
    rows: Sequence[dict[str, Any]], ops: Sequence[str] | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把一批 CDC 行拆成 (upserts, deletes)；

    ops 与 rows 等长，缺省或长度不足按 upsert 处理，兼容既有 full/incremental 批次。
    """
    if not ops:
        return list(rows), []
    upserts: list[dict[str, Any]] = []
    deletes: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        op = str(ops[idx] if idx < len(ops) else "upsert").lower()
        if op in ("delete", "d"):
            deletes.append(row)
        else:
            upserts.append(row)
    return upserts, deletes


def map_batch_rows(
    rows: Sequence[dict[str, Any]], field_mapping: dict[str, str] | None
) -> list[dict[str, Any]]:
    mapping = field_mapping or {}
    if not mapping:
        return [dict(r) for r in rows]
    return [{mapping.get(k, k): v for k, v in row.items()} for row in rows]


def batch_lag_seconds(meta: dict[str, Any] | None, now_epoch: float | None = None) -> int:
    """按事件时间戳（秒或毫秒）估算端到端延迟；无法判断时返回 0。"""
    if not meta:
        return 0
    raw = meta.get("event_ts")
    if raw is None:
        return 0
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0
    if value <= 0:
        return 0
    # Kafka 毫秒时间戳 / MySQL binlog 秒级时间戳
    if value > 1e11:
        value = value / 1000.0
    now_value = now_epoch if now_epoch is not None else time.time()
    delta = now_value - value
    return max(0, int(delta)) if delta > 0 else 0
