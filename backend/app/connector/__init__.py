"""Connector SDK：基类、注册表、类型映射与内置连接器。"""
from app.connector.base import (  # noqa: F401
    BaseConnector,
    ColumnSpec,
    ConnectorError,
    ExtractBatch,
)
from app.connector import registry  # noqa: F401
from app.connector import builtin  # noqa: F401  # 显式导入触发内置连接器注册
