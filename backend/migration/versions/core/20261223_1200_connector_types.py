"""连接器类型扩充（C-07/C-08/C-09）：放宽 data_source.source_type 约束

Revision ID: 20261223_1200_connector_types
Revises: 20261223_1100_schedule_enhance
Create Date: 2026-12-23 12:00:00
"""
from __future__ import annotations

from alembic import op

revision = "20261223_1200_connector_types"
down_revision = "20261223_1100_schedule_enhance"
branch_labels = None
depends_on = None

_OLD_TYPES = "'mysql','postgres','rest_api','csv','excel'"
_NEW_TYPES = (
    "'mysql','postgres','rest_api','csv','excel',"
    "'clickhouse','mongodb','sql_server',"
    "'oracle','s3','oss','dm','kingbase','gaussdb','kafka'"
)

UPGRADE_STATEMENTS: list[str] = [
    "ALTER TABLE data_source DROP CONSTRAINT IF EXISTS ck_data_source_type",
    f"ALTER TABLE data_source ADD CONSTRAINT ck_data_source_type CHECK (source_type IN ({_NEW_TYPES}))",
]

DOWNGRADE_STATEMENTS: list[str] = [
    "ALTER TABLE data_source DROP CONSTRAINT IF EXISTS ck_data_source_type",
    f"ALTER TABLE data_source ADD CONSTRAINT ck_data_source_type CHECK (source_type IN ({_OLD_TYPES}))",
]


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
