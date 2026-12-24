"""调度增强（C-05）：重试/超时/并发/补数/DAG 依赖

Revision ID: 20261223_1100_schedule_enhance
Revises: 20261223_1000_security_baseline
Create Date: 2026-12-23 11:00:00
"""
from __future__ import annotations

from alembic import op

revision = "20261223_1100_schedule_enhance"
down_revision = "20261223_1000_security_baseline"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS: list[str] = [
    # 任务运行时策略：可配置重试次数/退避、超时熔断
    "ALTER TABLE sync_job ADD COLUMN max_retries integer NOT NULL DEFAULT 3",
    "ALTER TABLE sync_job ADD COLUMN retry_backoff_sec integer NOT NULL DEFAULT 5",
    "ALTER TABLE sync_job ADD COLUMN timeout_sec integer NOT NULL DEFAULT 3600",
    "ALTER TABLE sync_job ADD CONSTRAINT ck_sync_job_retries CHECK (max_retries BETWEEN 0 AND 10)",
    "ALTER TABLE sync_job ADD CONSTRAINT ck_sync_job_backoff CHECK (retry_backoff_sec BETWEEN 0 AND 3600)",
    "ALTER TABLE sync_job ADD CONSTRAINT ck_sync_job_timeout CHECK (timeout_sec BETWEEN 0 AND 86400)",
    # 数据源并发上限（0 = 不限制，仅受全局上限约束）
    "ALTER TABLE data_source ADD COLUMN max_concurrency integer NOT NULL DEFAULT 1",
    "ALTER TABLE data_source ADD CONSTRAINT ck_data_source_concurrency CHECK (max_concurrency BETWEEN 0 AND 64)",
    # 运行记录：补数业务日期 + 阶段耗时/错误堆栈等明细
    "ALTER TABLE sync_run ADD COLUMN biz_date date NULL",
    "ALTER TABLE sync_run ADD COLUMN detail_json jsonb NOT NULL DEFAULT '{}'::jsonb",
    # 运行状态扩展：取消（cancelled）与依赖跳过（skipped）
    "ALTER TABLE sync_run DROP CONSTRAINT ck_sync_run_status",
    "ALTER TABLE sync_run ADD CONSTRAINT ck_sync_run_status CHECK (status IN ('running','success','failed','partial','cancelled','skipped'))",
    "ALTER TABLE sync_job DROP CONSTRAINT ck_sync_job_status",
    "ALTER TABLE sync_job ADD CONSTRAINT ck_sync_job_status CHECK (last_status IN ('never','running','success','failed','skipped','cancelled'))",
    "CREATE INDEX ix_sync_run_status_started ON sync_run (status, started_at DESC)",
    "CREATE INDEX ix_sync_run_biz_date ON sync_run (job_id, biz_date)",
    # DAG 任务依赖
    """
    CREATE TABLE sync_job_dep (
        id                 bigserial   PRIMARY KEY,
        job_id             bigint      NOT NULL REFERENCES sync_job(id) ON DELETE CASCADE,
        depends_on_job_id  bigint      NOT NULL REFERENCES sync_job(id) ON DELETE CASCADE,
        created_at         timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT uq_sync_job_dep UNIQUE (job_id, depends_on_job_id),
        CONSTRAINT ck_sync_job_dep_self CHECK (job_id <> depends_on_job_id)
    )
    """,
    "CREATE INDEX ix_sync_job_dep_upstream ON sync_job_dep (depends_on_job_id)",
]

DOWNGRADE_STATEMENTS: list[str] = [
    "DROP TABLE IF EXISTS sync_job_dep",
    "DROP INDEX IF EXISTS ix_sync_run_biz_date",
    "DROP INDEX IF EXISTS ix_sync_run_status_started",
    "ALTER TABLE sync_job DROP CONSTRAINT IF EXISTS ck_sync_job_status",
    "ALTER TABLE sync_job ADD CONSTRAINT ck_sync_job_status CHECK (last_status IN ('never','running','success','failed'))",
    "ALTER TABLE sync_run DROP CONSTRAINT IF EXISTS ck_sync_run_status",
    "ALTER TABLE sync_run ADD CONSTRAINT ck_sync_run_status CHECK (status IN ('running','success','failed','partial'))",
    "ALTER TABLE sync_run DROP COLUMN IF EXISTS detail_json",
    "ALTER TABLE sync_run DROP COLUMN IF EXISTS biz_date",
    "ALTER TABLE data_source DROP CONSTRAINT IF EXISTS ck_data_source_concurrency",
    "ALTER TABLE data_source DROP COLUMN IF EXISTS max_concurrency",
    "ALTER TABLE sync_job DROP CONSTRAINT IF EXISTS ck_sync_job_timeout",
    "ALTER TABLE sync_job DROP CONSTRAINT IF EXISTS ck_sync_job_backoff",
    "ALTER TABLE sync_job DROP CONSTRAINT IF EXISTS ck_sync_job_retries",
    "ALTER TABLE sync_job DROP COLUMN IF EXISTS timeout_sec",
    "ALTER TABLE sync_job DROP COLUMN IF EXISTS retry_backoff_sec",
    "ALTER TABLE sync_job DROP COLUMN IF EXISTS max_retries",
]


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
