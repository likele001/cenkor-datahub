"""rbac 权限码全表与默认角色授权（对齐 07 篇第 2 节）

Revision ID: 20261221_1100_rbac_full
Revises: 20261221_1000_core_baseline
Create Date: 2026-12-21 11:00:00
"""
from __future__ import annotations

from alembic import op

revision = "20261221_1100_rbac_full"
down_revision = "20261221_1000_core_baseline"
branch_labels = None
depends_on = None

PERMISSIONS: list[tuple[str, str, str]] = [
    ("datahub:source:read", "查看数据源/连接/同步任务", "source"),
    ("datahub:source:write", "增删改源、建任务、手动执行", "source"),
    ("datahub:model:read", "查看 dbt 模型与表结构", "model"),
    ("datahub:metric:read", "查看/查询指标", "metric"),
    ("datahub:metric:write", "新建/编辑指标草稿、试算", "metric"),
    ("datahub:metric:publish", "发布口径版本", "metric"),
    ("datahub:dataset:read", "查询数据集", "dataset"),
    ("datahub:dataset:write", "建数据集、改钉版", "dataset"),
    ("datahub:dataset:admin", "SQL 网关", "dataset"),
    ("datahub:dashboard:read", "查看看板/大屏", "dashboard"),
    ("datahub:dashboard:write", "编辑看板", "dashboard"),
    ("datahub:dashboard:publish", "发布看板", "dashboard"),
    ("datahub:quality:read", "查看质量规则与结果", "quality"),
    ("datahub:quality:write", "增改规则、立即执行", "quality"),
    ("datahub:catalog:read", "资产目录/血缘查看", "catalog"),
    ("datahub:catalog:write", "编辑资产描述/标签", "catalog"),
    ("datahub:catalog:admin", "重建血缘", "catalog"),
    ("datahub:extension:admin", "安装/启停/卸载扩展", "extension"),
    ("datahub:admin", "用户/角色/系统设置", "admin"),
]

READ_CODES = [
    "datahub:source:read",
    "datahub:model:read",
    "datahub:metric:read",
    "datahub:dataset:read",
    "datahub:dashboard:read",
    "datahub:quality:read",
    "datahub:catalog:read",
]

WRITE_CODES = [
    "datahub:source:write",
    "datahub:metric:write",
    "datahub:dataset:write",
    "datahub:dashboard:write",
    "datahub:quality:write",
    "datahub:catalog:write",
]

#: 基线（0001）已种入的 8 个权限码
BASELINE_CODES = [
    "datahub:source:read",
    "datahub:source:write",
    "datahub:model:read",
    "datahub:metric:read",
    "datahub:dataset:read",
    "datahub:catalog:read",
    "datahub:extension:admin",
    "datahub:admin",
]


def _sql_list(codes: list[str]) -> str:
    return ",".join("'" + c.replace("'", "''") + "'" for c in codes)


def upgrade() -> None:
    for code, name, domain in PERMISSIONS:
        op.execute(
            "INSERT INTO app_permission (code, name, domain, owner_ext) VALUES "
            f"('{code}', '{name}', '{domain}', 'core') "
            "ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name, domain = EXCLUDED.domain"
        )
    # admin 角色：全部权限
    op.execute(
        "INSERT INTO app_role_permission (role_id, permission_id) "
        "SELECT r.id, p.id FROM app_role r CROSS JOIN app_permission p "
        "WHERE r.code = 'admin' ON CONFLICT (role_id, permission_id) DO NOTHING"
    )
    # builder：只读 + 写
    op.execute(
        "INSERT INTO app_role_permission (role_id, permission_id) "
        "SELECT r.id, p.id FROM app_role r JOIN app_permission p "
        f"ON p.code IN ({_sql_list(READ_CODES + WRITE_CODES)}) "
        "WHERE r.code = 'builder' ON CONFLICT (role_id, permission_id) DO NOTHING"
    )
    # viewer：只读
    op.execute(
        "INSERT INTO app_role_permission (role_id, permission_id) "
        "SELECT r.id, p.id FROM app_role r JOIN app_permission p "
        f"ON p.code IN ({_sql_list(READ_CODES)}) "
        "WHERE r.code = 'viewer' ON CONFLICT (role_id, permission_id) DO NOTHING"
    )


def downgrade() -> None:
    extras = [code for code, _, _ in PERMISSIONS if code not in BASELINE_CODES]
    op.execute(f"DELETE FROM app_permission WHERE code IN ({_sql_list(extras)})")
