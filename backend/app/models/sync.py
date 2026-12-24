"""采集域 ORM：data_source / data_connection / sync_job / sync_run / sync_cursor（02 篇第 3 节）。"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import BigInteger, Boolean, Date, DateTime, ForeignKey, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class DataSource(Base):
    __tablename__ = "data_source"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    biz_domain: Mapped[str] = mapped_column(String(32), nullable=False, default="general")
    owner_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id"))
    description: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    max_concurrency: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DataConnection(Base):
    __tablename__ = "data_connection"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("data_source.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False, default="default")
    config_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    secret_json_enc: Mapped[str] = mapped_column(Text, nullable=False, default="")
    conn_role: Mapped[str] = mapped_column(String(16), nullable=False, default="source")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    test_result: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class SyncJob(Base):
    __tablename__ = "sync_job"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    source_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("data_source.id", ondelete="CASCADE"), nullable=False)
    connection_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("data_connection.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="full")
    source_table: Mapped[str] = mapped_column(String(128), nullable=False)
    target_schema: Mapped[str] = mapped_column(String(64), nullable=False, default="ods")
    target_table: Mapped[str] = mapped_column(String(128), nullable=False)
    field_mapping: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    batch_size: Mapped[int] = mapped_column(Integer, nullable=False, default=5000)
    schedule_cron: Mapped[str] = mapped_column(String(64), nullable=False, default="0 2 * * *")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    retry_backoff_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    timeout_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=3600)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[str] = mapped_column(String(16), nullable=False, default="never")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SyncRun(Base):
    __tablename__ = "sync_run"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("sync_job.id", ondelete="CASCADE"), nullable=False)
    trigger_type: Mapped[str] = mapped_column(String(16), nullable=False, default="schedule")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rows_read: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    rows_written: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    error_msg: Mapped[str] = mapped_column(Text, nullable=False, default="")
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    biz_date: Mapped[date | None] = mapped_column(Date)
    detail_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)


class SyncJobDep(Base):
    """任务 DAG 依赖：job_id 依赖 depends_on_job_id（上游）。"""

    __tablename__ = "sync_job_dep"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("sync_job.id", ondelete="CASCADE"), nullable=False)
    depends_on_job_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sync_job.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class SyncCursor(Base):
    __tablename__ = "sync_cursor"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("sync_job.id", ondelete="CASCADE"), nullable=False)
    source_table: Mapped[str] = mapped_column(String(128), nullable=False)
    cursor_key: Mapped[str] = mapped_column(String(64), nullable=False, default="updated_at")
    cursor_value: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    meta_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class SyncAlert(Base):
    """同步任务失败告警（C-02）：一行 = 一次故障事件，恢复后原地置 resolved。"""

    __tablename__ = "sync_alert"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("sync_job.id", ondelete="CASCADE"), nullable=False)
    job_key: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    run_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("sync_run.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="firing")
    error_msg: Mapped[str] = mapped_column(Text, nullable=False, default="")
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    occurrences: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    first_failed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    last_failed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notify_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    notify_detail: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recovery_run_id: Mapped[int | None] = mapped_column(BigInteger)
    recovery_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recovery_notify_status: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    recovery_notify_detail: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
