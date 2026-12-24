"""最小 5 段 cron 匹配（分 时 日 月 周），供 worker 轮询触发与任务中心计算下次触发时间。"""
from __future__ import annotations

from datetime import datetime, timedelta

_FIELD_RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))


def _match_field(expr: str, value: int, minimum: int, maximum: int) -> bool:
    expr = expr.strip()
    if expr == "*":
        return True
    for part in expr.split(","):
        part = part.strip()
        step = 1
        if "/" in part:
            part, step_str = part.split("/", 1)
            step = int(step_str)
            if step <= 0:
                return False
        if part == "*":
            start, end = minimum, maximum
        elif "-" in part:
            a, b = part.split("-", 1)
            start, end = int(a), int(b)
        else:
            start = end = int(part)
        if start <= value <= end and (value - start) % step == 0:
            return True
    return False


def _parse_field(expr: str, minimum: int, maximum: int) -> set[int]:
    values: set[int] = set()
    for value in range(minimum, maximum + 1):
        if _match_field(expr, value, minimum, maximum):
            values.add(value)
    return values


def validate_cron(expr: str) -> str | None:
    """校验 5 段 cron；合法返回 None，否则返回中文错误信息。"""
    fields = (expr or "").split()
    if len(fields) != 5:
        return "cron 需为 5 段（分 时 日 月 周）"
    for idx, (field, (lo, hi)) in enumerate(zip(fields, _FIELD_RANGES)):
        try:
            for part in field.split(","):
                part = part.strip()
                if not part:
                    raise ValueError
                step = 1
                if "/" in part:
                    part, step_str = part.split("/", 1)
                    step = int(step_str)
                    if step <= 0:
                        raise ValueError
                if part == "*":
                    continue
                if "-" in part:
                    a, b = part.split("-", 1)
                    start, end = int(a), int(b)
                    if start < lo or end > hi or start > end:
                        raise ValueError
                else:
                    value = int(part)
                    if value < lo or value > hi:
                        raise ValueError
        except ValueError:
            return f"第 {idx + 1} 段 cron 表达式非法：{field}"
    return None


def next_fire(expr: str, now: datetime, max_days: int = 370) -> datetime | None:
    """计算 now 之后下一次触发时间（本地时区）；cron 非法或无触发返回 None。"""
    fields = (expr or "").split()
    if len(fields) != 5 or validate_cron(expr):
        return None
    minutes = _parse_field(fields[0], 0, 59)
    hours = _parse_field(fields[1], 0, 23)
    days = _parse_field(fields[2], 1, 31)
    months = _parse_field(fields[3], 1, 12)
    dows = _parse_field(fields[4], 0, 7)
    if not minutes or not hours or not days or not months or not dows:
        return None
    start = (now + timedelta(minutes=1)).replace(second=0, microsecond=0)
    day0 = start.date()
    for offset in range(max_days + 1):
        day = day0 + timedelta(days=offset)
        if day.month not in months or day.day not in days:
            continue
        py_dow = (day.weekday() + 1) % 7  # 0=周日，与 cron_matches 一致
        if py_dow not in dows and not (py_dow == 0 and 7 in dows):
            continue
        for hour in sorted(hours):
            if offset == 0 and hour < start.hour:
                continue
            for minute in sorted(minutes):
                if offset == 0 and hour == start.hour and minute < start.minute:
                    continue
                return datetime(day.year, day.month, day.day, hour, minute)
    return None


def cron_matches(expr: str, dt: datetime) -> bool:
    """判断 dt（应已转 Asia/Shanghai 本地时间）是否匹配 cron 表达式。"""
    fields = (expr or "").split()
    if len(fields) != 5:
        return False
    minute, hour, day, month, dow = fields
    # cron 周：0/7 = 周日；Python weekday(): 周一=0 → 周日=6
    py_dow = (dt.weekday() + 1) % 7
    try:
        return (
            _match_field(minute, dt.minute, 0, 59)
            and _match_field(hour, dt.hour, 0, 23)
            and _match_field(day, dt.day, 1, 31)
            and _match_field(month, dt.month, 1, 12)
            and (_match_field(dow, py_dow, 0, 7) or (py_dow == 0 and _match_field(dow, 7, 0, 7)))
        )
    except ValueError:
        return False
