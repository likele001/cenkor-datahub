"""Webhook 投递器（P1-3）：DB 原子认领、HMAC-SHA256 签名、指数退避重试、崩溃恢复。

签名规则：
- 请求头 `X-DataHub-Signature: sha256=<hex>`，对**实际发送的原始 body 字节**做 HMAC-SHA256；
- 同时附带 `X-DataHub-Event`、`X-DataHub-Delivery`（投递行 ID）、`X-DataHub-Event-Id`（领域事件 ID）、
  `X-DataHub-Timestamp`（Unix 秒）；自定义 headers 不能覆盖上述保留头；
- 重试纪律：首发 1 次 + 最多重试 `max_retries` 次（默认 3）；第 n 次失败后延迟
  `retry_base_seconds * 2^(n-1)` 秒（默认基数 2s → 2s/4s/8s）。全部失败后状态 `failed`，
  可通过 `/api/v1/events/deliveries/{id}/replay` 生成新投递行重放。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from app.core.secrets import decrypt_secret
from app.db import SessionLocal
from app.models.event import EventDelivery, EventSubscription

logger = logging.getLogger("datahub.event_delivery")

STALE_DELIVERING_SECONDS = 120
RESERVED_HEADERS = {
    "content-type", "content-length", "host",
    "x-datahub-signature", "x-datahub-event", "x-datahub-delivery",
    "x-datahub-event-id", "x-datahub-timestamp", "user-agent",
}


def build_signature(secret: str, body: bytes) -> str:
    digest = hmac.new((secret or "").encode("utf-8"), body, hashlib.sha256).hexdigest()
    return "sha256=" + digest


def verify_signature(secret: str, body: bytes, signature: str) -> bool:
    expected = build_signature(secret, body)
    return hmac.compare_digest(expected, (signature or "").strip())


def retry_delay_seconds(failed_attempt: int, base_seconds: float = 2.0) -> float:
    """第 failed_attempt 次尝试失败后的等待秒数（1→base，2→2*base，3→4*base）。"""
    n = max(1, int(failed_attempt))
    return float(base_seconds) * (2 ** (n - 1))


def _claim_ids(limit: int) -> list[int]:
    db = SessionLocal()
    now = datetime.now(timezone.utc)
    stale_before = now - timedelta(seconds=STALE_DELIVERING_SECONDS)
    ids: list[int] = []
    try:
        rows = (
            db.query(EventDelivery)
            .filter(
                (
                    (EventDelivery.status.in_(("pending", "retrying")))
                    & ((EventDelivery.next_retry_at.is_(None)) | (EventDelivery.next_retry_at <= now))
                )
                | ((EventDelivery.status == "delivering") & (EventDelivery.updated_at <= stale_before)),
            )
            .order_by(EventDelivery.next_retry_at.asc().nullsfirst(), EventDelivery.id.asc())
            .limit(max(1, min(int(limit or 20), 200)))
            .all()
        )
        for row in rows:
            rid = int(row.id)
            q = db.query(EventDelivery).filter(EventDelivery.id == rid)
            if row.status == "delivering":
                q = q.filter(EventDelivery.status == "delivering", EventDelivery.updated_at <= stale_before)
            else:
                q = q.filter(EventDelivery.status.in_(("pending", "retrying")))
            changed = q.update({"status": "delivering", "updated_at": now}, synchronize_session=False)
            if changed == 1:
                ids.append(rid)
            db.commit()
        return ids
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def deliver_delivery(delivery_id: int) -> dict[str, Any]:
    """执行单次已认领（status=delivering）的 HTTP 投递；HTTP 期间不持有 DB 会话或事务。"""
    # 1) 读取快照并释放会话
    db = SessionLocal()
    try:
        row = db.get(EventDelivery, delivery_id)
        if row is None or row.status != "delivering":
            return {"id": delivery_id, "skipped": True}
        sub = db.get(EventSubscription, int(row.subscription_id))
        if sub is None or not sub.enabled:
            now = datetime.now(timezone.utc)
            row.status = "canceled"
            row.last_error = "订阅不存在或已停用，投递取消"
            row.next_retry_at = None
            row.updated_at = now
            db.commit()
            return {"id": delivery_id, "status": "canceled"}
        url = str(row.target_url or sub.target_url)
        timeout_s = max(1.0, min(float(sub.timeout_seconds or 10), 60.0))
        try:
            secret = decrypt_secret(sub.secret_enc) if sub.secret_enc else ""
        except Exception as exc:  # noqa: BLE001
            secret = ""
            decrypt_err = f"secret decrypt failed: {exc}"
        else:
            decrypt_err = ""
        headers_extra = dict(sub.headers_json or {})
        payload = dict(row.payload or {})
        attempt_no = int(row.attempts or 0) + 1
        max_attempts = max(1, int(row.max_attempts or 4))
        base_sec = float(sub.retry_base_seconds if sub.retry_base_seconds is not None else 2)
        attempt_log = list(row.attempt_log or [])
    finally:
        db.close()

    if decrypt_err:
        status_code, ok_flag, err_msg, resp_snip, elapsed_ms = 0, False, decrypt_err, "", 0
        sig = ""
    else:
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        sig = build_signature(secret, body) if secret else ""
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "User-Agent": "Cenkor-DataHub-Webhook/1.0",
            "X-DataHub-Event": str(payload.get("type") or "unknown"),
            "X-DataHub-Delivery": str(delivery_id),
            "X-DataHub-Event-Id": str(payload.get("id") or ""),
            "X-DataHub-Timestamp": str(int(time.time())),
        }
        if sig:
            headers["X-DataHub-Signature"] = sig
        for hk, hv in headers_extra.items():
            if str(hk).lower() in RESERVED_HEADERS:
                continue
            if hv is not None:
                headers[str(hk)[:80]] = str(hv)[:512]

        started = time.perf_counter()
        status_code = 0
        ok_flag = False
        err_msg = ""
        resp_snip = ""
        try:
            with httpx.Client(timeout=timeout_s, follow_redirects=False) as client:
                resp = client.post(url, content=body, headers=headers)
            status_code = int(resp.status_code)
            ok_flag = 200 <= status_code < 300
            resp_snip = (resp.text or "")[:400]
            if not ok_flag:
                err_msg = f"HTTP {status_code}"
        except Exception as exc:  # noqa: BLE001 - 网络/超时错误统一进入重试判定
            err_msg = f"{type(exc).__name__}: {str(exc)[:200]}"
        elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))

    # 2) 独立短事务写结果
    db = SessionLocal()
    try:
        row = db.get(EventDelivery, delivery_id)
        if row is None or row.status != "delivering":
            db.rollback()
            return {"id": delivery_id, "stale_result_ignored": True}
        now = datetime.now(timezone.utc)
        entry = {
            "attempt": attempt_no,
            "at": now.isoformat(),
            "http_status": status_code,
            "ok": ok_flag,
            "error": err_msg[:200],
            "latency_ms": elapsed_ms,
        }
        row.attempts = attempt_no
        row.last_http_status = status_code or None
        row.last_error = "" if ok_flag else err_msg[:1000]
        row.response_snippet = resp_snip[:500]
        row.signature = sig
        row.attempt_log = (attempt_log + [entry])[-20:]
        row.updated_at = now
        if ok_flag:
            row.status = "succeeded"
            row.delivered_at = now
            row.next_retry_at = None
            final_status = "succeeded"
        elif attempt_no < max_attempts:
            delay = retry_delay_seconds(attempt_no, base_sec)
            row.status = "retrying"
            row.next_retry_at = now + timedelta(seconds=delay)
            final_status = "retrying"
        else:
            row.status = "failed"
            row.next_retry_at = None
            final_status = "failed"

        sub = db.get(EventSubscription, int(row.subscription_id))
        if sub is not None:
            sub.last_delivery_at = now
            sub.last_status = final_status
            sub.updated_at = now
        db.commit()
        return {
            "id": delivery_id,
            "status": final_status,
            "attempt": attempt_no,
            "http_status": status_code,
            "ok": ok_flag,
        }
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def dispatch_due_deliveries(limit: int = 20) -> dict[str, int]:
    """认领一批到期投递并执行（供 worker 投递泵调用；并发安全由条件 UPDATE 认领保证）。"""
    ids = _claim_ids(limit)
    stats = {"claimed": len(ids), "succeeded": 0, "retrying": 0, "failed": 0, "canceled": 0}
    for did in ids:
        try:
            res = deliver_delivery(did)
            st = str(res.get("status") or "")
            if st in stats:
                stats[st] += 1
        except Exception as exc:  # noqa: BLE001 - 单条异常不阻断整批
            logger.warning("[event-delivery] 投递异常 id=%s err=%s", did, str(exc)[:200])
    return stats


def new_secret() -> str:
    return "whsec_" + secrets.token_hex(24)
