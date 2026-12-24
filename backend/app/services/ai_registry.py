"""AI 模型注册与运行时解析（P1-7）：DB 优先、env 兜底、内存解密、参数白名单。

解析链（对齐方案 7.4）：
  0) 调用方显式传 model_code（业务编码）→ 指定模型（跨同名网关可降级）
  1) scene → ai_routes 按 priority 升序命中
  2) capability（或场景默认能力）→ ai_capabilities 命中
  3) ai_models.is_default 且 is_active → 默认模型
  4) .env 兜底（AI_BASE_URL + AI_CHAT_MODEL / AI_EMBED_MODEL / AI_VISION_MODEL / AI_IMAGE_MODEL / AI_DEFAULT_MODEL）
  5) 仍无 → AiNotConfiguredError
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.core.secrets import decrypt_secret
from app.db import SessionLocal
from app.models.ai_model import AiCapability, AiGateway, AiModel, AiRoute

SCENE_CAPABILITY: dict[str, str] = {
    "nl2sql": "chat",
    "metric_explain": "chat",
    "anomaly_reason": "chat",
    "lineage_summary": "chat",
    "asset_search": "embedding",
    "vision_ocr": "vision",
    "image": "image",
}

STRUCTURED_SCENES = {"nl2sql", "metric_explain", "anomaly_reason", "lineage_summary"}

# 参数白名单：type + 上下界 / 枚举（未声明字段一律裁剪）
PARAM_SPECS: dict[str, dict[str, tuple]] = {
    "chat": {
        "temperature": ("float", 0.0, 2.0),
        "max_tokens": ("int", 1, 32000),
        "top_p": ("float", 0.0, 1.0),
        "frequency_penalty": ("float", -2.0, 2.0),
        "thinking": ("bool",),
    },
    "vision": {
        "detail": ("enum", ("low", "high", "auto")),
        "thinking": ("bool",),
    },
    "embedding": {
        "dim": ("int", 1, 2000),
        "batch": ("int", 1, 256),
        "dimensions": ("int", 256, 2000),
    },
    "rerank": {
        "top_n": ("int", 1, 100),
        "return_documents": ("bool",),
    },
    "image": {
        "size": ("str",),
        "quality": ("str",),
        "n": ("int", 1, 4),
        "style": ("str",),
    },
}


class AiNotConfiguredError(Exception):
    pass


@dataclass
class ResolvedModel:
    model_code: str
    model_id: str
    gateway_code: str
    base_url: str
    api_key: str = field(default="", repr=False)
    capability: str = "chat"
    scene: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    timeout_seconds: int = 30
    max_retries: int = 1


def filter_params(capability: str, params: dict[str, Any] | None, *, structured: bool = False) -> dict[str, Any]:
    spec = PARAM_SPECS.get(capability, {})
    src = dict(params or {})
    out: dict[str, Any] = {}
    for k, v in src.items():
        rule = spec.get(k)
        if rule is None or v is None:
            continue
        kind = rule[0]
        try:
            if kind == "bool":
                if isinstance(v, bool):
                    out[k] = v
            elif kind == "int":
                if isinstance(v, bool):
                    continue
                iv = int(v)
                out[k] = max(rule[1], min(rule[2], iv))
            elif kind == "float":
                if isinstance(v, bool):
                    continue
                fv = float(v)
                out[k] = round(max(rule[1], min(rule[2], fv)), 4)
            elif kind == "enum":
                sv = str(v)
                if sv in rule[1]:
                    out[k] = sv
            elif kind == "str":
                if isinstance(v, str) and v.strip():
                    out[k] = v.strip()[:64]
        except (TypeError, ValueError):
            continue
    if structured and capability == "chat":
        out["thinking"] = False
    return out


def _cap_params(db: Session, capability: str) -> dict[str, Any]:
    row = db.query(AiCapability).filter(AiCapability.capability == capability, AiCapability.enabled.is_(True)).first()
    return dict(row.params or {}) if row else {}


def _build_resolved(
    model: AiModel,
    gw: AiGateway,
    *,
    capability: str,
    scene: str,
    merged_params: dict[str, Any],
    structured: bool,
) -> ResolvedModel | None:
    if not model.is_active or not gw.enabled or not (gw.base_url or "").strip():
        return None
    return ResolvedModel(
        model_code=model.code,
        model_id=model.model_id,
        gateway_code=gw.code,
        base_url=gw.base_url.strip(),
        api_key=decrypt_secret(gw.api_key_enc) if gw.api_key_enc else "",
        capability=capability or model.capability or "chat",
        scene=scene or "",
        params=filter_params(capability or model.capability, merged_params, structured=structured),
        timeout_seconds=max(1, int(gw.timeout_seconds or settings.AI_TIMEOUT_SECONDS or 30)),
        max_retries=max(0, min(int(gw.max_retries if gw.max_retries is not None else 1), 5)),
    )


def _find_model_on_gateway(db: Session, gw_id: int, ref: str, capability: str = "") -> AiModel | None:
    rows = (
        db.query(AiModel)
        .filter(AiModel.gateway_id == gw_id, AiModel.is_active.is_(True))
        .order_by(AiModel.sort_order.asc(), AiModel.id.asc())
        .all()
    )
    for m in rows:
        if m.code == ref and (not capability or m.capability == capability):
            return m
    for m in rows:
        if m.model_id == ref and (not capability or m.capability == capability):
            return m
    for m in rows:
        if m.code == ref:
            return m
    for m in rows:
        if m.model_id == ref:
            return m
    return None


def _env_candidate(capability: str, scene: str, extra_params: dict[str, Any] | None, structured: bool) -> ResolvedModel | None:
    base_url = (settings.AI_BASE_URL or "").strip()
    model_by_cap = {
        "chat": settings.AI_CHAT_MODEL or settings.AI_DEFAULT_MODEL,
        "embedding": settings.AI_EMBED_MODEL or settings.AI_DEFAULT_MODEL,
        "vision": settings.AI_VISION_MODEL or settings.AI_CHAT_MODEL or settings.AI_DEFAULT_MODEL,
        "image": settings.AI_IMAGE_MODEL or settings.AI_DEFAULT_MODEL,
        "rerank": settings.AI_DEFAULT_MODEL,
    }
    model_id = (model_by_cap.get(capability) or settings.AI_DEFAULT_MODEL or "").strip()
    if not base_url or not model_id:
        return None
    merged = dict(_env_cap_params(capability))
    merged.update(extra_params or {})
    return ResolvedModel(
        model_code=f"env-{capability}",
        model_id=model_id,
        gateway_code="env-fallback",
        base_url=base_url,
        api_key=settings.AI_API_KEY or "",
        capability=capability,
        scene=scene,
        params=filter_params(capability, merged, structured=structured),
        timeout_seconds=max(1, int(settings.AI_TIMEOUT_SECONDS or 30)),
        max_retries=max(0, int(settings.AI_MAX_RETRIES or 1)),
    )


def _env_cap_params(capability: str) -> dict[str, Any]:
    return {}


def resolve_candidates(
    db: Session | None = None,
    *,
    scene: str | None = None,
    capability: str | None = None,
    model_code: str | None = None,
    gateway_id: int | None = None,
    params: dict[str, Any] | None = None,
    structured: bool = False,
) -> list[ResolvedModel]:
    own = db is None
    session = db or SessionLocal()
    try:
        scene_val = (scene or "").strip()
        cap_val = (capability or SCENE_CAPABILITY.get(scene_val, "chat")).strip()
        structured_eff = structured or scene_val in STRUCTURED_SCENES
        out: list[ResolvedModel] = []
        seen: set[tuple[str, str]] = set()

        def push(m: ResolvedModel | None) -> None:
            if m is None:
                return
            key = (m.gateway_code, m.model_code)
            if key in seen:
                return
            seen.add(key)
            out.append(m)

        if model_code:
            q = (
                session.query(AiModel, AiGateway)
                .join(AiGateway, AiGateway.id == AiModel.gateway_id)
                .filter(AiModel.code == model_code, AiModel.is_active.is_(True), AiGateway.enabled.is_(True))
            )
            if gateway_id is not None:
                q = q.filter(AiGateway.id == gateway_id)
            for m, g in q.order_by(AiModel.is_default.desc(), AiModel.sort_order.asc(), AiModel.id.asc()).all():
                base = _cap_params(session, m.capability)
                base.update(params or {})
                push(_build_resolved(m, g, capability=m.capability, scene=scene_val, merged_params=base, structured=structured_eff))
            if out:
                return out

        # 1. scene 路由
        if scene_val:
            routes = (
                session.query(AiRoute)
                .filter(AiRoute.scene == scene_val, AiRoute.enabled.is_(True))
                .order_by(AiRoute.priority.asc(), AiRoute.id.asc())
                .all()
            )
            for r in routes:
                m = _find_model_on_gateway(session, int(r.provider_id), r.model, cap_val)
                if m is None:
                    continue
                g = session.get(AiGateway, int(r.provider_id))
                if g is None:
                    continue
                merged = _cap_params(session, m.capability)
                merged.update(r.params or {})
                merged.update(params or {})
                push(_build_resolved(m, g, capability=m.capability, scene=scene_val, merged_params=merged, structured=structured_eff))
            if out and not capability:
                # 场景路由命中后仍把能力兜底与默认模型附在尾部供故障转移
                pass

        # 2. capability 默认
        cap_row = (
            session.query(AiCapability)
            .filter(AiCapability.capability == cap_val, AiCapability.enabled.is_(True))
            .first()
        )
        if cap_row is not None and cap_row.provider_id and cap_row.model:
            m = _find_model_on_gateway(session, int(cap_row.provider_id), cap_row.model, cap_val)
            if m is not None:
                g = session.get(AiGateway, int(cap_row.provider_id))
                if g is not None:
                    merged = dict(cap_row.params or {})
                    merged.update(params or {})
                    push(_build_resolved(m, g, capability=m.capability, scene=scene_val, merged_params=merged, structured=structured_eff))

        # 3. 模型 is_default
        defaults = (
            session.query(AiModel, AiGateway)
            .join(AiGateway, AiGateway.id == AiModel.gateway_id)
            .filter(
                AiModel.is_default.is_(True),
                AiModel.is_active.is_(True),
                AiModel.capability == cap_val,
                AiGateway.enabled.is_(True),
            )
            .order_by(AiModel.sort_order.asc(), AiModel.id.asc())
            .all()
        )
        for m, g in defaults:
            merged = dict(params or {})
            push(_build_resolved(m, g, capability=m.capability, scene=scene_val, merged_params=merged, structured=structured_eff))

        # 4. env 兜底
        env_c = _env_candidate(cap_val, scene_val, params, structured_eff)
        push(env_c)
        return out
    finally:
        if own:
            session.close()


def resolve_runtime(
    db: Session | None = None,
    *,
    scene: str | None = None,
    capability: str | None = None,
    model_code: str | None = None,
    gateway_id: int | None = None,
    params: dict[str, Any] | None = None,
    structured: bool = False,
) -> ResolvedModel:
    cands = resolve_candidates(
        db,
        scene=scene,
        capability=capability,
        model_code=model_code,
        gateway_id=gateway_id,
        params=params,
        structured=structured,
    )
    if not cands:
        raise AiNotConfiguredError("未配置可用 AI 模型：请到「AI 模型与用量」配置网关/模型/场景路由，或配置 .env 兜底键")
    return cands[0]
