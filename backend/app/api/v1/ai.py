"""AI 问数网关（B-AI-01 ~ B-AI-04）：核心只做权限校验与委托，实现体在 ai-query 扩展。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.deps import CurrentUser, require_permission
from app.core.errors import ApiError
from app.core.response import ok
from app.extension.loader import manager

router = APIRouter(prefix="/ai", tags=["ai"])

_AI_QUERY = require_permission("datahub:ai:query")
_DASH_WRITE = require_permission("datahub:dashboard:write")


def _service() -> Any:
    rec = manager.records.get("ai-query")
    if rec is None or rec.status != "enabled" or not rec.loaded:
        raise ApiError(
            403,
            "EXTENSION_DISABLED",
            "扩展 ai-query 未启用",
            {"ext_key": "ai-query"},
        )
    router_mod = rec.modules.get("router")
    service = getattr(router_mod, "service", None) if router_mod is not None else None
    if service is None:
        raise ApiError(503, "DEPENDENCY_UNAVAILABLE", "ai-query 未提供问数服务实现")
    return service


class AskIn(BaseModel):
    question: str
    session_key: str | None = None
    limit: int | None = None
    intent: str | None = None
    metric_key: str | None = None


class Nl2SqlIn(BaseModel):
    question: str | None = None
    sql: str | None = None
    limit: int | None = None
    intent: str | None = None
    metric_key: str | None = None


class ExplainIn(BaseModel):
    question: str | None = None
    metric_key: str | None = None
    key: str | None = None


class SaveComponentIn(BaseModel):
    session_key: str
    message_id: int
    dashboard_key: str | None = None
    title: str | None = None
    chart_type: str | None = None


@router.get("/search")
def search_metrics(q: str = "", user: CurrentUser = Depends(_AI_QUERY)) -> dict:
    return ok(_service().search_metrics(user, q))


@router.post("/ask")
def ask(payload: AskIn, user: CurrentUser = Depends(_AI_QUERY)) -> dict:
    return ok(_service().ask(user, payload.model_dump()))


@router.post("/nl2sql")
def nl2sql(payload: Nl2SqlIn, user: CurrentUser = Depends(_AI_QUERY)) -> dict:
    return ok(_service().nl2sql(user, payload.model_dump()))


@router.post("/explain")
def explain(payload: ExplainIn, user: CurrentUser = Depends(_AI_QUERY)) -> dict:
    return ok(_service().explain_metric(user, payload.model_dump()))


@router.get("/conversations")
def list_conversations(user: CurrentUser = Depends(_AI_QUERY)) -> dict:
    return ok(_service().list_conversations(user))


@router.get("/conversations/{session_key}")
def get_conversation(session_key: str, user: CurrentUser = Depends(_AI_QUERY)) -> dict:
    return ok(_service().get_conversation(user, session_key))


@router.delete("/conversations/{session_key}")
def delete_conversation(session_key: str, user: CurrentUser = Depends(_AI_QUERY)) -> dict:
    return ok(_service().delete_conversation(user, session_key))


@router.post("/save-component")
def save_component(
    payload: SaveComponentIn,
    user: CurrentUser = Depends(_AI_QUERY),
    _dash: CurrentUser = Depends(_DASH_WRITE),
) -> dict:
    return ok(_service().save_component(user, payload.model_dump()))
