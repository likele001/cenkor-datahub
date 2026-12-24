"""同步任务告警（C-02）：失败/部分失败通知、恢复通知、静默窗与 sync_alert 落库。

通知通道优先级：
1. `sync.alert.webhook_url`（app_setting，核心自有）
2. 环境变量 SYNC_ALERT_WEBHOOK_URL
3. 复用 `alert.channels`（dashboard-studio 同一份 webhook 配置），按 `sync.alert.channels` 过滤（为空表示全部）
"""
from __future__ import annotations

import json
import logging
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings
from app.core.notify import build_variables, dispatch_channels
from app.models.rbac import AppSetting
from app.models.sync import SyncAlert, SyncJob, SyncRun

logger = logging.getLogger("datahub.alerting")

SYNC_ALERT_ENABLED_KEY = "sync.alert.enabled"
SYNC_ALERT_SILENCE_KEY = "sync.alert.silence_min"
SYNC_ALERT_WEBHOOK_KEY = "sync.alert.webhook_url"
SYNC_ALERT_CHANNELS_KEY = "sync.alert.channels"
DEFAULT_SILENCE_MIN = 30


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _get_setting(db: Session, key: str) -> Any:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if row is None:
        return None
    value = row.value_json or {}
    if isinstance(value, dict) and "value" in value:
        return value["value"]
    return value


def _parse_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text_value = str(value).strip().lower()
    if text_value in ("1", "true", "yes", "on"):
        return True
    if text_value in ("0", "false", "no", "off"):
        return False
    return default


def get_alert_config(db: Session) -> dict[str, Any]:
    enabled = _parse_bool(_get_setting(db, SYNC_ALERT_ENABLED_KEY), bool(settings.SYNC_ALERT_ENABLED))
    raw_silence = _get_setting(db, SYNC_ALERT_SILENCE_KEY)
    try:
        silence_min = int(raw_silence) if raw_silence is not None else int(settings.SYNC_ALERT_SILENCE_MIN)
    except (TypeError, ValueError):
        silence_min = DEFAULT_SILENCE_MIN
    if silence_min < 0:
        silence_min = DEFAULT_SILENCE_MIN
    webhook = str(_get_setting(db, SYNC_ALERT_WEBHOOK_KEY) or settings.SYNC_ALERT_WEBHOOK_URL or "").strip()
    channels_raw = _get_setting(db, SYNC_ALERT_CHANNELS_KEY)
    if isinstance(channels_raw, str):
        channels = [c.strip() for c in channels_raw.split(",") if c.strip()]
    elif isinstance(channels_raw, list):
        channels = [str(c).strip() for c in channels_raw if str(c).strip()]
    else:
        channels = []
    return {
        "enabled": enabled,
        "silence_min": silence_min,
        "webhook_url": webhook,
        "channels": channels,
    }


def _legacy_channel_map(db: Session) -> dict[str, str]:
    """读取 dashboard-studio 同款 `alert.channels` 配置。"""
    try:
        row = db.execute(text("SELECT value_json FROM app_setting WHERE key = 'alert.channels'")).first()
    except Exception:  # noqa: BLE001
        return {}
    if not row:
        return {}
    value = row[0]
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return {}
    result: dict[str, str] = {}
    if isinstance(value, dict):
        for name, item in value.items():
            if isinstance(item, str) and item.startswith("http"):
                result[str(name)] = item
            elif isinstance(item, dict) and str(item.get("url") or "").startswith("http"):
                result[str(name)] = str(item["url"])
            elif isinstance(item, list):
                for sub in item:
                    if isinstance(sub, str) and sub.startswith("http"):
                        result[str(name)] = sub
                        break
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            if isinstance(item, str) and item.startswith("http"):
                result[f"webhook:{idx}"] = item
            elif isinstance(item, dict) and str(item.get("url") or "").startswith("http"):
                result[str(item.get("name") or f"webhook:{idx}")] = str(item["url"])
    return result


