"""扩展点声明。本模块只有签名与文档，不含实现，也不做注册（10 篇第 3 节）。

约定：
1. 扩展在 manifest.hooks 中声明自己实现了哪些钩子；
2. loader 只调用"已声明且模块中确实存在"的钩子；
3. 任一钩子抛异常 → 该扩展置 failed，其他扩展继续（失败隔离）；
4. 钩子必须是同步函数，禁止在钩子内做长耗时 IO（长任务放 on_startup 之后的后台线程/调度）。

扩展模块位置：``backend/extensions/<key>/backend/``
- ``router.py``：暴露 ``router: APIRouter``（由 loader 统一挂到 /api/extensions/{key}）
- ``hooks.py``：实现下表中的钩子函数（也可直接写在 router.py）
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from fastapi import FastAPI
from sqlalchemy.orm import DeclarativeBase


class ExtensionContext(Protocol):
    """传给扩展的只读上下文。"""

    key: str  # 扩展 key
    version: str  # 扩展版本
    core_version: str  # 核心版本
    data_dir: Path  # DATA_DIR 绝对路径
    settings: Any  # 只读配置（Settings 实例）
    logger: Any  # 带 [extension:{key}] 前缀的 logger


# ---- 1. 路由 ----
def register_routes(app: FastAPI) -> None:
    """把扩展的 APIRouter 挂到 /api/extensions/{key}。

    由 loader 统一加前缀、鉴权依赖与启用态校验，扩展只 include 自己的子路由。
    """


# ---- 2. ORM 表 ----
def register_models(base: type[DeclarativeBase]) -> None:
    """把闭源表的 ORM 声明注册进核心 Base，使 alembic autogenerate 可见。

    约束：只能声明新表，不得修改开源表定义。
    """


# ---- 3. 指标编译器 ----
def register_metric_compiler(compiler: Any) -> None:
    """注入口径编译器。签名要求实现 compile(sql_spec) 与 fingerprint。

    全局只允许一个实现；重复注册 → 后注册者失败并记日志（先到先得）。
    """


# ---- 4. 质量规则 ----
def register_quality_rules(rules: Any) -> None:
    """注入质量规则处理器（rule_type → callable 的映射）。"""


# ---- 5. 迁移目录 ----
def register_migrations(path: Path) -> None:
    """注册 alembic 版本目录；loader 会把它加入 version_locations。"""


# ---- 6. 生命周期 ----
def on_startup(ctx: ExtensionContext) -> None:
    """启用后、首次对外服务前调用：幂等导入种子（指标包、维度、规则）。"""


def on_shutdown(ctx: ExtensionContext) -> None:
    """停用/卸载前调用：释放连接池、停止后台线程。"""


#: loader 单扩展内固定调用顺序
HOOK_ORDER = (
    "register_models",
    "register_routes",
    "register_metric_compiler",
    "register_quality_rules",
    "register_migrations",
    "on_startup",
)
