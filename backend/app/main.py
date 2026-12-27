"""FastAPI 入口。启动顺序：配置 → 中间件 → 核心路由 → （M0-06 起）扩展宿主 → 就绪。"""
from __future__ import annotations

import logging
import time

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1 import (
    ai,
    ai_models,
    ai_usage,
    alerts,
    audit_logs,
    auth,
    catalog,
    cdc,
    dashboards,
    data_service,
    datasets,
    enterprise,
    events,
    exports,
    extensions,
    health,
    lineage,
    market,
    master_data,
    metrics,
    notify_channels,
    observability,
    permissions,
    quality,
    search,
    sources,
    sync_alerts,
    users,
    ws,
)
from app.config import enforce_prod_secret, settings
from app.core import enterprise as enterprise_hooks
from app.core.audit import set_trace_id
from app.core.errors import ApiError
from app.core.metrics import record_http_request
from app.core.net import client_ip
from app.core.ratelimit import LIMITER
from app.core.response import fail, new_trace_id
from app.extension.loader import manager
from app.services.ai_metering import AiMeteringMiddleware

logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("datahub")

app = FastAPI(title=settings.APP_NAME, version=settings.version, docs_url="/docs")

if settings.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

# AI 用量归属 ContextVar（纯 ASGI，不破坏上下文传播）
app.add_middleware(AiMeteringMiddleware)


_RATE_EXEMPT_PREFIXES = ("/api/v1/health", "/api/ws", "/docs", "/openapi.json", "/redoc")
_RATE_EXEMPT_EXACT = {"/metrics", "/api/v1/system/metrics"}
_METRICS_EXEMPT = {"/metrics", "/api/v1/system/metrics"}


def _rate_exempt(path: str) -> bool:
    if path in _RATE_EXEMPT_EXACT:
        return True
    return any(path.startswith(prefix) for prefix in _RATE_EXEMPT_PREFIXES)


def _rate_bucket(path: str) -> tuple[str, int]:
    if path.startswith("/api/v1/auth/login"):
        return "login", settings.RATE_LIMIT_LOGIN_PER_MIN
    if path.startswith("/api/v1/market"):
        return "market", settings.RATE_LIMIT_MARKET_PER_MIN
    if (
        path.startswith("/api/v1/metrics")
        or path.startswith("/api/v1/datasets")
        or path.startswith("/api/v1/dashboards")
        or "/query" in path
    ):
        return "query", settings.RATE_LIMIT_QUERY_PER_MIN
    return "default", settings.RATE_LIMIT_DEFAULT_PER_MIN


@app.middleware("http")
async def rate_limit(request: Request, call_next):
    """按桶 + 来源 IP 限流（C-03）；超限返回 429 与 Retry-After。"""
    path = request.url.path
    if settings.RATE_LIMIT_ENABLED and request.method != "OPTIONS" and not _rate_exempt(path):
        bucket, limit = _rate_bucket(path)
        allowed, retry_after = LIMITER.check(f"{bucket}:{client_ip(request)}", limit)
        if not allowed:
            trace_id = getattr(request.state, "trace_id", None)
            return JSONResponse(
                status_code=429,
                content=fail(
                    429,
                    "请求过于频繁，请稍后重试",
                    {"error": "RATE_LIMITED", "retry_after": retry_after},
                    trace_id,
                ),
                headers={"Retry-After": str(retry_after)},
            )
    return await call_next(request)


@app.middleware("http")
async def attach_workspace(request: Request, call_next):
    """企业增强：从 X-Workspace 头或 workspace 查询参数解析当前工作空间（未启用扩展时无副作用）。"""
    code = request.headers.get("X-Workspace") or request.query_params.get("workspace")
    token = enterprise_hooks.set_workspace_code(code)
    try:
        return await call_next(request)
    finally:
        enterprise_hooks.reset_workspace_code(token)


@app.middleware("http")
async def attach_trace_id(request: Request, call_next):
    """每请求生成 trace_id，透传到响应头与响应体，并记录 HTTP 指标。"""
    request.state.trace_id = request.headers.get("X-Trace-Id") or new_trace_id()
    set_trace_id(request.state.trace_id)
    started = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Trace-Id"] = request.state.trace_id
        return response
    finally:
        path = request.url.path
        if settings.METRICS_ENABLED and path not in _METRICS_EXEMPT:
            route = request.scope.get("route")
            route_path = getattr(route, "path", None) or "unmatched"
            record_http_request(request.method, route_path, status_code, time.perf_counter() - started)


@app.exception_handler(ApiError)
async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.http_status,
        content=fail(exc.http_status, exc.message, exc.data(), getattr(request.state, "trace_id", None)),
    )


@app.exception_handler(RequestValidationError)
async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = [
        {"field": ".".join(str(x) for x in e.get("loc", ())), "message": e.get("msg", "")}
        for e in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content=fail(
            422,
            "参数校验失败",
            {"error": "VALIDATION_FAILED", "errors": errors},
            getattr(request.state, "trace_id", None),
        ),
    )


app.include_router(health.router, prefix="/api/v1")
app.include_router(auth.router, prefix="/api/v1")
app.include_router(users.router, prefix="/api/v1")
app.include_router(metrics.router, prefix="/api/v1")
app.include_router(metrics.dimensions_router, prefix="/api/v1")
app.include_router(datasets.router, prefix="/api/v1")
app.include_router(lineage.router, prefix="/api/v1")
app.include_router(quality.router, prefix="/api/v1")
app.include_router(catalog.router, prefix="/api/v1")
app.include_router(permissions.router, prefix="/api/v1")
app.include_router(audit_logs.router, prefix="/api/v1")
app.include_router(dashboards.router, prefix="/api/v1")
app.include_router(data_service.router, prefix="/api/v1")
app.include_router(master_data.router, prefix="/api/v1")
app.include_router(ai.router, prefix="/api/v1")
app.include_router(ai_models.router, prefix="/api/v1")
app.include_router(ai_usage.router, prefix="/api/v1")
app.include_router(enterprise.router, prefix="/api/v1")
app.include_router(alerts.router, prefix="/api/v1")
app.include_router(sources.router, prefix="/api/v1")
app.include_router(sync_alerts.router, prefix="/api/v1")
app.include_router(notify_channels.router, prefix="/api/v1")
app.include_router(events.router, prefix="/api/v1")
app.include_router(exports.router, prefix="/api/v1")
app.include_router(cdc.router, prefix="/api/v1")
app.include_router(search.router, prefix="/api/v1")
app.include_router(extensions.router, prefix="/api/v1")
app.include_router(market.router, prefix="/api/v1")
app.include_router(observability.router, prefix="/api/v1")
app.include_router(observability.root_router)
app.include_router(ws.router, prefix="/api")


@app.on_event("startup")
def on_startup() -> None:
    from app.extension import licensing

    licensing.start_watchdog()
    enforce_prod_secret()
    manager.startup(app)
    logger.info(
        "[datahub] started version=%s env=%s extensions_enabled=%s",
        settings.version,
        settings.APP_ENV,
        settings.EXTENSIONS_ENABLED,
    )
