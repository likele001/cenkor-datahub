"""可观测性接口（C-01）：Prometheus 文本指标，仅内网或携带 token 可访问。"""
from __future__ import annotations

import hmac
import ipaddress

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response

from app.config import settings
from app.core.errors import ApiError
from app.core.net import client_ip
from app.core.observability import collect_metrics_text

root_router = APIRouter(tags=["observability"])
router = APIRouter(tags=["observability"])


def _is_internal_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address((ip or "").split("%")[0])
    except ValueError:
        return False
    return bool(addr.is_private or addr.is_loopback or addr.is_link_local)


def _provided_token(request: Request, query_token: str | None) -> str:
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return (query_token or request.headers.get("x-metrics-token") or "").strip()


def metrics_authorized(request: Request, query_token: str | None = None) -> bool:
    if _is_internal_ip(client_ip(request)):
        return True
    expected = settings.METRICS_TOKEN or ""
    provided = _provided_token(request, query_token)
    if not expected or not provided:
        return False
    return hmac.compare_digest(expected, provided)


def _render(request: Request, token: str | None) -> Response:
    if not settings.METRICS_ENABLED:
        raise ApiError(404, "NOT_FOUND", "metrics 未启用")
    if not metrics_authorized(request, token):
        raise ApiError(403, "FORBIDDEN", "metrics 仅允许内网或携带有效 token 访问")
    return Response(
        content=collect_metrics_text(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@root_router.get("/metrics")
def prometheus_metrics_root(request: Request, token: str | None = Query(default=None)) -> Response:
    return _render(request, token)


@router.get("/system/metrics")
def prometheus_metrics_api(request: Request, token: str | None = Query(default=None)) -> Response:
    return _render(request, token)
