"""扩展授权闸门：把 manifest.license_required 从「标记」变成「运行时可校验」。

为什么本地判定就够用：
Hub 是扩展包的唯一正规发放入口，两条下载路径的准入条件不同——
- 免费包 GET /store/cloud/public/packages/{key}：要求该应用定价为 free；
- 付费包 GET /store/cloud/packages/{key}?license_key=…：要求授权码有效、可绑定实例。
也就是说「这个包是从 Hub 装进来的」这件事本身，已经由 Hub 在下载那一刻判定过授权。
本模块只把这份判定结果缓存在 app_setting（键 ``license.ext.<app_key>``），
加载与启用时读本地缓存，不实时回源，断网不影响已授权实例。

判定顺序（见 :func:`evaluate`）：
1. 有记录、状态有效、未过期 → 放行；
2. ``manifest.license_required`` 为假 → 放行（开源核心自带、不单独授权的扩展）；
3. 其余拒绝——手工拷进 ``backend/extensions/`` 的闭源扩展拿不到记录，
   这一步就是挡转手的那一刀。

存量宽限：本次收紧上线前已经 enabled 的扩展写入 ``status=grandfathered`` 记录，
不打断在跑的业务；新装、重新启用一律要求正规来源。
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models.rbac import AppSetting

logger = logging.getLogger("datahub.license")

KEY_PREFIX = "license.ext."
# 视为「已授权」的状态：active=付费授权码换来的凭证，free=Hub 免费包，
# grandfathered=收紧前的存量安装
GRANTED_STATUS = {"active", "free", "grandfathered"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _setting_key(app_key: str) -> str:
    return f"{KEY_PREFIX}{app_key}"


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def get_grant(db: Session, app_key: str) -> dict[str, Any] | None:
    row = db.query(AppSetting).filter(AppSetting.key == _setting_key(app_key)).first()
    if row is None:
        return None
    return dict(row.value_json or {}) or None


def put_grant(db: Session, app_key: str, **fields: Any) -> dict[str, Any]:
    """写授权缓存（调用方负责 commit）。"""
    data = get_grant(db, app_key) or {}
    data.update({k: v for k, v in fields.items() if v is not None})
    data["app_key"] = app_key
    data["updated_at"] = _now().isoformat()
    row = db.query(AppSetting).filter(AppSetting.key == _setting_key(app_key)).first()
    if row is None:
        db.add(AppSetting(key=_setting_key(app_key), value_json=data, remark=f"扩展授权 {app_key}"))
    else:
        row.value_json = data
    db.flush()
    return data


def evaluate(app_key: str, license_required: bool, grant: dict[str, Any] | None) -> tuple[bool, str]:
    """纯函数判定：返回 (是否放行, 原因)。"""
    if grant:
        status = str(grant.get("status") or "").lower()
        expires = _parse_dt(grant.get("expires_at"))
        if status in GRANTED_STATUS and (expires is None or expires > _now()):
            source = str(grant.get("source") or status)
            return True, f"已授权（{source}）"
        if expires is not None and expires <= _now():
            return False, f"扩展「{app_key}」的授权已于 {expires.date().isoformat()} 到期，续期后重新启用即可"
        return False, f"扩展「{app_key}」的授权状态为 {status or '未知'}，不可用"

    if not license_required:
        return True, "该扩展无需单独授权"

    return False, (
        f"扩展「{app_key}」属于商业扩展，本实例没有它的授权记录。"
        "请在「应用市场」安装（免费包直接装，付费包需填授权码），"
        "手工拷入 backend/extensions 的扩展目录不会被启用"
    )


def check(app_key: str, license_required: bool) -> tuple[bool, str]:
    """加载/启用前的授权判定。

    数据库不可用时放行并告警：数据库抖动不该把整站扩展一起停掉，
    授权是「来源合规」的闸门，不是可用性单点。
    """
    try:
        db = SessionLocal()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[license] 跳过授权校验（无法连接数据库）：%s", exc)
        return True, ""
    try:
        return evaluate(app_key, license_required, get_grant(db, app_key))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[license] 跳过授权校验（读取失败）：%s", exc)
        return True, ""
    finally:
        db.close()


def status_of(db: Session, app_key: str) -> dict[str, Any]:
    """给管理端展示：授权记录 + 判定结果。"""
    grant = get_grant(db, app_key) or {}
    return {
        "app_key": app_key,
        "status": grant.get("status") or "",
        "source": grant.get("source") or "",
        "license_key": grant.get("license_key") or "",
        "expires_at": grant.get("expires_at") or "",
        "activated_at": grant.get("activated_at") or "",
        "updated_at": grant.get("updated_at") or "",
    }

# ── 到期巡检 ────────────────────────────────────────────────────────────────

WATCHDOG_KEY = "license.watchdog"
DIGEST_KEY = "license.digest"
EXPIRING_DAYS = 30


def _put_setting(db: Session, key: str, value: dict[str, Any]) -> None:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if row is None:
        db.add(AppSetting(key=key, value_json=value, remark="license"))
    else:
        row.value_json = value


def days_left(grant: dict[str, Any] | None) -> int | None:
    """授权剩余天数；无到期时间（免费包/宽限）返回 None。"""
    if not grant:
        return None
    expires = _parse_dt(grant.get("expires_at"))
    if expires is None:
        return None
    return (expires - _now()).days


def expiring_digest(db: Session, days: int = EXPIRING_DAYS) -> list[dict[str, Any]]:
    """列出 days 天内到期（含已过期）的扩展授权。"""
    rows = db.query(AppSetting).filter(AppSetting.key.like(f"{KEY_PREFIX}%")).all()
    out: list[dict[str, Any]] = []
    for row in rows:
        data = dict(row.value_json or {})
        expires = _parse_dt(data.get("expires_at"))
        if expires is None:
            continue
        left = (expires - _now()).days
        if left > days and left >= 0:
            continue
        out.append(
            {
                "app_key": str(data.get("app_key") or row.key[len(KEY_PREFIX):]),
                "license_key": str(data.get("license_key") or ""),
                "expires_at": str(data.get("expires_at") or ""),
                "days_left": left,
                "expired": left < 0,
            }
        )
    return sorted(out, key=lambda x: x["days_left"])


def scan_expiring(days: int = EXPIRING_DAYS) -> list[dict[str, Any]]:
    """巡检一轮：把结果写进 app_setting（license.digest），并落日志。"""
    db = SessionLocal()
    try:
        items = expiring_digest(db, days)
        _put_setting(
            db,
            DIGEST_KEY,
            {
                "checked_at": _now().isoformat(timespec="seconds"),
                "days": days,
                "total": len(items),
                "items": items,
            },
        )
        db.commit()
        if items:
            expired = [i["app_key"] for i in items if i["expired"]]
            soon = [f"{i['app_key']}({i['days_left']}天)" for i in items if not i["expired"]]
            logger.warning(
                "[license] 授权到期巡检：已过期 %s；%d 天内到期 %s",
                expired or "无",
                days,
                soon or "无",
            )
        else:
            logger.info("[license] 授权到期巡检：%d 天内没有到期项", days)
        return items
    finally:
        db.close()


_WATCHDOG_STARTED = False


def _watchdog_loop(interval_hours: int) -> None:
    time.sleep(90)  # 避开启动高峰
    while True:
        try:
            scan_expiring()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[license] 到期巡检失败：%s", exc)
        time.sleep(max(1, interval_hours) * 3600)


def start_watchdog(interval_hours: int = 24) -> None:
    """进程内每日巡检线程（幂等，重复调用只起一个）。"""
    global _WATCHDOG_STARTED
    if _WATCHDOG_STARTED:
        return
    _WATCHDOG_STARTED = True
    threading.Thread(
        target=_watchdog_loop, args=(interval_hours,), daemon=True, name="license-watchdog"
    ).start()
    logger.info("[license] 授权到期巡检已启动（每 %s 小时一轮）", interval_hours)