def resolve_targets(db: Session) -> list[tuple[str, str]]:
    """返回 [(通道名, URL)]；核心直配优先，否则复用 alert.channels 并按过滤列表筛选。"""
    config = get_alert_config(db)
    if config["webhook_url"]:
        return [("sync_alert", config["webhook_url"])]
    legacy = _legacy_channel_map(db)
    if not legacy:
        return []
    wanted = config["channels"]
    if wanted:
        return [(name, legacy[name]) for name in wanted if name in legacy]
    return sorted(legacy.items())


def send_webhook(url: str, payload: dict[str, Any], timeout: float = 5.0) -> tuple[bool, str]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, method="POST", headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if 200 <= resp.status < 300:
                return True, f"HTTP {resp.status}"
            return False, f"HTTP {resp.status}"
    except Exception as exc:  # noqa: BLE001 - 推送失败不阻断任务
        return False, f"{type(exc).__name__}: {str(exc)[:160]}"


def _dispatch(db: Session, payload: dict[str, Any]) -> dict[str, Any]:
    # C-10：优先走 notify_channel 多通道框架；未配置任何通道时回退旧 webhook 逻辑
    config = get_alert_config(db)
    variables = build_variables(payload)
    channel_result = dispatch_channels(db, variables, config["channels"] or None)
    if str(payload.get("event")) == "sync_job_failed":
        from app.services.event_bus import emit_event_safe

        emit_event_safe(
            "alert.triggered",
            {
                "channel_source": "sync_alert", "job_key": payload.get("job_key", ""),
                "run_id": payload.get("run_id"), "status": payload.get("status", ""),
                "message": str(payload.get("error") or "")[:300],
            },
            source="core.alerting",
        )
    if channel_result is not None:
        return channel_result
    targets = resolve_targets(db)
    if not targets:
        return {"status": "skipped", "sent": [], "failed": [], "detail": {"reason": "no_channel_configured"}}
    sent: list[str] = []
    failed: list[dict[str, str]] = []
    for name, url in targets:
        ok_flag, info = send_webhook(url, payload)
        if ok_flag:
            sent.append(name)
        else:
            failed.append({"channel": name, "error": info})
    status = "sent" if sent and not failed else ("failed" if failed and not sent else ("partial" if failed else "sent"))
    return {"status": status, "sent": sent, "failed": failed, "detail": {"targets": [n for n, _ in targets]}}


def _message_failure(job: SyncJob, status: str, run: SyncRun, error_msg: str) -> str:
    return (
        f"[DataHub 任务告警] 任务 {job.key}（{job.name}）执行 {status}，"
        f"run_id={run.id}，错误：{error_msg[:300] or '未知'}"
    )


def _message_recovery(job: SyncJob, run: SyncRun, rows_written: int) -> str:
    return (
        f"[DataHub 任务恢复] 任务 {job.key}（{job.name}）已恢复正常，"
        f"run_id={run.id}，写入 {rows_written} 行"
    )


def _silence_due(alert: SyncAlert, now: datetime, silence_min: int) -> bool:
    if silence_min <= 0 or alert.notified_at is None:
        return True
    notified_at = alert.notified_at
    if notified_at.tzinfo is None:
        notified_at = notified_at.replace(tzinfo=timezone.utc)
    return (now - notified_at) >= timedelta(minutes=silence_min)


