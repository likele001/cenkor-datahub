"""异步导出任务（P1-4）：export_job 表与权限点。

Revision ID: 20261225_1000_exports
Revises: 20261225_0900_events
"""
from __future__ import annotations

from alembic import op

revision = "20261225_1000_exports"
down_revision = "20261225_0900_events"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS export_job (
        id bigserial PRIMARY KEY,
        job_no varchar(48) NOT NULL UNIQUE,
        user_id bigint NOT NULL,
        username varchar(64) NOT NULL DEFAULT '',
        target_type varchar(32) NOT NULL DEFAULT 'metric',
        target_key varchar(128) NOT NULL,
        format varchar(16) NOT NULL DEFAULT 'csv',
        query_json jsonb NOT NULL DEFAULT '{}'::jsonb,
        target_version integer NULL,
        status varchar(16) NOT NULL DEFAULT 'pending',
        attempts integer NOT NULL DEFAULT 0,
        row_count integer NOT NULL DEFAULT 0,
        file_size bigint NOT NULL DEFAULT 0,
        file_sha256 varchar(64) NOT NULL DEFAULT '',
        bucket varchar(128) NOT NULL DEFAULT '',
        object_key varchar(512) NOT NULL DEFAULT '',
        columns_json jsonb NOT NULL DEFAULT '[]'::jsonb,
        masks_applied jsonb NOT NULL DEFAULT '[]'::jsonb,
        error_message text NOT NULL DEFAULT '',
        download_token_hash varchar(64) NOT NULL DEFAULT '',
        download_token_expires_at timestamptz NULL,
        download_token_used boolean NOT NULL DEFAULT false,
        started_at timestamptz NULL,
        finished_at timestamptz NULL,
        expires_at timestamptz NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_export_job_status_created ON export_job (status, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_export_job_user_created ON export_job (user_id, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_export_job_token_hash ON export_job (download_token_hash)",
    "INSERT INTO app_permission (code, name, domain, owner_ext) VALUES ('datahub:export:read', '查看与下载本人导出文件', 'export', 'core') ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name",
    "INSERT INTO app_permission (code, name, domain, owner_ext) VALUES ('datahub:export:write', '创建与管理本人导出任务', 'export', 'core') ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name",
    "INSERT INTO app_role_permission (role_id, permission_id) SELECT r.id, p.id FROM app_role r JOIN app_permission p ON p.code IN ('datahub:export:read', 'datahub:export:write') WHERE r.code = 'admin' ON CONFLICT (role_id, permission_id) DO NOTHING",
]

DOWNGRADE_STATEMENTS: list[str] = [
    "DELETE FROM app_role_permission WHERE permission_id IN (SELECT id FROM app_permission WHERE code IN ('datahub:export:read', 'datahub:export:write'))",
    "DELETE FROM app_permission WHERE code IN ('datahub:export:read', 'datahub:export:write')",
    "DROP TABLE IF EXISTS export_job",
]


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
