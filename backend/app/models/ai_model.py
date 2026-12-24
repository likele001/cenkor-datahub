"""AI 模型模块 ORM（P1-7）：网关/模型/能力/路由/用量/配额/价目。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class AiGateway(Base):
    __tablename__ = "ai_gateways"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    base_url: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    api_key_enc: Mapped[str] = mapped_column(Text, nullable=False, default="")
    api_key_hint: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_test_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_test_ok: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class AiModel(Base):
    __tablename__ = "ai_models"
    __table_args__ = (UniqueConstraint("gateway_id", "code", name="ux_ai_models_gw_code"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    gateway_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ai_gateways.id", ondelete="CASCADE"), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    model_id: Mapped[str] = mapped_column(String(128), nullable=False)
    capability: Mapped[str] = mapped_column(String(32), nullable=False, default="chat")
    is_vision: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class AiCapability(Base):
    __tablename__ = "ai_capabilities"

    capability: Mapped[str] = mapped_column(String(32), primary_key=True)
    provider_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ai_gateways.id", ondelete="CASCADE"), nullable=True)
    model: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    params: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class AiRoute(Base):
    __tablename__ = "ai_routes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    scene: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ai_gateways.id", ondelete="CASCADE"), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    params: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class AiUsage(Base):
    __tablename__ = "ai_usage"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    scope: Mapped[str] = mapped_column(String(32), nullable=False, default="core")
    scope_key: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    model_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    model_id: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    gateway_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    capability: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    scene: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    error: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    over_quota: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    path: Mapped[str] = mapped_column(String(255), nullable=False, default="")


Index("ix_ai_usage_created_at", AiUsage.created_at)
Index("ix_ai_usage_scope_key", AiUsage.scope, AiUsage.scope_key)


class AiQuota(Base):
    __tablename__ = "ai_quota"
    __table_args__ = (UniqueConstraint("scope", "scope_key", name="ux_ai_quota_scope_key"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(32), nullable=False, default="global")
    scope_key: Mapped[str] = mapped_column(String(128), nullable=False, default="*")
    month_token_limit: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    policy: Mapped[str] = mapped_column(String(16), nullable=False, default="block")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class AiProbeLog(Base):
    __tablename__ = "ai_probe_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    gateway_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    gateway_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    model_pk: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    model_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    model_id: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    fallback_model_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")


Index("ix_ai_probe_log_created_at", AiProbeLog.created_at)
Index("ix_ai_probe_log_model_pk", AiProbeLog.model_pk, AiProbeLog.created_at)


class AiModelPrice(Base):
    __tablename__ = "ai_model_prices"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    model_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    input_price_per_1m: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    output_price_per_1m: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cached_price_per_1m: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    per_call_price: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    note: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
