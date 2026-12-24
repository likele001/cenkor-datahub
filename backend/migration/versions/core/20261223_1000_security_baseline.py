"""login_attempt：登录失败计数与锁定（C-03）

Revision ID: 20261223_1000_security_baseline
Revises: 20261223_0900_sync_alert
Create Date: 2026-12-23 10:00:00
"""
from __future__ import annotations

from alembic import op

revision = "20261223_1000_security_baseline"
down_revision = "20261223_0900_sync_alert"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS: list[str] = [
    """
    CREATE TABLE login_attempt (
        id           bigserial PRIMARY KEY,
        username     varchar(64) NOT NULL DEFAULT '',
        ip           varchar(64) NOT NULL DEFAULT '',
        success      boolean     NOT NULL DEFAULT false,
        attempted_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX ix_login_attempt_user_time ON login_attempt (lower(username), attempted_at DESC)",
    "CREATE INDEX ix_login_attempt_time ON login_attempt (attempted_at DESC)",
]

DOWNGRADE_STATEMENTS: list[str] = [
    "DROP TABLE IF EXISTS login_attempt",
]


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
