"""notify_channel：通知通道配置（C-10）

Revision ID: 20261223_1300_notify_channel
Revises: 20261223_1200_connector_types
Create Date: 2026-12-23 13:00:00
"""
from __future__ import annotations

from alembic import op

revision = "20261223_1300_notify_channel"
down_revision = "20261223_1200_connector_types"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS: list[str] = [
    """
    CREATE TABLE notify_channel (
        id                 bigserial PRIMARY KEY,
        key                varchar(64)  NOT NULL,
        name               varchar(128) NOT NULL,
        channel_type       varchar(32)  NOT NULL,
        enabled            boolean      NOT NULL DEFAULT true,
        config_json        jsonb        NOT NULL DEFAULT '{}'::jsonb,
        secret_json_enc    text         NOT NULL DEFAULT '',
        template_json      jsonb        NOT NULL DEFAULT '{}'::jsonb,
        events             jsonb        NOT NULL DEFAULT '[]'::jsonb,
        last_tested_at     timestamptz  NULL,
        last_test_status   varchar(16)  NOT NULL DEFAULT '',
        last_test_detail   jsonb        NOT NULL DEFAULT '{}'::jsonb,
        created_at         timestamptz  NOT NULL DEFAULT now(),
        updated_at         timestamptz  NOT NULL DEFAULT now(),
        created_by         bigint       NULL REFERENCES app_user(id),
        deleted_at         timestamptz  NULL,
        CONSTRAINT ck_notify_channel_type CHECK (channel_type IN ('webhook','email','wecom','feishu','sms'))
    )
    """,
    "CREATE UNIQUE INDEX ux_notify_channel_key ON notify_channel (key) WHERE deleted_at IS NULL",
    "CREATE INDEX ix_notify_channel_type ON notify_channel (channel_type) WHERE deleted_at IS NULL",
]

DOWNGRADE_STATEMENTS: list[str] = [
    "DROP TABLE IF EXISTS notify_channel",
]


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
