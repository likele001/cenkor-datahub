"""AI 网关连通性测试与模型探活（P1-7）：写 probe_log、记录降级目标、连续失败审计告警。

AI_PROVIDER=rule 时绝不发起任何外网请求，直接返回 offline=True 并落探活记录。
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.core.audit import write_audit
from app.core.errors import ApiError
from app.models.ai_model import AiGateway, AiModel, AiProbeLog
from app.services.ai_client import _endpoint, _headers, ai_offline
from app.services.ai_metering import current_attr, record_usage
from app.services.ai_registry import resolve_candidates


def _consecutive_failures(db: Session, model_pk: int) -> int:
    rows = (
        db.query(AiProbeLog)
        .filter(AiProbeLog.model_pk == model_pk, AiProbeLog.error.notlike("rule 离线%"))
        .order_by(AiProbeLog.id.desc())
        .limit(10)
        .all()
    )
    n = 0
    for r in rows:
        if r.ok:
            break
        n += 1
    return n


def _fallback_for(db: Session, model: AiModel, gw: AiGateway) -> str:
    for c in resolve_candidates(db, capability=model.capability):
        if c.model_code == model.code and c.gateway_code == gw.code:
            continue
        return c.model_code
    return ""


def _probe_once(m: Any, *, timeout_seconds: int) -> tuple[bool, str]:
    url = _endpoint(m.base_url, "/chat/completions")
    payload: dict[str, Any] = {
        "model": m.model_id,
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 4,
        "stream": False,
    }
    payload.update(m.params or {})
    payload["max_tokens"] = 4
    headers = _headers(m)
    try:
        with httpx.Client(timeout=timeout_seconds) as client:
            resp = client.post(url, json=payload, headers=headers)
        if resp.status_code >= 400:
            return False, f"HTTP {resp.status_code}: {resp.text[:160]}"
        data = resp.json()
        if not isinstance(data, dict) or not (data.get("choices") or data.get("data")):
            return False, "响应缺少 choices/data"
        return True, ""
    except (httpx.HTTPError, ValueError) as exc:
        return False, (str(exc) or exc.__class__.__name__)[:200]


def test_gateway(
    db: Session,
    gw: AiGateway,
    *,
    model_code: str | None = None,
    user: Any = None,
    request: Any = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    q = db.query(AiModel).filter(AiModel.gateway_id == gw.id, AiModel.is_active.is_(True))
    if model_code:
        q = q.filter(AiModel.code == model_code)
    model = q.order_by(AiModel.is_default.desc(), AiModel.sort_order.asc(), AiModel.id.asc()).first()
    actor_id = int(user.id) if user is not None else None
    actor_name = str(getattr(user, "username", "system")) if user is not None else "system"

    if ai_offline():
        gw.last_test_at = now
        gw.last_test_ok = False
        db.commit()
        return {
            "ok": False,
            "offline": True,
            "error_code": "AI_PROVIDER_OFFLINE",
            "message": "当前 AI_PROVIDER=rule（离线规则模式），未发起外网请求；如需真实探活请切换为 llm",
            "gateway_code": gw.code,
            "tested_model": model.code if model else "",
            "tested_at": now.isoformat(),
        }

    from app.services.ai_registry import ResolvedModel
    from app.core.secrets import decrypt_secret

    started = time.perf_counter()
    ok = False
    err = ""
    tested_code = ""
    tested_mid = ""
    if model is not None:
        m = ResolvedModel(
            model_code=model.code,
            model_id=model.model_id,
            gateway_code=gw.code,
            base_url=gw.base_url,
            api_key=decrypt_secret(gw.api_key_enc) if gw.api_key_enc else "",
            capability=model.capability or "chat",
            params={},
            timeout_seconds=min(int(gw.timeout_seconds or 30), 30),
        )
        tested_code, tested_mid = m.model_code, m.model_id
        ok, err = _probe_once(m, timeout_seconds=m.timeout_seconds)
        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        record_usage(
            current_attr(scope="core", scope_key="ai:probe", source="ai:probe", scene=""),
            tokens_in=4 if ok else 0,
            tokens_out=2 if ok else 0,
            latency_ms=latency_ms,
            ok=ok,
            error=err,
            model_code=m.model_code,
            model_id=m.model_id,
            gateway_code=gw.code,
            capability=m.capability,
        )
    else:
        latency_ms = 0
        err = "该网关下无可用模型"

    gw.last_test_at = now
    gw.last_test_ok = bool(ok)
    db.commit()
    write_audit(
        db,
        "ai_gateway.test",
        request=request,
        actor_id=actor_id,
        actor_name=actor_name,
        target_type="ai_gateway",
        target_key=gw.code,
        detail={"ok": bool(ok), "latency_ms": latency_ms, "model_code": tested_code},
    )
    db.commit()
    return {
        "ok": bool(ok),
        "offline": False,
        "latency_ms": latency_ms,
        "error": err,
        "gateway_code": gw.code,
        "tested_model": tested_code,
        "tested_model_id": tested_mid,
        "tested_at": now.isoformat(),
    }


def probe_model(
    db: Session,
    model: AiModel,
    *,
    user: Any = None,
    request: Any = None,
) -> dict[str, Any]:
    gw = db.get(AiGateway, int(model.gateway_id))
    if gw is None:
        raise ApiError(404, "NOT_FOUND", "模型所属网关不存在")
    now = datetime.now(timezone.utc)
    actor_id = int(user.id) if user is not None else None
    actor_name = str(getattr(user, "username", "system")) if user is not None else "system"

    if ai_offline():
        log = AiProbeLog(
            created_at=now,
            gateway_id=gw.id,
            gateway_code=gw.code,
            model_pk=model.id,
            model_code=model.code,
            model_id=model.model_id,
            ok=False,
            latency_ms=0,
            error="rule 离线模式未发起外网请求",
            fallback_model_code="",
        )
        db.add(log)
        db.commit()
        return {
            "ok": False,
            "offline": True,
            "error_code": "AI_PROVIDER_OFFLINE",
            "message": "当前 AI_PROVIDER=rule（离线规则模式），未发起外网探活",
            "model_code": model.code,
            "model_id": model.model_id,
            "fallback_model_code": "",
            "consecutive_failures": 0,
        }

    from app.services.ai_registry import ResolvedModel
    from app.core.secrets import decrypt_secret

    m = ResolvedModel(
        model_code=model.code,
        model_id=model.model_id,
        gateway_code=gw.code,
        base_url=gw.base_url,
        api_key=decrypt_secret(gw.api_key_enc) if gw.api_key_enc else "",
        capability=model.capability or "chat",
        params={},
        timeout_seconds=min(int(gw.timeout_seconds or 30), 30),
    )
    started = time.perf_counter()
    ok, err = _probe_once(m, timeout_seconds=m.timeout_seconds)
    latency_ms = max(1, int((time.perf_counter() - started) * 1000))
    fallback_code = "" if ok else _fallback_for(db, model, gw)

    db.add(
        AiProbeLog(
            created_at=now,
            gateway_id=gw.id,
            gateway_code=gw.code,
            model_pk=model.id,
            model_code=model.code,
            model_id=model.model_id,
            ok=bool(ok),
            latency_ms=latency_ms,
            error=err,
            fallback_model_code=fallback_code,
        )
    )
    db.commit()
    record_usage(
        current_attr(scope="core", scope_key="ai:probe", source="ai:probe", scene=""),
        tokens_in=4 if ok else 0,
        tokens_out=2 if ok else 0,
        latency_ms=latency_ms,
        ok=ok,
        error=err,
        model_code=m.model_code,
        model_id=m.model_id,
        gateway_code=gw.code,
        capability=m.capability,
    )
    consec = 0 if ok else _consecutive_failures(db, int(model.id))
    if consec >= 3 and fallback_code:
        write_audit(
            db,
            "ai_model.probe_alert",
            request=request,
            actor_id=actor_id,
            actor_name=actor_name,
            target_type="ai_model",
            target_key=model.code,
            detail={
                "consecutive_failures": consec,
                "fallback_model_code": fallback_code,
                "error": err[:200],
            },
        )
        db.commit()
    return {
        "ok": bool(ok),
        "offline": False,
        "latency_ms": latency_ms,
        "error": err,
        "model_code": model.code,
        "model_id": model.model_id,
        "fallback_model_code": fallback_code,
        "degraded_to": fallback_code or None,
        "consecutive_failures": consec,
        "tested_at": now.isoformat(),
    }
