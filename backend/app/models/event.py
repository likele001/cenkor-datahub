"""通用领域事件订阅与 Webhook 投递 ORM（P1-3）：event_catalog / event_subscription / event_delivery。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class EventCatalog(Base):
    __tablename__ = "event_catalog"

    event_type: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="general")
    description: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    payload_schema: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class EventSubscription(Base):
    __tablename__ = "event_subscription"
    __table_args__ = (Index("ix_event_subscription_enabled", "enabled"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    event_types: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    target_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    secret_enc: Mapped[str] = mapped_column(Text, nullable=False, default="")
    secret_hint: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    headers_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    retry_base_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    last_delivery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    created_by: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class EventDelivery(Base):
    __tablename__ = "event_delivery"
    __table_args__ = (
        Index("ix_event_delivery_event_id", "event_id"),
        Index("ix_event_delivery_status_next", "status", "next_retry_at"),
        Index("ix_event_delivery_sub_created", "subscription_id", "created_at"),
        Index("ix_event_delivery_type_created", "event_type", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    subscription_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("event_subscription.id", ondelete="CASCADE"), nullable=False
    )
    subscription_key: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    target_url: Mapped[str] = mapped_column(String(1024), nullable=False, default="")
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_http_status: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    response_snippet: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    signature: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    attempt_log: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    replay_of_id: Mapped[int | None] = mapped_column(BigInteger)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
