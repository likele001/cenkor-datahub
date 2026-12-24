"""事件订阅与 Webhook 推送（P1-3）：event_catalog / event_subscription / event_delivery 与权限点。

Revision ID: 20261225_0900_events
Revises: 20261224_2100_ai
"""
from __future__ import annotations

from alembic import op

revision = "20261225_0900_events"
down_revision = "20261224_2100_ai"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS event_catalog (
        event_type varchar(64) PRIMARY KEY,
        name varchar(128) NOT NULL DEFAULT '',
        category varchar(32) NOT NULL DEFAULT 'general',
        description varchar(512) NOT NULL DEFAULT '',
        payload_schema jsonb NOT NULL DEFAULT '{}'::jsonb,
        enabled boolean NOT NULL DEFAULT true,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS event_subscription (
        id bigserial PRIMARY KEY,
        key varchar(64) NOT NULL UNIQUE,
        name varchar(128) NOT NULL DEFAULT '',
        event_types jsonb NOT NULL DEFAULT '[]'::jsonb,
        target_url varchar(1024) NOT NULL,
        secret_enc text NOT NULL DEFAULT '',
        secret_hint varchar(32) NOT NULL DEFAULT '',
        headers_json jsonb NOT NULL DEFAULT '{}'::jsonb,
        enabled boolean NOT NULL DEFAULT true,
        timeout_seconds integer NOT NULL DEFAULT 10,
        max_retries integer NOT NULL DEFAULT 3,
        retry_base_seconds integer NOT NULL DEFAULT 2,
        last_delivery_at timestamptz NULL,
        last_status varchar(16) NOT NULL DEFAULT '',
        created_by bigint NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_event_subscription_enabled ON event_subscription (enabled)",
    """
    CREATE TABLE IF NOT EXISTS event_delivery (
        id bigserial PRIMARY KEY,
        event_id varchar(64) NOT NULL,
        event_type varchar(64) NOT NULL,
        subscription_id bigint NOT NULL REFERENCES event_subscription(id) ON DELETE CASCADE,
        subscription_key varchar(64) NOT NULL DEFAULT '',
        target_url varchar(1024) NOT NULL DEFAULT '',
        payload jsonb NOT NULL DEFAULT '{}'::jsonb,
        status varchar(16) NOT NULL DEFAULT 'pending',
        attempts integer NOT NULL DEFAULT 0,
        max_attempts integer NOT NULL DEFAULT 4,
        next_retry_at timestamptz NULL,
        last_http_status integer NULL,
        last_error text NOT NULL DEFAULT '',
        response_snippet varchar(512) NOT NULL DEFAULT '',
        signature varchar(128) NOT NULL DEFAULT '',
        attempt_log jsonb NOT NULL DEFAULT '[]'::jsonb,
        replay_of_id bigint NULL,
        delivered_at timestamptz NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_event_delivery_event_id ON event_delivery (event_id)",
    "CREATE INDEX IF NOT EXISTS ix_event_delivery_status_next ON event_delivery (status, next_retry_at)",
    "CREATE INDEX IF NOT EXISTS ix_event_delivery_sub_created ON event_delivery (subscription_id, created_at)",
    "CREATE INDEX IF NOT EXISTS ix_event_delivery_type_created ON event_delivery (event_type, created_at)",
    "INSERT INTO event_catalog (event_type, name, category, description, payload_schema, enabled) VALUES "
    "('metric.published', '指标发布', 'metric', '指标版本正式发布后触发', '{}'::jsonb, true), "
    "('dataset.pinned', '数据集钉版', 'dataset', '数据集钉版配置更新后触发', '{}'::jsonb, true), "
    "('dashboard.published', '看板发布', 'dashboard', '看板发布后触发', '{}'::jsonb, true), "
    "('quality.failed', '质量规则失败', 'quality', '质量规则执行结果为 fail 后触发', '{}'::jsonb, true), "
    "('sync.completed', '同步完成', 'sync', '数据同步任务成功完成后触发', '{}'::jsonb, true), "
    "('sync.failed', '同步失败', 'sync', '数据同步任务失败或部分失败后触发', '{}'::jsonb, true), "
    "('alert.triggered', '告警触发', 'alert', '同步告警或看板预警触发并尝试推送时触发', '{}'::jsonb, true), "
    "('channel.test', '订阅测试事件', 'system', '手动点击测试订阅时发送给指定订阅的测试事件', '{}'::jsonb, true) "
    "ON CONFLICT (event_type) DO NOTHING",
    "INSERT INTO app_permission (code, name, domain, owner_ext) VALUES ('datahub:event:read', '查看事件订阅与投递日志', 'event', 'core') ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name",
    "INSERT INTO app_permission (code, name, domain, owner_ext) VALUES ('datahub:event:write', '管理事件订阅与重放', 'event', 'core') ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name",
    "INSERT INTO app_role_permission (role_id, permission_id) SELECT r.id, p.id FROM app_role r JOIN app_permission p ON p.code IN ('datahub:event:read', 'datahub:event:write') WHERE r.code = 'admin' ON CONFLICT (role_id, permission_id) DO NOTHING",
]

DOWNGRADE_STATEMENTS: list[str] = [
    "DELETE FROM app_role_permission WHERE permission_id IN (SELECT id FROM app_permission WHERE code IN ('datahub:event:read', 'datahub:event:write'))",
    "DELETE FROM app_permission WHERE code IN ('datahub:event:read', 'datahub:event:write')",
    "DROP TABLE IF EXISTS event_delivery",
    "DROP TABLE IF EXISTS event_subscription",
    "DROP TABLE IF EXISTS event_catalog",
]


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
