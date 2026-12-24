"""人大金仓 KingbaseES 连接器：PostgreSQL 协议兼容，复用 PostgresConnector。"""
from __future__ import annotations

from app.connector.builtin.postgres import PostgresConnector
from app.connector.registry import register


@register
class KingbaseConnector(PostgresConnector):
    type_key = "kingbase"
    supported_modes = ("full", "incremental")
    description = "人大金仓 KingbaseES（PostgreSQL 协议兼容）"
    default_port = 54321
