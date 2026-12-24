"""AI 模型模块（P1-7）：网关/模型/能力/路由/用量/配额/价目（6+1 表）与权限点。

Revision ID: 20261224_2100_ai
Revises: 20261223_1300_notify_channel
"""
from __future__ import annotations

from alembic import op

revision = "20261224_2100_ai"
down_revision = "20261223_1300_notify_channel"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS ai_gateways (
        id bigserial PRIMARY KEY,
        code varchar(64) NOT NULL UNIQUE,
        display_name varchar(128) NOT NULL DEFAULT '',
        base_url varchar(512) NOT NULL DEFAULT '',
        api_key_enc text NOT NULL DEFAULT '',
        api_key_hint varchar(32) NOT NULL DEFAULT '',
        timeout_seconds integer NOT NULL DEFAULT 30,
        max_retries integer NOT NULL DEFAULT 1,
        enabled boolean NOT NULL DEFAULT true,
        is_default boolean NOT NULL DEFAULT false,
        sort_order integer NOT NULL DEFAULT 0,
        last_test_at timestamptz NULL,
        last_test_ok boolean NOT NULL DEFAULT false,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ai_models (
        id bigserial PRIMARY KEY,
        gateway_id bigint NOT NULL REFERENCES ai_gateways(id) ON DELETE CASCADE,
        code varchar(64) NOT NULL,
        display_name varchar(128) NOT NULL DEFAULT '',
        model_id varchar(128) NOT NULL,
        capability varchar(32) NOT NULL DEFAULT 'chat',
        is_vision boolean NOT NULL DEFAULT false,
        is_default boolean NOT NULL DEFAULT false,
        is_active boolean NOT NULL DEFAULT true,
        sort_order integer NOT NULL DEFAULT 0,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT ux_ai_models_gw_code UNIQUE (gateway_id, code)
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_ai_models_cap_active ON ai_models (capability, is_active)",
    """
    CREATE TABLE IF NOT EXISTS ai_capabilities (
        capability varchar(32) PRIMARY KEY,
        provider_id bigint REFERENCES ai_gateways(id) ON DELETE CASCADE,
        model varchar(128) NOT NULL DEFAULT '',
        params jsonb NOT NULL DEFAULT '{}'::jsonb,
        enabled boolean NOT NULL DEFAULT true,
        updated_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ai_routes (
        id bigserial PRIMARY KEY,
        scene varchar(64) NOT NULL,
        provider_id bigint NOT NULL REFERENCES ai_gateways(id) ON DELETE CASCADE,
        model varchar(128) NOT NULL,
        priority integer NOT NULL DEFAULT 100,
        params jsonb NOT NULL DEFAULT '{}'::jsonb,
        enabled boolean NOT NULL DEFAULT true,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_ai_routes_scene_priority ON ai_routes (scene, priority)",
    """
    CREATE TABLE IF NOT EXISTS ai_usage (
        id bigserial PRIMARY KEY,
        created_at timestamptz NOT NULL DEFAULT now(),
        scope varchar(32) NOT NULL DEFAULT 'core',
        scope_key varchar(128) NOT NULL DEFAULT '',
        source varchar(64) NOT NULL DEFAULT '',
        model_code varchar(64) NOT NULL DEFAULT '',
        model_id varchar(128) NOT NULL DEFAULT '',
        gateway_code varchar(64) NOT NULL DEFAULT '',
        capability varchar(32) NOT NULL DEFAULT '',
        scene varchar(64) NOT NULL DEFAULT '',
        tokens_in integer NOT NULL DEFAULT 0,
        tokens_out integer NOT NULL DEFAULT 0,
        total_tokens integer NOT NULL DEFAULT 0,
        latency_ms integer NOT NULL DEFAULT 0,
        ok boolean NOT NULL DEFAULT true,
        error varchar(512) NOT NULL DEFAULT '',
        over_quota boolean NOT NULL DEFAULT false,
        request_id varchar(64) NOT NULL DEFAULT '',
        path varchar(255) NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_ai_usage_created_at ON ai_usage (created_at)",
    "CREATE INDEX IF NOT EXISTS ix_ai_usage_scope_key ON ai_usage (scope, scope_key)",
    "CREATE INDEX IF NOT EXISTS ix_ai_usage_scene ON ai_usage (scene)",
    """
    CREATE TABLE IF NOT EXISTS ai_quota (
        id bigserial PRIMARY KEY,
        scope varchar(32) NOT NULL DEFAULT 'global',
        scope_key varchar(128) NOT NULL DEFAULT '*',
        month_token_limit bigint NOT NULL DEFAULT 0,
        policy varchar(16) NOT NULL DEFAULT 'block',
        enabled boolean NOT NULL DEFAULT true,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT ux_ai_quota_scope_key UNIQUE (scope, scope_key),
        CONSTRAINT ck_ai_quota_policy CHECK (policy IN ('block','warn'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ai_model_prices (
        id bigserial PRIMARY KEY,
        model_id varchar(128) NOT NULL UNIQUE,
        input_price_per_1m double precision NOT NULL DEFAULT 0,
        output_price_per_1m double precision NOT NULL DEFAULT 0,
        cached_price_per_1m double precision NOT NULL DEFAULT 0,
        per_call_price double precision NOT NULL DEFAULT 0,
        note varchar(500) NOT NULL DEFAULT '',
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ai_probe_log (
        id bigserial PRIMARY KEY,
        created_at timestamptz NOT NULL DEFAULT now(),
        gateway_id bigint NULL,
        gateway_code varchar(64) NOT NULL DEFAULT '',
        model_pk bigint NULL,
        model_code varchar(64) NOT NULL DEFAULT '',
        model_id varchar(128) NOT NULL DEFAULT '',
        ok boolean NOT NULL DEFAULT false,
        latency_ms integer NOT NULL DEFAULT 0,
        error varchar(512) NOT NULL DEFAULT '',
        fallback_model_code varchar(64) NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_ai_probe_log_created_at ON ai_probe_log (created_at)",
    "CREATE INDEX IF NOT EXISTS ix_ai_probe_log_model_pk ON ai_probe_log (model_pk, created_at)",
    "INSERT INTO app_permission (code, name, domain, owner_ext) VALUES ('datahub:ai:model:read', '查看 AI 模型与用量', 'ai', 'core') ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name",
    "INSERT INTO app_permission (code, name, domain, owner_ext) VALUES ('datahub:ai:model:write', '配置 AI 模型与配额', 'ai', 'core') ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name",
    "INSERT INTO app_role_permission (role_id, permission_id) SELECT r.id, p.id FROM app_role r JOIN app_permission p ON p.code IN ('datahub:ai:model:read', 'datahub:ai:model:write') WHERE r.code = 'admin' ON CONFLICT (role_id, permission_id) DO NOTHING",
]

DOWNGRADE_STATEMENTS: list[str] = [
    "DELETE FROM app_role_permission WHERE permission_id IN (SELECT id FROM app_permission WHERE code IN ('datahub:ai:model:read', 'datahub:ai:model:write'))",
    "DELETE FROM app_permission WHERE code IN ('datahub:ai:model:read', 'datahub:ai:model:write')",
    "DROP TABLE IF EXISTS ai_probe_log",
    "DROP TABLE IF EXISTS ai_model_prices",
    "DROP TABLE IF EXISTS ai_quota",
    "DROP TABLE IF EXISTS ai_usage",
    "DROP TABLE IF EXISTS ai_routes",
    "DROP TABLE IF EXISTS ai_capabilities",
    "DROP TABLE IF EXISTS ai_models",
    "DROP TABLE IF EXISTS ai_gateways",
]


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