def handle_run_outcome(
    db: Session,
    job: SyncJob,
    run: SyncRun,
    status: str,
    error_msg: str,
) -> dict[str, Any] | None:
    """任务终态后的告警处理；任何异常都吞掉，不影响同步主流程。"""
    try:
        from app.services.event_bus import emit_event_safe

        run_info = {
            "job_key": job.key, "job_id": int(job.id), "job_name": job.name, "run_id": run.id,
            "status": status, "rows_read": int(run.rows_read or 0), "rows_written": int(run.rows_written or 0),
        }
        if status == "success":
            emit_event_safe("sync.completed", run_info, source="core.alerting")
        elif status in ("failed", "partial"):
            emit_event_safe("sync.failed", {**run_info, "error": str(error_msg or "")[:500]}, source="core.alerting")
    except Exception:  # noqa: BLE001
        pass
    try:
        config = get_alert_config(db)
        now = _now()
        open_alert = (
            db.query(SyncAlert)
            .filter(SyncAlert.job_id == job.id, SyncAlert.status == "firing")
            .order_by(SyncAlert.id.desc())
            .first()
        )
        if status in ("failed", "partial"):
            if not config["enabled"]:
                return None
            payload = {
                "msgtype": "text",
                "text": {"content": _message_failure(job, status, run, error_msg)},
                "event": "sync_job_failed",
                "job_key": job.key,
                "job_name": job.name,
                "status": status,
                "run_id": run.id,
                "rows_read": int(run.rows_read or 0),
                "rows_written": int(run.rows_written or 0),
                "error": error_msg[:1000],
                "ts": now.isoformat(),
            }
            if open_alert is not None:
                open_alert.occurrences = int(open_alert.occurrences or 1) + 1
                open_alert.last_failed_at = now
                open_alert.run_id = run.id
                open_alert.error_msg = error_msg[:4000]
                open_alert.updated_at = now
                if not _silence_due(open_alert, now, config["silence_min"]):
                    db.commit()
                    return {"alert_id": open_alert.id, "status": "silenced", "silence_min": config["silence_min"]}
                dispatch = _dispatch(db, payload)
                open_alert.notify_status = dispatch["status"]
                open_alert.notify_detail = {**dispatch, "silenced": False}
                open_alert.notified_at = now
                db.commit()
                return {"alert_id": open_alert.id, "status": dispatch["status"], "dispatch": dispatch}

            dispatch = _dispatch(db, payload)
            alert = SyncAlert(
                job_id=job.id,
                job_key=job.key,
                run_id=run.id,
                status="firing",
                error_msg=error_msg[:4000],
                message=_message_failure(job, status, run, error_msg)[:1000],
                occurrences=1,
                first_failed_at=now,
                last_failed_at=now,
                notified_at=now if dispatch["status"] != "skipped" else None,
                notify_status=dispatch["status"],
                notify_detail=dispatch,
                created_at=now,
                updated_at=now,
            )
            db.add(alert)
            db.commit()
            db.refresh(alert)
            logger.info(
                "[alerting] job=%s status=%s alert_id=%s notify=%s",
                job.key,
                status,
                alert.id,
                dispatch["status"],
            )
            return {"alert_id": alert.id, "status": dispatch["status"], "dispatch": dispatch}

        if status == "success" and open_alert is not None:
            open_alert.status = "resolved"
            open_alert.resolved_at = now
            open_alert.recovery_run_id = run.id
            open_alert.updated_at = now
            if config["enabled"]:
                payload = {
                    "msgtype": "text",
                    "text": {"content": _message_recovery(job, run, int(run.rows_written or 0))},
                    "event": "sync_job_recovered",
                    "job_key": job.key,
                    "job_name": job.name,
                    "status": "success",
                    "run_id": run.id,
                    "rows_written": int(run.rows_written or 0),
                    "resolved_alert_id": open_alert.id,
                    "ts": now.isoformat(),
                }
                dispatch = _dispatch(db, payload)
                open_alert.recovery_notified_at = now if dispatch["status"] != "skipped" else None
                open_alert.recovery_notify_status = dispatch["status"]
                open_alert.recovery_notify_detail = dispatch
            db.commit()
            logger.info("[alerting] job=%s recovered alert_id=%s", job.key, open_alert.id)
            return {
                "alert_id": open_alert.id,
                "status": "resolved",
                "recovery_notify_status": open_alert.recovery_notify_status,
            }
        return None
    except Exception as exc:  # noqa: BLE001 - 告警失败不影响同步
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        logger.warning("[alerting] handle_run_outcome failed job=%s: %s", getattr(job, "key", "?"), exc)
        return None
