"""进程心跳：scheduler / worker 定期写入 app_setting，供 CHK-01/13/14 跨形态探测。"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text

from app.db import SessionLocal

KEY_PREFIX = "heartbeat:"


def write_heartbeat(role: str, **extra: Any) -> None:
    payload = {
        "ts": time.time(),
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "pid": os.getpid(),
        **extra,
    }
    db = SessionLocal()
    try:
        db.execute(
            text(
                "INSERT INTO app_setting (key, value_json, remark, updated_at) "
                "VALUES (:key, CAST(:value AS jsonb), :remark, now()) "
                "ON CONFLICT (key) DO UPDATE SET value_json = EXCLUDED.value_json, "
                "remark = EXCLUDED.remark, updated_at = now()"
            ),
            {
                "key": KEY_PREFIX + role,
                "value": json.dumps(payload, ensure_ascii=False),
                "remark": f"{role} heartbeat",
            },
        )
        db.commit()
    finally:
        db.close()


def read_heartbeat(role: str) -> tuple[float | None, dict[str, Any]]:
    """返回 (心跳距今秒数, 心跳载荷)；无记录或字段非法时 age=None。"""
    db = SessionLocal()
    try:
        row = db.execute(
            text("SELECT value_json FROM app_setting WHERE key = :key"),
            {"key": KEY_PREFIX + role},
        ).first()
    finally:
        db.close()
    if row is None:
        return None, {}
    value = row[0]
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            value = {}
    if not isinstance(value, dict):
        return None, {}
    try:
        age = max(0.0, time.time() - float(value.get("ts")))
    except (TypeError, ValueError):
        age = None
    return age, value
