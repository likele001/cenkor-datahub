"""实时 CDC 链路状态（P1-6）：cdc_stream_state。

一行对应一个 mode=cdc 的 sync_job 的实时监听状态；断点本身仍落在 sync_cursor.meta_json
（MySQL binlog file/pos、PostgreSQL LSN、Kafka 分区 offsets），本表负责可观测字段。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class CdcStreamState(Base):
    __tablename__ = "cdc_stream_state"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sync_job.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    job_key: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    connector_type: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    transport: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="stopped")
    checkpoint: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    events_total: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    events_applied: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    deletes_applied: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_batch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lag_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reconnects: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    last_ads_refresh_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_ads_refresh_ok: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_ads_refresh_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_ads_refresh_error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
