"""企业能力扩展钩子（多租户工作空间 / 发布审批 / MFA 挑战）。

核心只保留通用钩子注册与上下文；具体实现由 enterprise 扩展在 on_startup 注册。
未启用扩展时所有钩子为空操作，不影响开源核心行为。
"""
from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Any, Callable

_HOOKS: dict[str, Callable[..., Any]] = {}

_workspace_code: ContextVar[str | None] = ContextVar("datahub_workspace_code", default=None)


def register(name: str, fn: Callable[..., Any]) -> None:
    _HOOKS[name] = fn


def unregister(name: str) -> None:
    _HOOKS.pop(name, None)


def has_hook(name: str) -> bool:
    return name in _HOOKS


def call(name: str, *args: Any, **kwargs: Any) -> Any:
    fn = _HOOKS.get(name)
    if fn is None:
        return None
    return fn(*args, **kwargs)


def set_workspace_code(code: str | None) -> Token:
    return _workspace_code.set(code)


def reset_workspace_code(token: Token) -> None:
    _workspace_code.reset(token)


def get_workspace_code() -> str | None:
    return _workspace_code.get()


def filter_list(user: Any, resource_type: str, result: Any) -> Any:
    if not isinstance(result, dict):
        return result
    return call("workspace.filter_list", user, resource_type, result) or result


def check_resource(user: Any, resource_type: str, key: str) -> None:
    call("workspace.check_resource", user, resource_type, key)


def assign_resource(user: Any, resource_type: str, key: str) -> None:
    call("workspace.assign_resource", user, resource_type, key)


def check_publish(user: Any, resource_type: str, key: str) -> None:
    call("approval.check_publish", user, resource_type, key)


def after_publish(user: Any, resource_type: str, key: str) -> None:
    call("approval.after_publish", user, resource_type, key)


def mfa_challenge(user: Any) -> dict[str, Any] | None:
    result = call("auth.mfa_challenge", user)
    return result if isinstance(result, dict) else None


def check_quota(user: Any, resource_type: str, amount: int = 1) -> None:
    """资源创建配额门禁（未启用 enterprise 扩展时为 no-op）。"""
    call("quota.check_create", user, resource_type, amount)


def check_query_quota(user: Any) -> None:
    """月度查询量配额门禁（在指标实际下推 ClickHouse 前调用）。"""
    call("quota.before_query", user)


def filter_lineage(user: Any, result: Any) -> Any:
    """血缘结果按当前工作空间可见范围过滤。"""
    if not isinstance(result, dict):
        return result
    return call("lineage.filter_result", user, result) or result
