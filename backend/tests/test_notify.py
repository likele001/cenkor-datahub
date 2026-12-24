"""通知通道框架（C-10）：模板渲染、适配器 payload、签名与分发过滤。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json

import pytest

from app.core import notify as notify_mod
from app.core.crypto import encrypt_json
from app.core.notify import (
    CHANNEL_TYPE_META,
    build_variables,
    channel_type_list,
    render_template,
    send_channel,
)
from app.models.notify import NotifyChannel


def _channel(channel_type: str, config: dict | None = None, secret: dict | None = None, template: dict | None = None, events: list | None = None) -> NotifyChannel:
    return NotifyChannel(
        key=f"ch_{channel_type}",
        name=f"测试-{channel_type}",
        channel_type=channel_type,
        enabled=True,
        config_json=config or {},
        secret_json_enc=encrypt_json(secret or {}) if secret else "",
        template_json=template or {},
        events=events or [],
    )


def test_channel_type_metadata_complete():
    assert set(CHANNEL_TYPE_META) == {"webhook", "email", "wecom", "feishu", "sms"}
    items = channel_type_list()
    assert len(items) == 5
    for item in items:
        assert item["fields"], item["type"]
        keys = [f["key"] for f in item["fields"]]
        assert len(keys) == len(set(keys))
        assert "template_hint" in item
        assert "channel_test" in item["events"]
    # 敏感字段必须标记 secret，避免明文回显
    secret_fields = {
        item["type"]: {f["key"] for f in item["fields"] if f.get("secret")} for item in items
    }
    assert "webhook_url" in secret_fields["wecom"]
    assert "webhook_url" in secret_fields["feishu"]
    assert {"username", "password"} <= secret_fields["email"]
    assert {"api_key", "api_secret"} <= secret_fields["sms"]
    assert "token" in secret_fields["webhook"]


def test_render_template_and_variables():
    variables = build_variables(
        {
            "event": "sync_job_failed",
            "job_key": "orders",
            "job_name": "订单同步",
            "status": "failed",
            "run_id": 7,
            "error": "boom",
            "text": {"content": "[DataHub] 订单同步失败"},
        }
    )
    assert variables["message"] == "[DataHub] 订单同步失败"
    assert variables["title"].startswith("[DataHub]")
    assert render_template("任务 {{job_key}}（{{job_name}}）{{status}} run={{run_id}}", variables) == "任务 orders（订单同步）failed run=7"
    assert render_template("{{unknown}}|{{ error }}", variables) == "|boom"
    assert render_template("no vars", variables) == "no vars"


def test_webhook_payload_and_bearer(monkeypatch):
    captured = {}

    def fake_post(url, payload, headers=None, timeout=5.0):
        captured.update({"url": url, "payload": payload, "headers": headers, "timeout": timeout})
        return True, "HTTP 200", "{}"

    monkeypatch.setattr(notify_mod, "_post_json", fake_post)
    channel = _channel(
        "webhook",
        {"url": "https://example.com/hook", "timeout": 3},
        {"token": "t0ken"},
        template={"title": "告警: {{job_key}}", "body": "任务 {{job_key}} {{status}}，错误 {{error}}"},
    )
    ok_flag, info, detail = send_channel(
        channel,
        build_variables({"event": "sync_job_failed", "job_key": "orders", "status": "failed", "error": "boom", "text": {"content": "x"}}),
    )
    assert ok_flag is True and info == "HTTP 200"
    assert captured["url"] == "https://example.com/hook"
    assert captured["headers"] == {"Authorization": "Bearer t0ken"}
    assert captured["timeout"] == 3.0
    payload = captured["payload"]
    assert payload["title"] == "告警: orders"
    assert payload["text"]["content"] == "任务 orders failed，错误 boom"
    assert payload["event"] == "sync_job_failed"
    assert payload["job_key"] == "orders"
    assert detail["title"] == "告警: orders"


def test_webhook_invalid_url_fails():
    channel = _channel("webhook", {"url": "ftp://bad"})
    ok_flag, info, _ = send_channel(channel, build_variables({"event": "channel_test", "message": "hi"}))
    assert ok_flag is False
    assert "http/https" in info


def test_wecom_text_and_markdown(monkeypatch):
    sent = []

    def fake_post(url, payload, headers=None, timeout=5.0):
        sent.append((url, payload))
        return True, "HTTP 200", '{"errcode":0,"errmsg":"ok"}'

    monkeypatch.setattr(notify_mod, "_post_json", fake_post)
    text_ch = _channel("wecom", {"msgtype": "text"}, {"webhook_url": "https://qyapi.example/send?key=abc"})
    ok_flag, _, _ = send_channel(text_ch, build_variables({"event": "channel_test", "title": "[T]", "message": "hello"}))
    assert ok_flag is True
    assert sent[-1][1] == {"msgtype": "text", "text": {"content": "[T]\nhello"}}

    md_ch = _channel("wecom", {"msgtype": "markdown"}, {"webhook_url": "https://qyapi.example/send?key=abc"})
    ok_flag, _, _ = send_channel(md_ch, build_variables({"event": "channel_test", "title": "[T]", "message": "hello"}))
    assert ok_flag is True
    assert sent[-1][1] == {"msgtype": "markdown", "markdown": {"content": "[T]\nhello"}}


def test_wecom_errcode_fails(monkeypatch):
    monkeypatch.setattr(
        notify_mod, "_post_json", lambda *a, **k: (True, "HTTP 200", '{"errcode":93000,"errmsg":"invalid webhook"}')
    )
    channel = _channel("wecom", {}, {"webhook_url": "https://qyapi.example/send?key=abc"})
    ok_flag, info, _ = send_channel(channel, build_variables({"event": "channel_test", "message": "hi"}))
    assert ok_flag is False
    assert "93000" in info


def test_feishu_payload_and_signature(monkeypatch):
    captured = {}

    def fake_post(url, payload, headers=None, timeout=5.0):
        captured.update({"url": url, "payload": payload})
        return True, "HTTP 200", '{"code":0,"msg":"success"}'

    monkeypatch.setattr(notify_mod, "_post_json", fake_post)
    channel = _channel("feishu", {}, {"webhook_url": "https://open.feishu.cn/hook/x", "sign_secret": "s3cret"})
    ok_flag, _, _ = send_channel(channel, build_variables({"event": "channel_test", "title": "[T]", "message": "hello"}))
    assert ok_flag is True
    payload = captured["payload"]
    assert payload["msg_type"] == "text"
    assert payload["content"]["text"] == "[T]\nhello"
    timestamp = payload["timestamp"]
    string_to_sign = f"{timestamp}\ns3cret"
    expected = base64.b64encode(hmac.new(string_to_sign.encode(), digestmod=hashlib.sha256).digest()).decode()
    assert payload["sign"] == expected


def test_feishu_nonzero_code_fails(monkeypatch):
    monkeypatch.setattr(notify_mod, "_post_json", lambda *a, **k: (True, "HTTP 200", '{"code":19021,"msg":"sign match fail"}'))
    channel = _channel("feishu", {}, {"webhook_url": "https://open.feishu.cn/hook/x"})
    ok_flag, info, _ = send_channel(channel, build_variables({"event": "channel_test", "message": "hi"}))
    assert ok_flag is False
    assert "19021" in info


def test_sms_default_and_custom_template(monkeypatch):
    captured = []

    def fake_post(url, payload, headers=None, timeout=5.0):
        captured.append((url, payload, headers))
        return True, "HTTP 200", '{"errcode":0}'

    monkeypatch.setattr(notify_mod, "_post_json", fake_post)
    ch = _channel(
        "sms",
        {"endpoint": "https://sms.example/send", "phones": "13800000000,13900000000", "sign_name": "DH", "template_code": "T1"},
        {"api_key": "ak", "api_secret": "sk"},
    )
    ok_flag, _, _ = send_channel(ch, build_variables({"event": "channel_test", "title": "[T]", "message": "告警内容"}))
    assert ok_flag is True
    url, payload, headers = captured[-1]
    assert url == "https://sms.example/send"
    assert payload["phones"] == ["13800000000", "13900000000"]
    assert payload["content"] == "告警内容"
    assert payload["sign_name"] == "DH"
    assert headers == {"Authorization": "Bearer ak", "X-API-Secret": "sk"}

    tpl_ch = _channel(
        "sms",
        {
            "endpoint": "https://sms.example/send",
            "phones": "13800000000",
            "payload_template": '{"to": "{{phone}}", "text": "{{content}}", "title": "{{title}}"}',
        },
    )
    ok_flag, _, _ = send_channel(tpl_ch, build_variables({"event": "channel_test", "title": "[T]", "message": "告警内容"}))
    assert ok_flag is True
    _, payload2, _ = captured[-1]
    assert payload2 == {"to": "13800000000", "text": "告警内容", "title": "[T]"}


def test_sms_missing_phones_fails():
    ch = _channel("sms", {"endpoint": "https://sms.example/send"})
    ok_flag, info, _ = send_channel(ch, build_variables({"event": "channel_test", "message": "x"}))
    assert ok_flag is False
    assert "phones" in info


def test_email_plain_smtp(monkeypatch):
    calls = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            calls["connect"] = (host, port, timeout)
            calls["starttls"] = False
            calls["login"] = None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            pass

        def starttls(self):
            calls["starttls"] = True

        def login(self, username, password):
            calls["login"] = (username, password)

        def send_message(self, message, from_addr=None, to_addrs=None):
            calls["message"] = message
            calls["from_addr"] = from_addr
            calls["to_addrs"] = to_addrs

    monkeypatch.setattr(notify_mod.smtplib, "SMTP", FakeSMTP)
    channel = _channel(
        "email",
        {"host": "smtp.example.com", "port": 587, "from_addr": "dh@example.com", "to_addrs": "a@x.com,b@y.com", "use_starttls": "true"},
        {"username": "u", "password": "p"},
        template={"title": "任务告警 {{job_key}}", "body": "任务 {{job_key}} 失败: {{error}}"},
    )
    ok_flag, info, _ = send_channel(
        channel, build_variables({"event": "sync_job_failed", "job_key": "orders", "error": "boom", "message": "x"})
    )
    assert ok_flag is True
    assert "SMTP sent" in info
    assert calls["connect"] == ("smtp.example.com", 587, 10.0)
    assert calls["starttls"] is True
    assert calls["login"] == ("u", "p")
    assert calls["to_addrs"] == ["a@x.com", "b@y.com"]
    msg = calls["message"]
    assert msg["Subject"] == "任务告警 orders"
    assert "任务 orders 失败: boom" in msg.get_content()


def test_email_ssl_default_port(monkeypatch):
    calls = {}

    class FakeSMTPSSL:
        def __init__(self, host, port, timeout=None):
            calls["connect"] = (host, port, timeout)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def login(self, username, password):
            calls["login"] = (username, password)

        def send_message(self, message, from_addr=None, to_addrs=None):
            calls["sent"] = True

    monkeypatch.setattr(notify_mod.smtplib, "SMTP_SSL", FakeSMTPSSL)
    channel = _channel(
        "email",
        {"host": "smtp.example.com", "from_addr": "dh@example.com", "to_addrs": "a@x.com", "use_ssl": "true"},
        {"username": "u", "password": "p"},
    )
    ok_flag, _, _ = send_channel(channel, build_variables({"event": "channel_test", "message": "x"}))
    assert ok_flag is True
    assert calls["connect"] == ("smtp.example.com", 465, 10.0)
    assert calls["login"] == ("u", "p")
    assert calls.get("sent") is True


def test_email_missing_recipient_fails():
    channel = _channel("email", {"host": "smtp.example.com", "from_addr": "dh@example.com"})
    ok_flag, info, _ = send_channel(channel, build_variables({"event": "channel_test", "message": "x"}))
    assert ok_flag is False
    assert "to_addrs" in info


def test_unknown_channel_type_fails():
    channel = _channel("webhook", {})
    channel.channel_type = "pigeon"
    ok_flag, info, _ = send_channel(channel, build_variables({"event": "channel_test", "message": "x"}))
    assert ok_flag is False
    assert "不支持" in info
