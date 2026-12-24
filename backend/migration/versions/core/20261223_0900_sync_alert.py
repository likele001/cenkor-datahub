"""sync_alert：同步任务失败告警与恢复记录（C-02）

Revision ID: 20261223_0900_sync_alert
Revises: 20261221_1100_rbac_full
Create Date: 2026-12-23 09:00:00
"""
from __future__ import annotations

from alembic import op

revision = "20261223_0900_sync_alert"
down_revision = "20261221_1100_rbac_full"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS: list[str] = [
    """
    CREATE TABLE sync_alert (
        id                       bigserial PRIMARY KEY,
        job_id                   bigint       NOT NULL REFERENCES sync_job(id) ON DELETE CASCADE,
        job_key                  varchar(64)  NOT NULL DEFAULT '',
        run_id                   bigint       NULL REFERENCES sync_run(id) ON DELETE SET NULL,
        status                   varchar(16)  NOT NULL DEFAULT 'firing',
        error_msg                text         NOT NULL DEFAULT '',
        message                  text         NOT NULL DEFAULT '',
        occurrences              integer      NOT NULL DEFAULT 1,
        first_failed_at          timestamptz  NOT NULL DEFAULT now(),
        last_failed_at           timestamptz  NOT NULL DEFAULT now(),
        notified_at              timestamptz  NULL,
        notify_status            varchar(16)  NOT NULL DEFAULT 'pending',
        notify_detail            jsonb        NOT NULL DEFAULT '{}'::jsonb,
        resolved_at              timestamptz  NULL,
        recovery_run_id          bigint       NULL,
        recovery_notified_at     timestamptz  NULL,
        recovery_notify_status   varchar(16)  NOT NULL DEFAULT '',
        recovery_notify_detail   jsonb        NOT NULL DEFAULT '{}'::jsonb,
        created_at               timestamptz  NOT NULL DEFAULT now(),
        updated_at               timestamptz  NOT NULL DEFAULT now(),
        CONSTRAINT ck_sync_alert_status CHECK (status IN ('firing','resolved')),
        CONSTRAINT ck_sync_alert_notify CHECK (notify_status IN ('pending','sent','failed','partial','skipped'))
    )
    """,
    "CREATE INDEX ix_sync_alert_job_status ON sync_alert (job_id, status, id DESC)",
    "CREATE INDEX ix_sync_alert_created ON sync_alert (created_at DESC)",
]

DOWNGRADE_STATEMENTS: list[str] = [
    "DROP TABLE IF EXISTS sync_alert",
]


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
