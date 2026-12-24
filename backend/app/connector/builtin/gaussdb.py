"""GaussDB / openGauss 连接器：PostgreSQL 协议兼容，复用 PostgresConnector。"""
from __future__ import annotations

from app.connector.builtin.postgres import PostgresConnector
from app.connector.registry import register


@register
class GaussdbConnector(PostgresConnector):
    type_key = "gaussdb"
    supported_modes = ("full", "incremental")
    description = "GaussDB / openGauss（PostgreSQL 协议兼容）"
    default_port = 5432
