"""异步导出任务 ORM（P1-4）：export_job。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class ExportJob(Base):
    __tablename__ = "export_job"
    __table_args__ = (
        Index("ix_export_job_status_created", "status", "created_at"),
        Index("ix_export_job_user_created", "user_id", "created_at"),
        Index("ix_export_job_token_hash", "download_token_hash"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_no: Mapped[str] = mapped_column(String(48), nullable=False, unique=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    username: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    target_type: Mapped[str] = mapped_column(String(32), nullable=False, default="metric")
    target_key: Mapped[str] = mapped_column(String(128), nullable=False)
    format: Mapped[str] = mapped_column(String(16), nullable=False, default="csv")
    query_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    target_version: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    bucket: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    object_key: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    columns_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    masks_applied: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    error_message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    download_token_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    download_token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    download_token_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
