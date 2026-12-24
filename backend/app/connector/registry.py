"""连接器注册与发现（04 篇第 4 节）。"""
from __future__ import annotations

from typing import TypeVar

from app.connector.base import BaseConnector, ConnectorError
from app.connector.ui_schema import fields_for

_REGISTRY: dict[str, type[BaseConnector]] = {}
#: 第三方（扩展提供）连接器类型集合
_THIRD_PARTY: set[str] = set()

C = TypeVar("C", bound=type[BaseConnector])


def register(cls: C, third_party: bool = False) -> C:
    """类装饰器：注册连接器。重复 type_key 直接报错（不允许静默覆盖）。"""
    key = cls.type_key
    if not key:
        raise ValueError(f"{cls.__name__} 缺少 type_key")
    if key in _REGISTRY:
        raise ValueError(f"连接器 type_key 冲突: {key}")
    _REGISTRY[key] = cls
    if third_party:
        _THIRD_PARTY.add(key)
    return cls


def get(type_key: str) -> type[BaseConnector]:
    if type_key not in _REGISTRY:
        raise ConnectorError("E_UNKNOWN_CONNECTOR", f"未注册的连接器: {type_key}")
    return _REGISTRY[type_key]


def list_all() -> dict[str, dict]:
    """供 /api/v1/sources/connectors 返回：type_key/支持模式/是否第三方/表单字段。"""
    return {
        key: {
            "type_key": key,
            "supported_modes": list(cls.supported_modes),
            "third_party": key in _THIRD_PARTY,
            "description": getattr(cls, "description", ""),
            "max_batch_rows": cls.max_batch_rows,
            "config_fields": fields_for(key),
        }
        for key, cls in sorted(_REGISTRY.items())
    }
