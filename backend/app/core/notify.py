"""通知通道框架（C-10）：webhook / email / wecom / feishu / sms 适配器、模板变量与统一分发。

通道配置存 `notify_channel`（敏感字段经 AES-GCM 加密在 secret_json_enc）。
任务告警（C-02）与后续商业扩展（B-DS-02 预警推送）统一走 `dispatch_channels`。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import smtplib
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any

from sqlalchemy.orm import Session

from app.core.crypto import decrypt_json
from app.models.notify import NotifyChannel

logger = logging.getLogger("datahub.notify")

CHANNEL_TYPES = ("webhook", "email", "wecom", "feishu", "sms")
EVENTS = (
    "sync_job_failed",
    "sync_job_recovered",
    "quality_rule_failed",
    "quality_rule_recovered",
    "dashboard_alert_fired",
    "dashboard_alert_recovered",
    "channel_test",
)

_VAR_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


def _f(key: str, label: str, **extra: Any) -> dict[str, Any]:
    field = {"key": key, "label": label}
    field.update(extra)
    return field


CHANNEL_TYPE_META: dict[str, dict[str, Any]] = {
    "webhook": {
        "type": "webhook",
        "label": "通用 Webhook",
        "description": "POST JSON 到任意 HTTP(S) 地址；可带 Bearer Token",
        "fields": [
            _f("url", "Webhook URL", placeholder="https://example.com/hook"),
            _f("timeout", "超时（秒）", placeholder="5", number=True),
            _f("token", "Bearer Token（可选）", placeholder="留空不加 Authorization", secret=True),
        ],
    },
    "email": {
        "type": "email",
        "label": "邮件 SMTP",
        "description": "通过 SMTP 服务器发送纯文本告警邮件",
        "fields": [
            _f("host", "SMTP 主机", placeholder="smtp.example.com"),
            _f("port", "端口", placeholder="587", number=True),
            _f("from_addr", "发件人", placeholder="datahub@example.com"),
            _f("to_addrs", "收件人（逗号分隔）", placeholder="ops@example.com,admin@example.com"),
            _f("use_ssl", "SSL", options=["false", "true"]),
            _f("use_starttls", "STARTTLS", options=["true", "false"]),
            _f("username", "SMTP 用户名", placeholder="可留空", secret=True),
            _f("password", "SMTP 密码", placeholder="编辑时留空保持不变", secret=True),
        ],
    },
    "wecom": {
        "type": "wecom",
        "label": "企业微信机器人",
        "description": "企业微信群机器人 Webhook（text / markdown）",
        "fields": [
            _f("webhook_url", "机器人 Webhook URL", placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...", secret=True),
            _f("msgtype", "消息类型", options=["text", "markdown"]),
        ],
    },
    "feishu": {
        "type": "feishu",
        "label": "飞书机器人",
        "description": "飞书群自定义机器人 Webhook（支持加签）",
        "fields": [
            _f("webhook_url", "机器人 Webhook URL", placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/...", secret=True),
            _f("sign_secret", "加签密钥（可选）", placeholder="开启签名校验时填写", secret=True),
        ],
    },
    "sms": {
        "type": "sms",
        "label": "短信网关",
        "description": "POST JSON 到短信网关，可自定义 payload_template",
        "fields": [
            _f("endpoint", "网关地址", placeholder="https://sms.example.com/send"),
            _f("phones", "手机号（逗号分隔）", placeholder="13800000000"),
            _f("sign_name", "签名（可选）", placeholder="DataHub"),
            _f("template_code", "模板编码（可选）", placeholder="SMS_001"),
            _f("payload_template", "自定义 Payload 模板（可选 JSON）", placeholder='{"phones":"{{phones}}","content":"{{content}}"}'),
            _f("api_key", "API Key（可选）", placeholder="Bearer Token", secret=True),
            _f("api_secret", "API Secret（可选）", placeholder="X-API-Secret", secret=True),
        ],
    },
}

TEMPLATE_HINT = (
    "可用变量：{{event}} {{title}} {{message}} {{job_key}} {{job_name}} {{status}} "
    "{{run_id}} {{error}} {{rows_written}} {{rows_read}} {{ts}} {{channel_key}} {{channel_name}}"
)


def channel_type_list() -> list[dict[str, Any]]:
    return [
        {**meta, "template_hint": TEMPLATE_HINT, "events": list(EVENTS)}
        for meta in CHANNEL_TYPE_META.values()
    ]


def render_template(template: str, variables: dict[str, Any]) -> str:
    """渲染 `{{变量}}`；未知变量替换为空串，不抛异常。"""

    def _replace(match: re.Match[str]) -> str:
        value = variables.get(match.group(1))
        return "" if value is None else str(value)

    return _VAR_RE.sub(_replace, template or "")


def build_variables(payload: dict[str, Any]) -> dict[str, Any]:
    """从告警 payload（兼容旧 webhook 结构）提取模板变量。"""
    text_block = payload.get("text") if isinstance(payload.get("text"), dict) else {}
    message = payload.get("message") or text_block.get("content") or ""
    event = str(payload.get("event") or "notification")
    title = str(payload.get("title") or f"[DataHub] {event}")
    variables: dict[str, Any] = dict(payload)
    variables["event"] = event
    variables["title"] = title
    variables["message"] = message
    if not variables.get("ts"):
        variables["ts"] = datetime.now(timezone.utc).isoformat()
    return variables


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _valid_http_url(url: str) -> bool:
    try:
        parts = urllib.parse.urlsplit(url)
        return parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:
        return False


def _post_json(
    url: str, payload: dict[str, Any], headers: dict[str, str] | None = None, timeout: float = 5.0
) -> tuple[bool, str, str]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request_headers = {"Content-Type": "application/json"}
    if headers:
        request_headers.update(headers)
    req = urllib.request.Request(url, data=body, method="POST", headers=request_headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text_body = resp.read(4096).decode("utf-8", errors="replace")
            if 200 <= resp.status < 300:
                return True, f"HTTP {resp.status}", text_body
            return False, f"HTTP {resp.status}: {text_body[:160]}", text_body
    except urllib.error.HTTPError as exc:
        text_body = exc.read(2048).decode("utf-8", errors="replace")
        return False, f"HTTP {exc.code}: {text_body[:160]}", text_body
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {str(exc)[:160]}", ""


def _parse_json_body(text_body: str) -> dict[str, Any]:
    try:
        data = json.loads(text_body)
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _send_webhook(cfg: dict[str, Any], sec: dict[str, Any], title: str, body: str, variables: dict[str, Any]) -> tuple[bool, str]:
    url = str(cfg.get("url") or "").strip()
    if not _valid_http_url(url):
        return False, "webhook url 必须是 http/https 地址"
    payload: dict[str, Any] = {
        "msgtype": "text",
        "text": {"content": body},
        "title": title,
        "event": variables.get("event", ""),
        "message": body,
        "ts": variables.get("ts", ""),
    }
    for key in ("job_key", "job_name", "status", "run_id", "error", "rows_written", "rows_read"):
        if key in variables:
            payload[key] = variables[key]
    headers: dict[str, str] = {}
    token = str(sec.get("token") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    timeout = float(cfg.get("timeout") or 5.0)
    ok, info, _ = _post_json(url, payload, headers, timeout)
    return ok, info


def _send_wecom(cfg: dict[str, Any], sec: dict[str, Any], title: str, body: str, variables: dict[str, Any]) -> tuple[bool, str]:
    url = str(sec.get("webhook_url") or cfg.get("webhook_url") or "").strip()
    if not _valid_http_url(url):
        return False, "企业微信 webhook_url 必须是 http/https 地址"
    msgtype = str(cfg.get("msgtype") or "text").lower()
    content = f"{title}\n{body}" if title and not body.startswith(title) else body
    if msgtype == "markdown":
        payload = {"msgtype": "markdown", "markdown": {"content": content}}
    else:
        payload = {"msgtype": "text", "text": {"content": content}}
    timeout = float(cfg.get("timeout") or 5.0)
    ok, info, text_body = _post_json(url, payload, None, timeout)
    if ok:
        data = _parse_json_body(text_body)
        if "errcode" in data and str(data.get("errcode")) not in ("0", "None", ""):
            return False, f"errcode={data.get('errcode')} errmsg={data.get('errmsg', '')}"
    return ok, info


def _feishu_sign(secret: str) -> tuple[str, str]:
    timestamp = str(int(time.time()))
    string_to_sign = f"{timestamp}\n{secret}"
    digest = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    sign = base64.b64encode(digest).decode("ascii")
    return timestamp, sign


def _send_feishu(cfg: dict[str, Any], sec: dict[str, Any], title: str, body: str, variables: dict[str, Any]) -> tuple[bool, str]:
    url = str(sec.get("webhook_url") or cfg.get("webhook_url") or "").strip()
    if not _valid_http_url(url):
        return False, "飞书 webhook_url 必须是 http/https 地址"
    content = f"{title}\n{body}" if title and not body.startswith(title) else body
    payload: dict[str, Any] = {"msg_type": "text", "content": {"text": content}}
    sign_secret = str(sec.get("sign_secret") or "").strip()
    if sign_secret:
        timestamp, sign = _feishu_sign(sign_secret)
        payload["timestamp"] = timestamp
        payload["sign"] = sign
    timeout = float(cfg.get("timeout") or 5.0)
    ok, info, text_body = _post_json(url, payload, None, timeout)
    if ok:
        data = _parse_json_body(text_body)
        code = data.get("code") if "code" in data else data.get("StatusCode")
        if code is not None and str(code) not in ("0", "None", ""):
            return False, f"code={code} msg={data.get('msg') or data.get('StatusMessage', '')}"
    return ok, info


def _normalize_list(value: Any) -> list[str]:
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [item.strip() for item in str(value or "").replace(";", ",").split(",") if item.strip()]


def _send_sms(cfg: dict[str, Any], sec: dict[str, Any], title: str, body: str, variables: dict[str, Any]) -> tuple[bool, str]:
    endpoint = str(cfg.get("endpoint") or "").strip()
    if not _valid_http_url(endpoint):
        return False, "短信网关 endpoint 必须是 http/https 地址"
    phones = _normalize_list(cfg.get("phones"))
    if not phones:
        return False, "短信通道缺少收件手机号（phones）"
    sms_vars = {
        **variables,
        "title": title,
        "message": body,
        "content": body,
        "phones": ",".join(phones),
        "phone": phones[0],
    }
    template = str(cfg.get("payload_template") or "").strip()
    payload: dict[str, Any]
    if template:
        rendered = render_template(template, sms_vars)
        try:
            parsed = json.loads(rendered)
        except ValueError as exc:
            return False, f"payload_template 不是合法 JSON: {exc}"
        payload = parsed if isinstance(parsed, dict) else {"data": parsed}
    else:
        payload = {
            "phones": phones,
            "content": body,
            "sign_name": str(cfg.get("sign_name") or ""),
            "template_code": str(cfg.get("template_code") or ""),
        }
    headers: dict[str, str] = {}
    api_key = str(sec.get("api_key") or "").strip()
    api_secret = str(sec.get("api_secret") or "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if api_secret:
        headers["X-API-Secret"] = api_secret
    timeout = float(cfg.get("timeout") or 5.0)
    ok, info, text_body = _post_json(endpoint, payload, headers, timeout)
    if ok:
        data = _parse_json_body(text_body)
        if "errcode" in data and str(data.get("errcode")) not in ("0", "None", ""):
            return False, f"errcode={data.get('errcode')} errmsg={data.get('errmsg', '')}"
    return ok, info


def _send_email(cfg: dict[str, Any], sec: dict[str, Any], title: str, body: str, variables: dict[str, Any]) -> tuple[bool, str]:
    host = str(cfg.get("host") or "").strip()
    from_addr = str(cfg.get("from_addr") or "").strip()
    to_addrs = _normalize_list(cfg.get("to_addrs"))
    if not host or not from_addr or not to_addrs:
        return False, "邮件通道缺少 host / from_addr / to_addrs"
    use_ssl = _as_bool(cfg.get("use_ssl"), False)
    use_starttls = _as_bool(cfg.get("use_starttls"), not use_ssl)
    port = int(cfg.get("port") or (465 if use_ssl else 587 if use_starttls else 25))
    timeout = float(cfg.get("timeout") or 10.0)
    username = str(sec.get("username") or "").strip()
    password = str(sec.get("password") or "")
    message = EmailMessage()
    message["Subject"] = title
    message["From"] = from_addr
    message["To"] = ", ".join(to_addrs)
    message.set_content(body)
    try:
        if use_ssl:
            with smtplib.SMTP_SSL(host, port, timeout=timeout) as server:
                if username:
                    server.login(username, password)
                server.send_message(message, from_addr=from_addr, to_addrs=to_addrs)
        else:
            with smtplib.SMTP(host, port, timeout=timeout) as server:
                server.ehlo()
                if use_starttls:
                    server.starttls()
                    server.ehlo()
                if username:
                    server.login(username, password)
                server.send_message(message, from_addr=from_addr, to_addrs=to_addrs)
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {str(exc)[:160]}"
    return True, f"SMTP sent to {len(to_addrs)} recipient(s)"


def send_channel(channel: NotifyChannel, variables: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
    """按通道配置发送一条消息；返回 (ok, message, detail)。不抛异常。"""
    started = time.perf_counter()
    cfg = channel.config_json or {}
    template = channel.template_json or {}
    try:
        secret = decrypt_json(channel.secret_json_enc or "")
    except ValueError as exc:
        return False, f"凭据解密失败: {exc}", {"latency_ms": 0}
    base_vars = {
        **variables,
        "channel_key": channel.key,
        "channel_name": channel.name,
        "channel_type": channel.channel_type,
    }
    base_vars.setdefault("title", f"[DataHub] {base_vars.get('event', '通知')}")
    base_vars.setdefault("message", "")
    # 测试发送统一使用测试文案，避免业务模板在缺少 job_key 等变量时渲染成空
    use_template = base_vars.get("event") != "channel_test"
    title_tpl = str(template.get("title") or "{{title}}") if use_template else "{{title}}"
    body_tpl = str(template.get("body") or "{{message}}") if use_template else "{{message}}"
    title = render_template(title_tpl, base_vars)
    body = render_template(body_tpl, base_vars)
    render_vars = {**base_vars, "title": title, "message": body}
    senders = {
        "webhook": _send_webhook,
        "wecom": _send_wecom,
        "feishu": _send_feishu,
        "sms": _send_sms,
        "email": _send_email,
    }
    sender = senders.get(channel.channel_type)
    if sender is None:
        return False, f"不支持的通道类型: {channel.channel_type}", {"latency_ms": 0}
    try:
        ok, info = sender(cfg, secret, title, body, render_vars)
    except Exception as exc:  # noqa: BLE001 - 单通道异常不影响其他通道
        ok, info = False, f"{type(exc).__name__}: {str(exc)[:160]}"
    detail = {
        "latency_ms": int((time.perf_counter() - started) * 1000),
        "title": title,
        "message": body[:300],
        "info": info,
    }
    return ok, info, detail


def dispatch_channels(
    db: Session,
    variables: dict[str, Any],
    channel_keys: list[str] | None = None,
) -> dict[str, Any] | None:
    """向启用的通知通道分发；没有任何通道配置时返回 None（调用方走旧 webhook 兼容逻辑）。"""
    all_channels = (
        db.query(NotifyChannel)
        .filter(NotifyChannel.deleted_at.is_(None))
        .order_by(NotifyChannel.id)
        .all()
    )
    if not all_channels:
        return None
    enabled = [ch for ch in all_channels if ch.enabled]
    if channel_keys:
        wanted = set(channel_keys)
        matched = [ch for ch in enabled if ch.key in wanted or ch.name in wanted]
        # sync.alert.channels 里可能残留旧 webhook 通道名；匹配不到新通道时视为不筛选
        if matched:
            enabled = matched
    event = str(variables.get("event") or "")
    targets: list[NotifyChannel] = []
    for ch in enabled:
        events = ch.events or []
        if events and event and event not in events:
            continue
        targets.append(ch)
    if not targets:
        return {
            "status": "skipped",
            "sent": [],
            "failed": [],
            "detail": {"reason": "no_channel_configured", "channels": [ch.key for ch in enabled]},
        }
    sent: list[str] = []
    failed: list[dict[str, str]] = []
    results: list[dict[str, Any]] = []
    for ch in targets:
        ok_flag, info, detail = send_channel(ch, variables)
        results.append(
            {
                "channel": ch.key,
                "channel_type": ch.channel_type,
                "ok": ok_flag,
                "message": info,
                "latency_ms": detail.get("latency_ms", 0),
            }
        )
        if ok_flag:
            sent.append(ch.key)
        else:
            failed.append({"channel": ch.key, "error": info})
        logger.info(
            "[notify] channel=%s type=%s event=%s ok=%s info=%s",
            ch.key,
            ch.channel_type,
            event,
            ok_flag,
            info,
        )
    if sent and not failed:
        status = "sent"
    elif failed and not sent:
        status = "failed"
    elif failed:
        status = "partial"
    else:
        status = "skipped"
    return {
        "status": status,
        "sent": sent,
        "failed": failed,
        "detail": {"targets": [ch.key for ch in targets], "results": results},
    }
