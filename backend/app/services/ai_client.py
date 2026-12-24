"""统一 AI 模型调用客户端（P1-7）：chat / embedding / vision / rerank，OpenAI 兼容协议。

- `AI_PROVIDER=rule`（默认）时拒绝一切外网模型调用（抛 AiOfflineError），零 HTTP 请求；
- 按场景候选列表自动故障转移：主模型 5xx/超时后自动切备用模型，并将故障模型加入 30s 冷却；
- 调用前配额预检（block 抛 429 不降级绕过配额，warn 打标 over_quota）；
- 每次调用（含失败）独立事务写入 ai_usage；API Key 只进 Authorization 头，绝不打印或落库。
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any

import httpx

from app.config import settings
from app.core.errors import ApiError
from app.services.ai_metering import (
    AiQuotaExceeded,
    check_quota,
    current_attr,
    record_usage,
)
from app.services.ai_registry import ResolvedModel, resolve_candidates

logger = logging.getLogger(__name__)

_COOLDOWN_SECONDS = 30.0
_BROKEN: dict[tuple[str, str], float] = {}
_LOCK = threading.Lock()


class AiOfflineError(ApiError):
    def __init__(self, message: str = "AI_PROVIDER=rule（离线规则模式），未发起外网模型调用"):
        super().__init__(503, "AI_PROVIDER_OFFLINE", message)


class AiCallError(ApiError):
    def __init__(self, message: str):
        super().__init__(502, "AI_CALL_FAILED", message)


def ai_offline() -> bool:
    return str(getattr(settings, "AI_PROVIDER", "rule") or "rule").strip().lower() != "llm"


def _endpoint(base_url: str, suffix: str) -> str:
    base = base_url.strip().rstrip("/")
    if base.endswith(suffix):
        return base
    if not re.search(r"/v\d+([.-][a-z0-9]+)*$", base):
        base += "/v1"
    return base + suffix


def _is_broken(m: ResolvedModel) -> bool:
    with _LOCK:
        until = _BROKEN.get((m.gateway_code, m.model_code), 0.0)
        return until > time.monotonic()


def _mark_broken(m: ResolvedModel) -> None:
    with _LOCK:
        _BROKEN[(m.gateway_code, m.model_code)] = time.monotonic() + _COOLDOWN_SECONDS


def _clear_broken(m: ResolvedModel) -> None:
    with _LOCK:
        _BROKEN.pop((m.gateway_code, m.model_code), None)


def _headers(m: ResolvedModel) -> dict[str, str]:
    return {"Authorization": f"Bearer {m.api_key}"} if m.api_key else {}


def _tokens(data: dict[str, Any]) -> tuple[int, int]:
    u = data.get("usage") or {}
    if not isinstance(u, dict):
        return 0, 0
    ti = u.get("prompt_tokens", u.get("input_tokens", 0)) or 0
    to = u.get("completion_tokens", u.get("output_tokens", 0)) or 0
    return int(ti), int(to)


def _call_with_failover(
    *,
    path_suffix: str,
    capability: str,
    payload_extra: dict[str, Any],
    scene: str | None,
    model_code: str | None,
    params: dict[str, Any] | None,
    structured: bool,
    attr: dict[str, Any],
    parse: Any,
) -> dict[str, Any]:
    candidates = resolve_candidates(
        scene=scene,
        capability=capability,
        model_code=model_code,
        params=params,
        structured=structured,
    )
    if not candidates:
        raise ApiError(503, "AI_NOT_CONFIGURED", "未配置可用 AI 模型（AiNotConfiguredError）")

    if ai_offline():
        check_quota(attr, candidates[0])
        raise AiOfflineError()

    last_err = ""
    tried = 0
    for idx, m in enumerate(candidates):
        if _is_broken(m):
            continue
        tried += 1
        over_warn = check_quota(attr, m)
        url = _endpoint(m.base_url, path_suffix)
        payload = {"model": m.model_id, **payload_extra, **m.params}
        started = time.perf_counter()
        attempt_err = ""
        for attempt in range(m.max_retries + 1):
            try:
                with httpx.Client(timeout=m.timeout_seconds) as client:
                    resp = client.post(url, json=payload, headers=_headers(m))
                latency_ms = max(1, int((time.perf_counter() - started) * 1000))
                if resp.status_code >= 400:
                    attempt_err = f"HTTP {resp.status_code}: {resp.text[:180]}"
                    # 4xx（除 429 限流）属确定性请求错误，不在同一模型上重试
                    if 400 <= resp.status_code < 500 and resp.status_code != 429:
                        break
                    continue
                data = resp.json()
                result = parse(data)
                ti, to = _tokens(data)
                record_usage(
                    attr,
                    tokens_in=ti,
                    tokens_out=to,
                    latency_ms=latency_ms,
                    ok=True,
                    over_quota=over_warn,
                    model_code=m.model_code,
                    model_id=m.model_id,
                    gateway_code=m.gateway_code,
                    capability=capability,
                )
                _clear_broken(m)
                result.update(
                    {
                        "model_code": m.model_code,
                        "model_id": m.model_id,
                        "gateway_code": m.gateway_code,
                        "capability": capability,
                        "latency_ms": latency_ms,
                        "fallback": idx > 0,
                        "over_quota": over_warn,
                        "params_sent": {
                            k: v for k, v in payload.items() if k not in ("messages", "input", "documents", "query")
                        },
                    }
                )
                return result
            except (httpx.HTTPError, ValueError) as exc:
                latency_ms = max(1, int((time.perf_counter() - started) * 1000))
                attempt_err = str(exc)[:200] or exc.__class__.__name__
                continue
        _mark_broken(m)
        last_err = f"{m.model_code}({m.model_id}): {attempt_err}"
        record_usage(
            attr,
            tokens_in=0,
            tokens_out=0,
            latency_ms=max(0, int((time.perf_counter() - started) * 1000)),
            ok=False,
            error=attempt_err,
            over_quota=over_warn,
            model_code=m.model_code,
            model_id=m.model_id,
            gateway_code=m.gateway_code,
            capability=capability,
        )
        logger.warning("[ai-client] 候选模型失败，尝试降级: %s", last_err)
        continue

    raise AiCallError(f"所有候选 AI 模型均不可用（尝试 {tried} 个）：{last_err}")


def _parse_chat(data: dict[str, Any]) -> dict[str, Any]:
    choices = data.get("choices") or []
    msg = (choices[0].get("message") or {}) if choices and isinstance(choices[0], dict) else {}
    content = msg.get("content")
    if content is None:
        content = msg.get("reasoning_content") or ""
    return {"content": content if isinstance(content, str) else str(content), "message": msg}


def chat(
    messages: list[dict[str, Any]],
    *,
    scene: str | None = None,
    capability: str = "chat",
    model_code: str | None = None,
    params: dict[str, Any] | None = None,
    json_mode: bool = False,
    scope: str | None = None,
    scope_key: str | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    from app.services.ai_registry import STRUCTURED_SCENES

    structured = bool(json_mode or (scene in STRUCTURED_SCENES if scene else False))
    attr = current_attr(scope=scope, scope_key=scope_key, source=source, scene=scene or "")
    return _call_with_failover(
        path_suffix="/chat/completions",
        capability=capability,
        payload_extra={"messages": list(messages)},
        scene=scene,
        model_code=model_code,
        params=params,
        structured=structured,
        attr=attr,
        parse=_parse_chat,
    )


def embed(
    texts: list[str] | str,
    *,
    scene: str | None = None,
    model_code: str | None = None,
    params: dict[str, Any] | None = None,
    scope: str | None = None,
    scope_key: str | None = None,
) -> dict[str, Any]:
    attr = current_attr(scope=scope, scope_key=scope_key, source="embedding", scene=scene or "")
    cleaned_params = dict(params or {})
    if "dim" in cleaned_params and "dimensions" not in cleaned_params:
        cleaned_params["dimensions"] = cleaned_params["dim"]
    return _call_with_failover(
        path_suffix="/embeddings",
        capability="embedding",
        payload_extra={"input": texts},
        scene=scene,
        model_code=model_code,
        params=cleaned_params,
        structured=False,
        attr=attr,
        parse=lambda data: {"embeddings": [d.get("embedding") for d in (data.get("data") or [])]},
    )


def rerank(
    query: str,
    documents: list[str],
    *,
    scene: str | None = "asset_search",
    model_code: str | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    attr = current_attr(scene=scene or "")
    return _call_with_failover(
        path_suffix="/rerank",
        capability="rerank",
        payload_extra={"query": query, "documents": list(documents)},
        scene=scene,
        model_code=model_code,
        params=params,
        structured=False,
        attr=attr,
        parse=lambda data: {"results": data.get("results") or []},
    )


def vision(
    messages: list[dict[str, Any]],
    *,
    scene: str | None = "vision_ocr",
    model_code: str | None = None,
    params: dict[str, Any] | None = None,
    scope: str | None = None,
    scope_key: str | None = None,
) -> dict[str, Any]:
    return chat(
        messages,
        scene=scene,
        capability="vision",
        model_code=model_code,
        params=params,
        scope=scope,
        scope_key=scope_key,
        source="vision",
    )


__all__ = [
    "chat", "embed", "rerank", "vision", "ai_offline",
    "AiOfflineError", "AiCallError", "AiQuotaExceeded",
]
