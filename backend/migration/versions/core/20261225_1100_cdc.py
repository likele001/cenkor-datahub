"""实时 CDC 链路状态表（P1-6）：cdc_stream_state。

Revision ID: 20261225_1100_cdc
Revises: 20261225_1000_exports
"""
from __future__ import annotations

from alembic import op

revision = "20261225_1100_cdc"
down_revision = "20261225_1000_exports"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS cdc_stream_state (
        id bigserial PRIMARY KEY,
        job_id bigint NOT NULL REFERENCES sync_job(id) ON DELETE CASCADE,
        job_key varchar(64) NOT NULL DEFAULT '',
        connector_type varchar(32) NOT NULL DEFAULT '',
        transport varchar(32) NOT NULL DEFAULT '',
        status varchar(16) NOT NULL DEFAULT 'stopped',
        checkpoint jsonb NOT NULL DEFAULT '{}'::jsonb,
        events_total bigint NOT NULL DEFAULT 0,
        events_applied bigint NOT NULL DEFAULT 0,
        deletes_applied bigint NOT NULL DEFAULT 0,
        last_event_at timestamptz NULL,
        last_batch_at timestamptz NULL,
        last_heartbeat_at timestamptz NULL,
        lag_seconds integer NOT NULL DEFAULT 0,
        reconnects integer NOT NULL DEFAULT 0,
        last_error text NOT NULL DEFAULT '',
        last_ads_refresh_at timestamptz NULL,
        last_ads_refresh_ok boolean NOT NULL DEFAULT false,
        last_ads_refresh_ms integer NOT NULL DEFAULT 0,
        last_ads_refresh_error text NOT NULL DEFAULT '',
        started_at timestamptz NULL,
        updated_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_cdc_stream_state_job_id ON cdc_stream_state (job_id)",
    "CREATE INDEX IF NOT EXISTS ix_cdc_stream_state_job_key ON cdc_stream_state (job_key)",
    "CREATE INDEX IF NOT EXISTS ix_cdc_stream_state_status ON cdc_stream_state (status)",
]

DOWNGRADE_STATEMENTS: list[str] = [
    "DROP TABLE IF EXISTS cdc_stream_state",
]


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
