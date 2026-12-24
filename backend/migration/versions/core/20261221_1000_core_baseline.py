"""core baseline: 开源基础表（02 篇全部 DDL + 内置角色/权限种子）

Revision ID: 20261221_1000_core_baseline
Revises:
Create Date: 2026-12-21 10:00:00
"""
from __future__ import annotations

from alembic import op

revision = "20261221_1000_core_baseline"
down_revision = None
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS: list[str] = [
    # ---------- 2. 身份与权限 ----------
    """
    CREATE TABLE app_user (
        id              bigserial PRIMARY KEY,
        username        varchar(64)  NOT NULL,
        password_hash   varchar(255) NOT NULL,
        display_name    varchar(64)  NOT NULL DEFAULT '',
        email           varchar(128) NOT NULL DEFAULT '',
        phone           varchar(32)  NOT NULL DEFAULT '',
        status          varchar(16)  NOT NULL DEFAULT 'active',
        is_superuser    boolean      NOT NULL DEFAULT false,
        last_login_at   timestamptz  NULL,
        created_at      timestamptz  NOT NULL DEFAULT now(),
        updated_at      timestamptz  NOT NULL DEFAULT now(),
        CONSTRAINT ck_app_user_status CHECK (status IN ('active','disabled'))
    )
    """,
    "CREATE UNIQUE INDEX ux_app_user_username ON app_user (lower(username))",
    """
    CREATE TABLE app_role (
        id          bigserial PRIMARY KEY,
        code        varchar(64)  NOT NULL,
        name        varchar(64)  NOT NULL,
        description varchar(255) NOT NULL DEFAULT '',
        is_builtin  boolean      NOT NULL DEFAULT false,
        created_at  timestamptz  NOT NULL DEFAULT now(),
        updated_at  timestamptz  NOT NULL DEFAULT now()
    )
    """,
    "CREATE UNIQUE INDEX ux_app_role_code ON app_role (code)",
    """
    CREATE TABLE app_permission (
        id          bigserial PRIMARY KEY,
        code        varchar(96)  NOT NULL,
        name        varchar(96)  NOT NULL DEFAULT '',
        domain      varchar(32)  NOT NULL DEFAULT 'core',
        owner_ext   varchar(64)  NOT NULL DEFAULT 'core',
        created_at  timestamptz  NOT NULL DEFAULT now()
    )
    """,
    "CREATE UNIQUE INDEX ux_app_permission_code ON app_permission (code)",
    "CREATE INDEX ix_app_permission_owner ON app_permission (owner_ext)",
    """
    CREATE TABLE app_role_permission (
        role_id       bigint NOT NULL REFERENCES app_role(id) ON DELETE CASCADE,
        permission_id bigint NOT NULL REFERENCES app_permission(id) ON DELETE CASCADE,
        PRIMARY KEY (role_id, permission_id)
    )
    """,
    """
    CREATE TABLE app_user_role (
        user_id bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
        role_id bigint NOT NULL REFERENCES app_role(id) ON DELETE CASCADE,
        PRIMARY KEY (user_id, role_id)
    )
    """,
    """
    CREATE TABLE app_api_key (
        id           bigserial PRIMARY KEY,
        name         varchar(64)  NOT NULL,
        key_prefix   varchar(16)  NOT NULL,
        key_hash     varchar(128) NOT NULL,
        user_id      bigint       NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
        scopes       jsonb        NOT NULL DEFAULT '[]'::jsonb,
        expires_at   timestamptz  NULL,
        last_used_at timestamptz  NULL,
        status       varchar(16)  NOT NULL DEFAULT 'active',
        created_at   timestamptz  NOT NULL DEFAULT now(),
        CONSTRAINT ck_app_api_key_status CHECK (status IN ('active','revoked'))
    )
    """,
    "CREATE UNIQUE INDEX ux_app_api_key_prefix ON app_api_key (key_prefix)",
    # ---------- 3. 采集域 ----------
    """
    CREATE TABLE data_source (
        id          bigserial PRIMARY KEY,
        key         varchar(64)  NOT NULL,
        name        varchar(128) NOT NULL,
        source_type varchar(32)  NOT NULL,
        biz_domain  varchar(32)  NOT NULL DEFAULT 'general',
        owner_id    bigint       NULL REFERENCES app_user(id),
        description varchar(500) NOT NULL DEFAULT '',
        status      varchar(16)  NOT NULL DEFAULT 'active',
        created_at  timestamptz  NOT NULL DEFAULT now(),
        updated_at  timestamptz  NOT NULL DEFAULT now(),
        created_by  bigint       NULL REFERENCES app_user(id),
        deleted_at  timestamptz  NULL,
        CONSTRAINT ck_data_source_type CHECK (source_type IN ('mysql','postgres','rest_api','csv','excel')),
        CONSTRAINT ck_data_source_status CHECK (status IN ('active','paused'))
    )
    """,
    "CREATE UNIQUE INDEX ux_data_source_key ON data_source (key) WHERE deleted_at IS NULL",
    "CREATE INDEX ix_data_source_owner ON data_source (owner_id)",
    """
    CREATE TABLE data_connection (
        id             bigserial PRIMARY KEY,
        source_id      bigint       NOT NULL REFERENCES data_source(id) ON DELETE CASCADE,
        name           varchar(64)  NOT NULL DEFAULT 'default',
        config_json    jsonb        NOT NULL DEFAULT '{}'::jsonb,
        secret_json_enc text        NOT NULL DEFAULT '',
        conn_role      varchar(16)  NOT NULL DEFAULT 'source',
        status         varchar(16)  NOT NULL DEFAULT 'unknown',
        last_tested_at timestamptz  NULL,
        test_result    jsonb        NOT NULL DEFAULT '{}'::jsonb,
        created_at     timestamptz  NOT NULL DEFAULT now(),
        updated_at     timestamptz  NOT NULL DEFAULT now(),
        CONSTRAINT ck_data_connection_role CHECK (conn_role IN ('source','staging','sink')),
        CONSTRAINT ck_data_connection_status CHECK (status IN ('unknown','ok','failed'))
    )
    """,
    "CREATE INDEX ix_data_connection_source ON data_connection (source_id)",
    "CREATE UNIQUE INDEX ux_data_connection_name ON data_connection (source_id, name)",
    """
    CREATE TABLE sync_job (
        id             bigserial PRIMARY KEY,
        key            varchar(64)  NOT NULL,
        source_id      bigint       NOT NULL REFERENCES data_source(id) ON DELETE CASCADE,
        connection_id  bigint       NOT NULL REFERENCES data_connection(id) ON DELETE CASCADE,
        name           varchar(128) NOT NULL,
        mode           varchar(16)  NOT NULL DEFAULT 'full',
        source_table   varchar(128) NOT NULL,
        target_schema  varchar(64)  NOT NULL DEFAULT 'ods',
        target_table   varchar(128) NOT NULL,
        field_mapping  jsonb        NOT NULL DEFAULT '{}'::jsonb,
        batch_size     integer      NOT NULL DEFAULT 5000,
        schedule_cron  varchar(64)  NOT NULL DEFAULT '0 2 * * *',
        enabled        boolean      NOT NULL DEFAULT true,
        last_run_at    timestamptz  NULL,
        last_status    varchar(16)  NOT NULL DEFAULT 'never',
        created_at     timestamptz  NOT NULL DEFAULT now(),
        updated_at     timestamptz  NOT NULL DEFAULT now(),
        created_by     bigint       NULL REFERENCES app_user(id),
        deleted_at     timestamptz  NULL,
        CONSTRAINT ck_sync_job_mode CHECK (mode IN ('full','incremental','cdc')),
        CONSTRAINT ck_sync_job_status CHECK (last_status IN ('never','running','success','failed')),
        CONSTRAINT ck_sync_job_batch CHECK (batch_size BETWEEN 100 AND 100000)
    )
    """,
    "CREATE UNIQUE INDEX ux_sync_job_key ON sync_job (key) WHERE deleted_at IS NULL",
    "CREATE INDEX ix_sync_job_source_mode ON sync_job (source_id, mode)",
    "CREATE INDEX ix_sync_job_enabled ON sync_job (enabled) WHERE enabled AND deleted_at IS NULL",
    """
    CREATE TABLE sync_run (
        id           bigserial PRIMARY KEY,
        job_id       bigint       NOT NULL REFERENCES sync_job(id) ON DELETE CASCADE,
        trigger_type varchar(16)  NOT NULL DEFAULT 'schedule',
        status       varchar(16)  NOT NULL DEFAULT 'running',
        started_at   timestamptz  NOT NULL DEFAULT now(),
        finished_at  timestamptz  NULL,
        rows_read    bigint       NOT NULL DEFAULT 0,
        rows_written bigint       NOT NULL DEFAULT 0,
        error_msg    text         NOT NULL DEFAULT '',
        trace_id     varchar(64)  NOT NULL DEFAULT '',
        CONSTRAINT ck_sync_run_status CHECK (status IN ('running','success','failed','partial'))
    )
    """,
    "CREATE INDEX ix_sync_run_job_started ON sync_run (job_id, started_at DESC)",
    """
    CREATE TABLE sync_cursor (
        id           bigserial PRIMARY KEY,
        job_id       bigint       NOT NULL REFERENCES sync_job(id) ON DELETE CASCADE,
        source_table varchar(128) NOT NULL,
        cursor_key   varchar(64)  NOT NULL DEFAULT 'updated_at',
        cursor_value varchar(255) NOT NULL DEFAULT '',
        meta_json    jsonb        NOT NULL DEFAULT '{}'::jsonb,
        updated_at   timestamptz  NOT NULL DEFAULT now()
    )
    """,
    "CREATE UNIQUE INDEX ux_sync_cursor_job_table ON sync_cursor (job_id, source_table)",
    # ---------- 4. 扩展域 ----------
    """
    CREATE TABLE ext_registry (
        id             bigserial PRIMARY KEY,
        key            varchar(64)  NOT NULL,
        name           varchar(128) NOT NULL,
        version        varchar(32)  NOT NULL,
        manifest_json  jsonb        NOT NULL,
        checksum       varchar(64)  NOT NULL DEFAULT '',
        status         varchar(16)  NOT NULL DEFAULT 'installed',
        fail_reason    text         NOT NULL DEFAULT '',
        installed_at   timestamptz  NOT NULL DEFAULT now(),
        enabled_at     timestamptz  NULL,
        updated_at     timestamptz  NOT NULL DEFAULT now(),
        CONSTRAINT ck_ext_registry_status CHECK (status IN ('installed','enabled','disabled','failed'))
    )
    """,
    "CREATE UNIQUE INDEX ux_ext_registry_key ON ext_registry (key)",
    "CREATE INDEX ix_ext_registry_status ON ext_registry (status)",
    """
    CREATE TABLE ext_state (
        id         bigserial PRIMARY KEY,
        ext_key    varchar(64) NOT NULL,
        state_key  varchar(64) NOT NULL,
        value_json jsonb       NOT NULL DEFAULT '{}'::jsonb,
        updated_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    "CREATE UNIQUE INDEX ux_ext_state_key ON ext_state (ext_key, state_key)",
    """
    CREATE TABLE app_setting (
        id         bigserial PRIMARY KEY,
        key        varchar(96)  NOT NULL,
        value_json jsonb        NOT NULL DEFAULT '{}'::jsonb,
        remark     varchar(255) NOT NULL DEFAULT '',
        updated_at timestamptz  NOT NULL DEFAULT now(),
        updated_by bigint       NULL REFERENCES app_user(id)
    )
    """,
    "CREATE UNIQUE INDEX ux_app_setting_key ON app_setting (key)",
    # ---------- 5. 审计 ----------
    """
    CREATE TABLE audit_log (
        id          bigserial PRIMARY KEY,
        actor_id    bigint       NULL REFERENCES app_user(id) ON DELETE SET NULL,
        actor_name  varchar(64)  NOT NULL DEFAULT 'system',
        action      varchar(64)  NOT NULL,
        target_type varchar(32)  NOT NULL DEFAULT '',
        target_key  varchar(128) NOT NULL DEFAULT '',
        detail_json jsonb        NOT NULL DEFAULT '{}'::jsonb,
        ip          varchar(64)  NOT NULL DEFAULT '',
        user_agent  varchar(255) NOT NULL DEFAULT '',
        trace_id    varchar(64)  NOT NULL DEFAULT '',
        created_at  timestamptz  NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX ix_audit_log_created ON audit_log (created_at DESC)",
    "CREATE INDEX ix_audit_log_target ON audit_log (target_type, target_key, created_at DESC)",
    "CREATE INDEX ix_audit_log_actor ON audit_log (actor_id, created_at DESC)",
    # ---------- 6. 初始化数据（种子） ----------
    """
    INSERT INTO app_role (code, name, description, is_builtin) VALUES
      ('admin',   '超级管理员', '全部权限', true),
      ('builder', '建模工程师', '建模/指标/看板可写，不可管用户与扩展', true),
      ('viewer',  '业务查看者', '只读与查询', true)
    """,
    """
    INSERT INTO app_permission (code, name, domain, owner_ext) VALUES
      ('datahub:source:read',    '查看数据源', 'source',    'core'),
      ('datahub:source:write',   '管理数据源', 'source',    'core'),
      ('datahub:model:read',     '查看模型',   'model',     'core'),
      ('datahub:metric:read',    '查看指标',   'metric',    'core'),
      ('datahub:dataset:read',   '查询数据集', 'dataset',   'core'),
      ('datahub:catalog:read',   '查看资产目录','catalog',  'core'),
      ('datahub:extension:admin','管理扩展',   'extension', 'core'),
      ('datahub:admin',          '平台管理',   'admin',     'core')
    """,
    """
    INSERT INTO app_role_permission (role_id, permission_id)
    SELECT r.id, p.id FROM app_role r CROSS JOIN app_permission p WHERE r.code = 'admin'
    """,
    """
    INSERT INTO app_role_permission (role_id, permission_id)
    SELECT r.id, p.id FROM app_role r JOIN app_permission p
      ON p.code IN ('datahub:source:read','datahub:model:read','datahub:metric:read',
                    'datahub:dataset:read','datahub:catalog:read')
    WHERE r.code IN ('builder','viewer')
    """,
    """
    INSERT INTO app_role_permission (role_id, permission_id)
    SELECT r.id, p.id FROM app_role r JOIN app_permission p
      ON p.code IN ('datahub:source:write')
    WHERE r.code = 'builder'
    """,
]

#: 依赖逆序删表（子表在前）
DOWNGRADE_TABLES: list[str] = [
    "audit_log",
    "app_setting",
    "ext_state",
    "ext_registry",
    "sync_cursor",
    "sync_run",
    "sync_job",
    "data_connection",
    "data_source",
    "app_api_key",
    "app_user_role",
    "app_role_permission",
    "app_permission",
    "app_role",
    "app_user",
]


def upgrade() -> None:
    for stmt in UPGRADE_STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    for table in DOWNGRADE_TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}")
