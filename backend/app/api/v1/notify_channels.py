"""通知通道配置与测试接口（C-10）。

读：datahub:source:read；写（增删改/测试发送）：datahub:source:write。
敏感字段（webhook key、SMTP 密码、API Key 等）经 AES-GCM 加密存储，读接口不回显明文。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.core.audit import write_audit
from app.core.crypto import decrypt_json, encrypt_json
from app.core.deps import CurrentUser, get_db, require_permission
from app.core.errors import ApiError
from app.core.notify import (
    CHANNEL_TYPE_META,
    EVENTS,
    _normalize_list,
    _valid_http_url,
    channel_type_list,
    send_channel,
)
from app.core.response import ok
from app.models.notify import NotifyChannel

router = APIRouter(prefix="/notify-channels", tags=["notify-channels"])
_READ = require_permission("datahub:source:read")
_WRITE = require_permission("datahub:source:write")

_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,62}$")


class ChannelCreate(BaseModel):
    key: str = Field(min_length=2, max_length=63)
    name: str = Field(min_length=1, max_length=128)
    channel_type: str = Field(min_length=1, max_length=32)
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)
    secret: dict[str, Any] = Field(default_factory=dict)
    template: dict[str, Any] = Field(default_factory=dict)
    events: list[str] = Field(default_factory=list)


class ChannelUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    enabled: bool | None = None
    config: dict[str, Any] | None = None
    secret: dict[str, Any] | None = None
    template: dict[str, Any] | None = None
    events: list[str] | None = None


class ChannelTestIn(BaseModel):
    variables: dict[str, Any] = Field(default_factory=dict)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _local_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(ZoneInfo(settings.TZ)).isoformat()


def _mask_url(url: str) -> str:
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        netloc = parts.hostname or ""
        if parts.port:
            netloc = f"{netloc}:{parts.port}"
        query = "***" if parts.query else ""
        return urlunsplit((parts.scheme, netloc, parts.path, query, ""))
    except ValueError:
        return "***"


def _clean_mapping(mapping: dict[str, Any]) -> dict[str, Any]:
    return {str(k): v for k, v in mapping.items() if v is not None and v != ""}


def _normalize_template(template: dict[str, Any] | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for key in ("title", "body"):
        if template and template.get(key):
            result[key] = str(template[key])[:2000]
    return result


def _normalize_events(events: list[str] | None) -> list[str]:
    result: list[str] = []
    for item in events or []:
        value = str(item).strip()
        if not value:
            continue
        if value not in EVENTS:
            raise ApiError(422, "VALIDATION_FAILED", f"events 仅支持: {', '.join(EVENTS)}")
        if value not in result:
            result.append(value)
    return result


def _validate_config(channel_type: str, config: dict[str, Any], secret: dict[str, Any]) -> None:
    if channel_type not in CHANNEL_TYPE_META:
        raise ApiError(422, "VALIDATION_FAILED", f"不支持的通道类型: {channel_type}")
    if channel_type == "webhook":
        if not _valid_http_url(str(config.get("url") or "")):
            raise ApiError(422, "VALIDATION_FAILED", "webhook 通道需要合法的 http/https url")
    elif channel_type in ("wecom", "feishu"):
        url = str(secret.get("webhook_url") or config.get("webhook_url") or "")
        if not _valid_http_url(url):
            raise ApiError(422, "VALIDATION_FAILED", f"{channel_type} 通道需要合法的 http/https webhook_url")
    elif channel_type == "email":
        if not str(config.get("host") or "").strip():
            raise ApiError(422, "VALIDATION_FAILED", "邮件通道缺少 host")
        if not str(config.get("from_addr") or "").strip():
            raise ApiError(422, "VALIDATION_FAILED", "邮件通道缺少 from_addr")
        if not _normalize_list(config.get("to_addrs")):
            raise ApiError(422, "VALIDATION_FAILED", "邮件通道缺少收件人 to_addrs")
        port = config.get("port")
        if port not in (None, ""):
            try:
                port_num = int(port)
            except (TypeError, ValueError) as exc:
                raise ApiError(422, "VALIDATION_FAILED", "邮件通道 port 必须是数字") from exc
            if not 1 <= port_num <= 65535:
                raise ApiError(422, "VALIDATION_FAILED", "邮件通道 port 超出范围")
    elif channel_type == "sms":
        if not _valid_http_url(str(config.get("endpoint") or "")):
            raise ApiError(422, "VALIDATION_FAILED", "短信通道需要合法的 http/https endpoint")
        if not _normalize_list(config.get("phones")):
            raise ApiError(422, "VALIDATION_FAILED", "短信通道缺少收件手机号 phones")


def _masked_config(channel: NotifyChannel) -> dict[str, Any]:
    cfg = dict(channel.config_json or {})
    for key in ("url", "webhook_url", "endpoint"):
        value = cfg.get(key)
        if isinstance(value, str) and value:
            cfg[key] = _mask_url(value)
    return cfg


def _secret_keys(channel: NotifyChannel) -> list[str]:
    try:
        return sorted(decrypt_json(channel.secret_json_enc or "").keys())
    except ValueError:
        return []


def _serialize(channel: NotifyChannel) -> dict[str, Any]:
    return {
        "id": channel.id,
        "key": channel.key,
        "name": channel.name,
        "channel_type": channel.channel_type,
        "enabled": bool(channel.enabled),
        "config": _masked_config(channel),
        "secret_configured": _secret_keys(channel),
        "template": channel.template_json or {},
        "events": channel.events or [],
        "last_tested_at": _local_iso(channel.last_tested_at),
        "last_test_status": channel.last_test_status or "",
        "last_test_detail": channel.last_test_detail or {},
        "created_at": _local_iso(channel.created_at),
        "updated_at": _local_iso(channel.updated_at),
    }


def _get_channel(db: Session, key: str) -> NotifyChannel:
    row = (
        db.query(NotifyChannel)
        .filter(NotifyChannel.key == key, NotifyChannel.deleted_at.is_(None))
        .first()
    )
    if row is None:
        raise ApiError(404, "NOT_FOUND", f"通知通道不存在: {key}")
    return row


@router.get("/types")
def list_channel_types(_: CurrentUser = Depends(_READ)) -> dict:
    return ok({"items": channel_type_list()})


@router.get("")
def list_channels(
    channel_type: str | None = Query(default=None, max_length=32),
    enabled: bool | None = None,
    _: CurrentUser = Depends(_READ),
    db: Session = Depends(get_db),
) -> dict:
    query = db.query(NotifyChannel).filter(NotifyChannel.deleted_at.is_(None))
    if channel_type:
        query = query.filter(NotifyChannel.channel_type == channel_type)
    if enabled is not None:
        query = query.filter(NotifyChannel.enabled.is_(enabled))
    rows = query.order_by(NotifyChannel.id).all()
    return ok({"items": [_serialize(row) for row in rows], "total": len(rows)})


@router.post("")
def create_channel(
    body: ChannelCreate,
    request: Request,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    key = body.key.strip()
    if not _KEY_RE.match(key):
        raise ApiError(422, "VALIDATION_FAILED", "通道 Key 须以小写字母开头，仅含小写字母/数字/下划线，长度 2-63")
    if body.channel_type not in CHANNEL_TYPE_META:
        raise ApiError(422, "VALIDATION_FAILED", f"不支持的通道类型: {body.channel_type}")
    exists = (
        db.query(NotifyChannel)
        .filter(NotifyChannel.key == key, NotifyChannel.deleted_at.is_(None))
        .first()
    )
    if exists is not None:
        raise ApiError(409, "CONFLICT", f"通知通道 Key 已存在: {key}")
    config = _clean_mapping(body.config)
    secret = _clean_mapping(body.secret)
    _validate_config(body.channel_type, config, secret)
    template = _normalize_template(body.template)
    events = _normalize_events(body.events)
    now = _now()
    row = NotifyChannel(
        key=key,
        name=body.name.strip(),
        channel_type=body.channel_type,
        enabled=bool(body.enabled),
        config_json=config,
        secret_json_enc=encrypt_json(secret) if secret else "",
        template_json=template,
        events=events,
        created_at=now,
        updated_at=now,
        created_by=admin.id,
    )
    db.add(row)
    write_audit(
        db,
        "notify_channel.create",
        request=request,
        actor_id=admin.id,
        actor_name=admin.username,
        target_type="notify_channel",
        target_key=key,
        detail={"channel_type": body.channel_type, "enabled": bool(body.enabled)},
    )
    db.commit()
    db.refresh(row)
    return ok(_serialize(row))


@router.put("/{key}")
def update_channel(
    key: str,
    body: ChannelUpdate,
    request: Request,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    row = _get_channel(db, key)
    changed: list[str] = []
    if body.name is not None:
        row.name = body.name.strip()
        changed.append("name")
    if body.enabled is not None:
        row.enabled = bool(body.enabled)
        changed.append("enabled")
    if body.config is not None:
        merged = dict(row.config_json or {})
        for field, value in body.config.items():
            if value is None or value == "":
                merged.pop(field, None)
            else:
                merged[field] = value
        row.config_json = merged
        changed.append("config")
    if body.secret is not None:
        try:
            existing = decrypt_json(row.secret_json_enc or "")
        except ValueError:
            existing = {}
        for field, value in body.secret.items():
            if value is not None and value != "":
                existing[field] = value
        row.secret_json_enc = encrypt_json(existing) if existing else ""
        changed.append("secret")
    if body.template is not None:
        row.template_json = _normalize_template(body.template)
        changed.append("template")
    if body.events is not None:
        row.events = _normalize_events(body.events)
        changed.append("events")
    try:
        secret_now = decrypt_json(row.secret_json_enc or "")
    except ValueError:
        secret_now = {}
    _validate_config(row.channel_type, row.config_json or {}, secret_now)
    row.updated_at = _now()
    write_audit(
        db,
        "notify_channel.update",
        request=request,
        actor_id=admin.id,
        actor_name=admin.username,
        target_type="notify_channel",
        target_key=key,
        detail={"changed": changed},
    )
    db.commit()
    db.refresh(row)
    return ok(_serialize(row))


@router.delete("/{key}")
def delete_channel(
    key: str,
    request: Request,
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    row = _get_channel(db, key)
    now = _now()
    row.deleted_at = now
    row.updated_at = now
    write_audit(
        db,
        "notify_channel.delete",
        request=request,
        actor_id=admin.id,
        actor_name=admin.username,
        target_type="notify_channel",
        target_key=key,
        detail={"channel_type": row.channel_type},
    )
    db.commit()
    return ok({"key": key, "deleted": True})


@router.post("/{key}/test")
def test_channel(
    key: str,
    body: ChannelTestIn | None = None,
    request: Request = None,  # type: ignore[assignment]
    admin: CurrentUser = Depends(_WRITE),
    db: Session = Depends(get_db),
) -> dict:
    row = _get_channel(db, key)
    now = _now()
    variables: dict[str, Any] = {
        "event": "channel_test",
        "title": "[DataHub 通道测试]",
        "message": f"[DataHub 测试] 通知通道 {row.name}（{row.channel_type}）连通性测试",
        "ts": now.isoformat(),
        "channel_key": row.key,
        "channel_name": row.name,
        "channel_type": row.channel_type,
    }
    if body is not None and body.variables:
        for var_key, value in body.variables.items():
            variables[str(var_key)] = value
    ok_flag, info, detail = send_channel(row, variables)
    row.last_tested_at = now
    row.last_test_status = "ok" if ok_flag else "failed"
    row.last_test_detail = {
        "ok": ok_flag,
        "message": info,
        "latency_ms": detail.get("latency_ms", 0),
        "title": detail.get("title", ""),
        "event": variables.get("event", "channel_test"),
    }
    row.updated_at = now
    if request is not None:
        write_audit(
            db,
            "notify_channel.test",
            request=request,
            actor_id=admin.id,
            actor_name=admin.username,
            target_type="notify_channel",
            target_key=key,
            detail={"ok": ok_flag, "message": info},
        )
    db.commit()
    return ok(
        {
            "ok": ok_flag,
            "status": "sent" if ok_flag else "failed",
            "message": info,
            "latency_ms": detail.get("latency_ms", 0),
            "title": detail.get("title", ""),
        }
    )
