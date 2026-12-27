"""扩展宿主：扫描、对账、钩子调用、权限注入、路由热挂载/卸载（10 篇第 4/5 节）。"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import logging
import os
import shutil
import sys
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import Any, Callable
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, FastAPI
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import BASE_DIR, settings
from app.core.deps import CurrentUser, get_current_user
from app.core.errors import ApiError
from app.core.response import ok
from app.db import Base, SessionLocal
from app.extension.hookspec import HOOK_ORDER
from app.extension.manifest import (
    ExtensionDependency,
    ExtensionManifest,
    ManifestError,
    load_manifest,
    parse_semver,
)
from app.models.extension import ExtRegistry, ExtState
from app.models.rbac import AppPermission, AppRole, AppRolePermission

logger = logging.getLogger("datahub.extension")

_ALL_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _local_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(ZoneInfo(settings.TZ)).isoformat()


class CompilerRegistry:
    """口径编译器注册表：全局只允许一个实现，先到先得。"""

    def __init__(self) -> None:
        self.compiler: Any = None
        self.owner: str = ""

    def register(self, compiler: Any, owner: str = "") -> bool:
        if self.compiler is not None:
            logger.warning(
                "[extension] 指标编译器已由 %s 注册，拒绝 %s 重复注册", self.owner, owner
            )
            return False
        self.compiler = compiler
        self.owner = owner
        return True

    def compile(self, sql_spec: Any) -> Any:
        if self.compiler is None:
            raise RuntimeError("未注册指标编译器")
        return self.compiler.compile(sql_spec)

    def fingerprint(self, sql_spec: Any) -> str:
        if self.compiler is None:
            raise RuntimeError("未注册指标编译器")
        return self.compiler.fingerprint(sql_spec)


@dataclass
class ExtensionRecord:
    key: str
    path: Path
    manifest: ExtensionManifest | None
    status: str = "installed"  # installed | enabled | disabled | failed
    fail_reason: str = ""
    loaded: bool = False
    hooks_done: list[str] = field(default_factory=list)
    router_mounted: bool = False
    modules: dict[str, ModuleType] = field(default_factory=dict)


def _load_module(file: Path, module_name: str) -> ModuleType:
    """按文件路径加载模块；必须先注册 sys.modules 再 exec_module（pydantic 2.11+ 依赖）。"""
    spec = importlib.util.spec_from_file_location(module_name, file)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载模块: {file}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(module_name, None)
        raise
    return module


def _extension_route_target(route: Any, key: str) -> bool:
    """判断路由是否属于某扩展（兼容 FastAPI 新老两种 include_router 结构）。"""
    prefix = f"/api/extensions/{key}"
    ctx = getattr(route, "include_context", None)
    if ctx is not None:
        rp = getattr(ctx, "prefix", "") or ""
        return rp == prefix or rp.startswith(prefix + "/")
    path = getattr(route, "path", "") or ""
    return bool(path) and (path == prefix or path.startswith(prefix + "/"))


def require_extension(key: str) -> Callable[..., None]:
    """FastAPI 依赖：扩展必须处于启用且已加载状态。"""

    def _dep() -> None:
        rec = manager.records.get(key)
        if rec is None or rec.status != "enabled" or not rec.loaded:
            raise ApiError(403, "EXTENSION_DISABLED", f"扩展 {key} 未启用", {"ext_key": key})

    return _dep


def _manifest_checksum(ext_path: Path) -> str:
    file = ext_path / "manifest.json"
    try:
        return hashlib.sha256(file.read_bytes()).hexdigest()
    except OSError:
        return ""


class ExtensionManager:
    def __init__(self) -> None:
        self.app: FastAPI | None = None
        self.records: dict[str, ExtensionRecord] = {}
        self.compiler_registry = CompilerRegistry()
        self.quality_rules: dict[str, Callable] = {}
        self.migration_dirs: dict[str, Path] = {}
        self._fallback_routes: list[Any] = []

    # ---------- 路径与扫描 ----------
    @property
    def base_dir(self) -> Path:
        return settings.extensions_path

    def _scan(self) -> dict[str, ExtensionRecord]:
        base = self.base_dir
        base.mkdir(parents=True, exist_ok=True)
        records: dict[str, ExtensionRecord] = {}
        for child in sorted(base.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            try:
                manifest = load_manifest(child, check_dir_name=True, core_version=settings.version)
            except ManifestError as exc:
                logger.warning("[extension] 跳过 %s: %s", child.name, exc)
                records[child.name] = ExtensionRecord(
                    key=child.name, path=child, manifest=None, status="failed", fail_reason=str(exc)
                )
                continue
            records[manifest.key] = ExtensionRecord(
                key=manifest.key, path=child, manifest=manifest, status="installed"
            )
        return records

    # ---------- 启动 ----------
    def startup(self, app: FastAPI) -> None:
        self.app = app
        if not settings.EXTENSIONS_ENABLED:
            logger.info("[extension] 扩展宿主已关闭（EXTENSIONS_ENABLED=0）")
            return
        disk = self._scan()
        self.records = disk
        self._reconcile()
        enabled_keys = [
            key
            for key, rec in self.records.items()
            if rec.status == "enabled" and rec.manifest is not None
        ]
        ordered, failures = self._topo_order(enabled_keys)
        for key, reason in failures.items():
            self._mark_failed(key, reason)
        for key in ordered:
            self.load_extension(key)
        self.sync_permissions()
        self._ensure_fallback_last()
        logger.info(
            "[extension] 启动完成：discovered=%d enabled=%d loaded=%d",
            len(self.records),
            len(enabled_keys),
            sum(1 for r in self.records.values() if r.loaded),
        )

    def _reconcile(self) -> None:
        """磁盘与 ext_registry 对账（10 篇第 4 节步骤 3）。"""
        try:
            db = SessionLocal()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[extension] 无法连接数据库对账，仅使用磁盘状态: %s", exc)
            return
        try:
            rows = {r.key: r for r in db.query(ExtRegistry).all()}
            now = _now()
            for key, rec in self.records.items():
                if rec.manifest is None:
                    continue
                row = rows.get(key)
                if row is None:
                    row = ExtRegistry(
                        key=key,
                        name=rec.manifest.name,
                        version=rec.manifest.version,
                        manifest_json=rec.manifest.to_dict(),
                        checksum=_manifest_checksum(rec.path),
                        status="installed",
                    )
                    db.add(row)
                    rows[key] = row
                    rec.status = "installed"
                    continue
                if row.version != rec.manifest.version:
                    row.status = "failed"
                    row.fail_reason = (
                        f"版本不一致：登记 {row.version}，磁盘 {rec.manifest.version}，需重新安装"
                    )
                row.name = rec.manifest.name
                row.manifest_json = rec.manifest.to_dict()
                row.checksum = _manifest_checksum(rec.path)
                row.updated_at = now
                rec.status = row.status
                rec.fail_reason = row.fail_reason
            for key, row in rows.items():
                if key not in self.records or self.records[key].manifest is None:
                    if key not in self.records:
                        row.status = "failed"
                        row.fail_reason = "文件缺失"
                        row.updated_at = now
                        self.records[key] = ExtensionRecord(
                            key=key,
                            path=self.base_dir / key,
                            manifest=None,
                            status="failed",
                            fail_reason="文件缺失",
                        )
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            logger.warning("[extension] ext_registry 对账失败: %s", exc)
        finally:
            db.close()

    def _topo_order(self, keys: list[str]) -> tuple[list[str], dict[str, str]]:
        """按 dependencies + order 拓扑排序；缺失依赖/环 → 记失败。"""
        failures: dict[str, str] = {}
        dep_map: dict[str, list[ExtensionDependency]] = {}
        for key in keys:
            manifest = self.records[key].manifest
            deps = manifest.dependencies if manifest else []
            dep_map[key] = deps
            missing: list[str] = []
            for dep in deps:
                drec = self.records.get(dep.key)
                if drec is None or drec.manifest is None or drec.status != "enabled":
                    missing.append(dep.key)
                    continue
                if dep.min_version and parse_semver(drec.manifest.version) < dep.min_version:
                    missing.append(dep.raw)
            if missing:
                failures[key] = f"依赖未满足：{', '.join(missing)}"

        remaining = [k for k in keys if k not in failures]
        ordered: list[str] = []
        while remaining:
            ready = [
                k
                for k in remaining
                if all(d.key in ordered or d.key not in dep_map for d in dep_map[k])
            ]
            if not ready:
                for k in remaining:
                    failures[k] = "依赖环"
                break
            ready.sort(key=lambda k: (self.records[k].manifest.order, k))
            chosen = ready[0]
            ordered.append(chosen)
            remaining.remove(chosen)
        return ordered, failures

    # ---------- 钩子加载 ----------
    def _hook_fn(self, modules: dict[str, ModuleType], name: str) -> Callable | None:
        for mod_name in ("hooks", "router"):
            mod = modules.get(mod_name)
            if mod is None:
                continue
            fn = getattr(mod, name, None)
            if callable(fn):
                return fn
        return None

    def _build_ctx(self, rec: ExtensionRecord) -> Any:
        manifest = rec.manifest
        data_dir = Path(settings.DATA_DIR)
        if not data_dir.is_absolute():
            data_dir = (BASE_DIR / data_dir).resolve()
        from types import SimpleNamespace

        return SimpleNamespace(
            key=rec.key,
            version=manifest.version if manifest else "",
            core_version=settings.version,
            data_dir=data_dir,
            settings=settings,
            logger=logging.getLogger(f"[extension:{rec.key}]"),
        )

    def load_extension(self, key: str) -> bool:
        rec = self.records.get(key)
        if rec is None or rec.manifest is None:
            return False
        manifest = rec.manifest
        from app.extension import licensing

        lic_ok, lic_reason = licensing.check(key, manifest.license_required)
        if not lic_ok:
            self._mark_failed(key, lic_reason)
            return False
        backend_dir = rec.path / "backend"
        rec.hooks_done = []
        try:
            modules: dict[str, ModuleType] = {}
            if backend_dir.is_dir():
                if str(backend_dir) not in sys.path:
                    sys.path.append(str(backend_dir))
                mod_prefix = f"datahub_ext_{key.replace('-', '_')}"
                hooks_file = backend_dir / "hooks.py"
                if hooks_file.is_file():
                    modules["hooks"] = _load_module(hooks_file, f"{mod_prefix}_hooks")
                router_file = backend_dir / "router.py"
                if router_file.is_file():
                    modules["router"] = _load_module(router_file, f"{mod_prefix}_router")
            rec.modules = modules

            declared = set(manifest.hooks)
            for hname in (*HOOK_ORDER, "on_shutdown"):
                if hname not in declared and self._hook_fn(modules, hname) is not None:
                    logger.warning("[extension] %s 实现了未声明的钩子 %s，已忽略", key, hname)

            startup_fn: Callable | None = None
            for hook in HOOK_ORDER:
                if hook not in declared:
                    continue
                if hook == "register_routes":
                    router_mod = modules.get("router")
                    self._mount_routes(rec, router_mod)
                    rec.hooks_done.append(hook)
                    continue
                fn = self._hook_fn(modules, hook)
                if fn is None:
                    logger.warning("[extension] %s 声明了钩子 %s 但未实现", key, hook)
                    continue
                if hook == "register_models":
                    fn(Base)
                elif hook == "register_metric_compiler":
                    result = fn(self.compiler_registry)
                    if result is not None and self.compiler_registry.compiler is None:
                        self.compiler_registry.register(result, key)
                elif hook == "register_quality_rules":
                    result = fn(self.quality_rules)
                    if isinstance(result, dict):
                        for rule_type, handler in result.items():
                            self.quality_rules.setdefault(rule_type, handler)
                elif hook == "register_migrations":
                    mdir = rec.path / manifest.migrations_dir if manifest.migrations_dir else backend_dir / "migrations"
                    fn(mdir)
                    if mdir.is_dir():
                        self.migration_dirs[key] = mdir
                elif hook == "on_startup":
                    # 迁移完成后再执行（启用顺序：钩子 → 迁移 → on_startup）
                    startup_fn = fn
                    continue
                rec.hooks_done.append(hook)

            if manifest.migrations_dir:
                mdir = rec.path / manifest.migrations_dir
                if mdir.is_dir():
                    self.migration_dirs.setdefault(key, mdir)
                    self._upgrade_extension_migrations(key, mdir)

            if startup_fn is not None:
                startup_fn(self._build_ctx(rec))
                rec.hooks_done.append("on_startup")

            rec.status = "enabled"
            rec.fail_reason = ""
            rec.loaded = True
            self._update_registry(key, status="enabled", fail_reason="")
            logger.info("[extension] 已加载 %s@%s hooks=%s", key, manifest.version, rec.hooks_done)
            return True
        except Exception as exc:  # noqa: BLE001 - 失败隔离
            logger.exception("[extension] 加载 %s 失败: %s", key, exc)
            self._teardown_runtime(rec)
            rec.status = "failed"
            rec.fail_reason = f"{type(exc).__name__}: {exc}"
            rec.loaded = False
            self._update_registry(key, status="failed", fail_reason=rec.fail_reason)
            return False

    def _teardown_runtime(self, rec: ExtensionRecord) -> None:
        self.unmount_routes(rec.key)
        self.migration_dirs.pop(rec.key, None)
        rec.modules = {}

    def _mark_failed(self, key: str, reason: str) -> None:
        rec = self.records.get(key)
        if rec is not None:
            rec.status = "failed"
            rec.fail_reason = reason
            rec.loaded = False
        self._update_registry(key, status="failed", fail_reason=reason)
        logger.warning("[extension] %s 置 failed: %s", key, reason)

    # ---------- 路由挂载 ----------
    def _health_router(self, key: str) -> APIRouter:
        router = APIRouter()

        @router.get("/health", name=f"extension_{key}_health")
        def ext_health() -> dict:
            rec = self.records.get(key)
            return ok(
                {
                    "key": key,
                    "version": rec.manifest.version if rec and rec.manifest else "",
                    "status": rec.status if rec else "unknown",
                    "loaded": bool(rec and rec.loaded),
                    "hooks": rec.hooks_done if rec else [],
                    "fail_reason": rec.fail_reason if rec else "",
                }
            )

        return router

    def _mount_routes(self, rec: ExtensionRecord, router_module: ModuleType | None) -> None:
        if self.app is None:
            raise RuntimeError("扩展宿主尚未绑定 FastAPI 应用")
        key = rec.key
        self.unmount_routes(key)
        deps = [Depends(get_current_user), Depends(require_extension(key))]
        if router_module is not None:
            ext_router = getattr(router_module, "router", None)
            if ext_router is None:
                raise ImportError(f"扩展 {key} 的 router.py 未定义 router 对象")
            if not isinstance(ext_router, APIRouter):
                raise ImportError(f"扩展 {key} 的 router 必须是 fastapi.APIRouter")
            self.app.include_router(
                ext_router,
                prefix=f"/api/extensions/{key}",
                tags=[f"ext-{key}"],
                dependencies=deps,
            )
        self.app.include_router(
            self._health_router(key),
            prefix=f"/api/extensions/{key}",
            tags=[f"ext-{key}"],
            dependencies=deps,
        )
        rec.router_mounted = True
        self._ensure_fallback_last()

    def unmount_routes(self, key: str) -> int:
        if self.app is None:
            return 0
        routes = self.app.router.routes
        keep = [r for r in routes if not _extension_route_target(r, key)]
        removed = len(routes) - len(keep)
        if removed:
            routes[:] = keep
        rec = self.records.get(key)
        if rec is not None:
            rec.router_mounted = False
        self._ensure_fallback_last()
        return removed

    def _ensure_fallback_last(self) -> None:
        """兜底路由：处理未知/已禁用扩展前缀，且始终排在所有扩展路由之后。"""
        if self.app is None:
            return
        if not self._fallback_routes:
            routes = self.app.router.routes
            before = len(routes)

            def ext_fallback(key: str, path: str = "", _user: CurrentUser = Depends(get_current_user)) -> None:
                rec = self.records.get(key)
                if rec is None:
                    raise ApiError(404, "NOT_FOUND", f"扩展不存在：{key}")
                if rec.status != "enabled" or not rec.loaded:
                    raise ApiError(403, "EXTENSION_DISABLED", f"扩展 {key} 未启用", {"ext_key": key})
                raise ApiError(404, "NOT_FOUND", "接口不存在")

            self.app.add_api_route(
                "/api/extensions/{key}",
                ext_fallback,
                methods=_ALL_METHODS,
                include_in_schema=False,
                name="ext_fallback_root",
            )
            self.app.add_api_route(
                "/api/extensions/{key}/{path:path}",
                ext_fallback,
                methods=_ALL_METHODS,
                include_in_schema=False,
                name="ext_fallback_path",
            )
            self._fallback_routes = list(routes[before:])
        routes = self.app.router.routes
        for fr in self._fallback_routes:
            if fr in routes:
                routes.remove(fr)
        routes.extend(self._fallback_routes)

    # ---------- 运行期装卸 ----------
    def enable_extension(self, key: str) -> ExtensionRecord:
        rec = self.records.get(key)
        if rec is None or rec.manifest is None:
            raise ApiError(404, "NOT_FOUND", f"扩展不存在或 manifest 无效：{key}")
        missing: list[str] = []
        for dep in rec.manifest.dependencies:
            drec = self.records.get(dep.key)
            if drec is None or drec.manifest is None or drec.status != "enabled" or not drec.loaded:
                missing.append(dep.key)
                continue
            if dep.min_version and parse_semver(drec.manifest.version) < dep.min_version:
                missing.append(dep.raw)
        if missing:
            raise ApiError(
                422,
                "DEPENDENCY_UNMET",
                f"扩展依赖未满足：{key} 需要 {', '.join(missing)}",
                {"missing": missing},
            )
        from app.extension import licensing

        lic_ok, lic_reason = licensing.check(key, rec.manifest.license_required)
        if not lic_ok:
            raise ApiError(
                402,
                "LICENSE_REQUIRED",
                lic_reason,
                {"app_key": key, "license_required": True},
            )
        if rec.status == "enabled" and rec.loaded:
            self._publish_frontend(rec)
            return rec
        if not self.load_extension(key):
            raise ApiError(
                422,
                "VALIDATION_FAILED",
                f"扩展启用失败：{rec.fail_reason}",
                {"error": "VALIDATION_FAILED", "ext_key": key, "reason": rec.fail_reason},
            )
        self.sync_permissions()
        self._publish_frontend(rec)
        return rec

    def disable_extension(self, key: str) -> ExtensionRecord:
        rec = self.records.get(key)
        if rec is None:
            raise ApiError(404, "NOT_FOUND", f"扩展不存在：{key}")
        self._call_shutdown(rec)
        self.unmount_routes(key)
        rec.status = "disabled"
        rec.loaded = False
        rec.modules = {}
        self._update_registry(key, status="disabled", fail_reason="")
        logger.info("[extension] 已停用 %s", key)
        return rec

    def _call_shutdown(self, rec: ExtensionRecord) -> None:
        if rec.manifest is None or "on_shutdown" not in rec.manifest.hooks:
            return
        fn = self._hook_fn(rec.modules, "on_shutdown")
        if fn is None:
            return
        try:
            fn(self._build_ctx(rec))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[extension] %s on_shutdown 异常: %s", rec.key, exc)

    def install_zip(self, filename: str, data: bytes) -> ExtensionManifest:
        if len(data) > 64 * 1024 * 1024:
            raise ApiError(422, "VALIDATION_FAILED", "扩展包超过 64MB 上限")
        base = self.base_dir
        base.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=".install-", dir=str(base)))
        try:
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as zf:
                    for name in zf.namelist():
                        p = PurePosixPath(name)
                        if p.is_absolute() or ".." in p.parts:
                            raise ApiError(422, "VALIDATION_FAILED", f"压缩包包含非法路径：{name}")
                    zf.extractall(tmp)
            except zipfile.BadZipFile as exc:
                raise ApiError(422, "VALIDATION_FAILED", f"不是合法的 zip 文件：{filename}") from exc

            manifest_dir = tmp
            if not (tmp / "manifest.json").is_file():
                children = [c for c in tmp.iterdir() if c.is_dir()]
                if len(children) == 1 and (children[0] / "manifest.json").is_file():
                    manifest_dir = children[0]
            try:
                manifest = load_manifest(manifest_dir, check_dir_name=False, core_version=settings.version)
            except ManifestError as exc:
                raise ApiError(422, "VALIDATION_FAILED", f"扩展包校验失败：{exc}") from exc

            key = manifest.key
            target = base / key
            existing = self.records.get(key)
            if existing is not None and (existing.loaded or existing.status == "enabled"):
                self._call_shutdown(existing)
                self.unmount_routes(key)
            if target.exists():
                shutil.rmtree(target)
            shutil.move(str(manifest_dir), str(target))
            checksum = hashlib.sha256(data).hexdigest()
            self.records[key] = ExtensionRecord(
                key=key, path=target, manifest=manifest, status="installed"
            )
            self._update_registry(key, manifest=manifest, checksum=checksum, status="installed", fail_reason="")
            self._publish_frontend(self.records[key])
            logger.info("[extension] 已安装 %s@%s", key, manifest.version)
            return manifest
        finally:
            if tmp.exists():
                shutil.rmtree(tmp, ignore_errors=True)

    # ---------- 前端产物发布 ----------
    def _publish_frontend(self, rec: ExtensionRecord) -> None:
        """把扩展的 frontend/plugin.js 发布到 SPA 静态目录。

        前端用 import('/.app-assets/<key>/plugin.js') 加载插件，这个目录是构建产物。
        安装/启用扩展时若不同步，浏览器就 404，前端会提示「插件 xxx 加载失败，相关菜单已隐藏」。
        """
        src = rec.path / "frontend" / "plugin.js"
        if not src.is_file():
            return
        try:
            root = settings.frontend_assets_path
            dst_dir = root / rec.key
            dst_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst_dir / "plugin.js")
            assets_src = rec.path / "frontend" / "assets"
            if assets_src.is_dir():
                assets_dst = dst_dir / "assets"
                assets_dst.mkdir(parents=True, exist_ok=True)
                for f in assets_src.iterdir():
                    if f.is_file():
                        shutil.copy2(f, assets_dst / f.name)
            logger.info("[extension] 已发布前端产物 %s -> %s", rec.key, dst_dir)
        except Exception as exc:  # noqa: BLE001 - 发布失败不影响后端加载
            logger.warning("[extension] 发布前端产物失败 %s: %s", rec.key, exc)

    def _unpublish_frontend(self, key: str) -> None:
        try:
            dst = settings.frontend_assets_path / key
            if dst.is_dir():
                shutil.rmtree(dst, ignore_errors=True)
                logger.info("[extension] 已移除前端产物 %s", key)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[extension] 移除前端产物失败 %s: %s", key, exc)

    def uninstall_extension(self, key: str, purge: bool = False) -> None:
        rec = self.records.get(key)
        if rec is None:
            raise ApiError(404, "NOT_FOUND", f"扩展不存在：{key}")
        self._call_shutdown(rec)
        self.unmount_routes(key)
        mdir = self.migration_dirs.pop(key, None)
        if purge and mdir is not None:
            self._downgrade_extension_migrations(key, mdir)
        if rec.path.exists():
            shutil.rmtree(rec.path, ignore_errors=True)
        self.records.pop(key, None)
        try:
            db = SessionLocal()
            try:
                db.query(AppPermission).filter(AppPermission.owner_ext == key).delete(synchronize_session=False)
                db.query(ExtState).filter(ExtState.ext_key == key).delete(synchronize_session=False)
                db.query(ExtRegistry).filter(ExtRegistry.key == key).delete(synchronize_session=False)
                db.commit()
            finally:
                db.close()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[extension] 卸载 %s 清理数据库失败: %s", key, exc)
        logger.info("[extension] 已卸载 %s purge=%s", key, purge)

    # ---------- 迁移（扩展自带 alembic.ini） ----------
    def _alembic_config(self, mdir: Path):
        from alembic.config import Config

        ini = mdir / "alembic.ini"
        if not ini.is_file():
            return None
        cfg = Config(str(ini))
        cfg.set_main_option("sqlalchemy.url", settings.DB_URL.replace("%", "%%"))
        return cfg

    def _migration_version_locations(self, mdir: Path) -> str:
        """本扩展 versions + 核心 versions。

        扩展迁移只允许锚定核心 head（开源链），不得引用其他扩展的 revision；
        扩展之间的安装先后由 manifest.dependencies 表达，不再由迁移链表达。
        """
        dirs: list[str] = [str(mdir / "versions")]
        core_versions = BASE_DIR / "migration" / "versions" / "core"
        if core_versions.is_dir() and str(core_versions) not in dirs:
            dirs.append(str(core_versions))
        return " ".join(dirs)

    def _core_chain_heads(self) -> list[str]:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        core_versions = BASE_DIR / "migration" / "versions" / "core"
        cfg = Config(str(BASE_DIR / "migration" / "alembic.ini"))
        cfg.set_main_option("version_path_separator", "os")
        cfg.set_main_option("version_locations", str(core_versions))
        return list(ScriptDirectory.from_config(cfg).get_heads())

    def _extension_chain_info(self, mdir: Path, cfg) -> tuple[str, str | None]:
        """返回 (扩展链 head, 扩展链锚定的核心 revision)。

        核心链与扩展链各自独立：扩展链只锚定核心某个历史 revision，所以合并
        version_locations 后 head 不止一个；扩展自己的 head 是合并 heads 去掉
        核心 heads 后的那一个。
        """
        from alembic.script import ScriptDirectory

        script = ScriptDirectory.from_config(cfg)
        ext_dir = os.path.realpath(str(mdir / "versions"))
        core_heads = set(self._core_chain_heads())
        ext_heads = [h for h in script.get_heads() if h not in core_heads]
        if len(ext_heads) != 1:
            raise RuntimeError(f"扩展迁移链应单 head，实际 heads={ext_heads}")
        ext_head = ext_heads[0]
        anchor: str | None = None
        rev = script.get_revision(ext_head)
        while rev is not None:
            rev_path = os.path.realpath(str(getattr(rev, "path", "") or ""))
            if not rev_path.startswith(ext_dir + os.sep) and rev_path != ext_dir:
                break
            downs = rev.down_revision
            down = downs[0] if isinstance(downs, tuple) else downs
            if down is None:
                anchor = None
                break
            next_rev = script.get_revision(down)
            if next_rev is None:
                anchor = down
                break
            next_path = os.path.realpath(str(getattr(next_rev, "path", "") or ""))
            if not next_path.startswith(ext_dir + os.sep) and next_path != ext_dir:
                anchor = down
                break
            rev = next_rev
        return ext_head, anchor

    @staticmethod
    def _current_versions(version_table: str) -> list[str]:
        import re

        from sqlalchemy import create_engine, text
        from sqlalchemy.pool import NullPool

        if not re.match(r"^[A-Za-z0-9_]+$", version_table or ""):
            return []
        engine = create_engine(settings.DB_URL, poolclass=NullPool)
        try:
            with engine.connect() as conn:
                exists = conn.execute(text("SELECT to_regclass(:t)"), {"t": version_table}).scalar()
                if exists is None:
                    return []
                rows = conn.execute(text(f'SELECT version_num FROM "{version_table}"')).scalars().all()
                return [str(v) for v in rows]
        finally:
            engine.dispose()

    def _upgrade_extension_migrations(self, key: str, mdir: Path) -> None:
        cfg = self._alembic_config(mdir)
        if cfg is None:
            logger.warning("[extension] %s 的迁移目录缺少 alembic.ini，跳过迁移", key)
            return
        from alembic import command

        cfg.set_main_option("version_locations", self._migration_version_locations(mdir))
        cfg.set_main_option("version_path_separator", "space")
        ext_head, anchor = self._extension_chain_info(mdir, cfg)
        version_table = cfg.get_main_option("version_table") or "alembic_version"
        current = self._current_versions(version_table)
        if not current and anchor:
            # 空版本表：先把扩展版本表锚定到核心 revision，避免重跑核心迁移
            command.stamp(cfg, anchor)
            logger.info("[extension] %s 空版本表锚定核心 revision=%s", key, anchor)
        command.upgrade(cfg, ext_head)
        logger.info("[extension] %s 迁移已升级到 head=%s", key, ext_head)

    def _downgrade_extension_migrations(self, key: str, mdir: Path) -> None:
        cfg = self._alembic_config(mdir)
        if cfg is None:
            return
        from alembic import command

        try:
            cfg.set_main_option("version_locations", self._migration_version_locations(mdir))
            cfg.set_main_option("version_path_separator", "space")
            anchor: str | None = None
            try:
                _ext_head, anchor = self._extension_chain_info(mdir, cfg)
            except Exception:  # noqa: BLE001
                anchor = None
            command.downgrade(cfg, anchor or "base")
            logger.info("[extension] %s 迁移已回退到 %s", key, anchor or "base")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[extension] %s 迁移回退失败: %s", key, exc)

    # ---------- 权限注入 ----------
    def sync_permissions(self) -> None:
        try:
            db = SessionLocal()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[extension] 权限注入无法连接数据库: %s", exc)
            return
        try:
            admin = db.query(AppRole).filter(AppRole.code == "admin").first()
            for key, rec in self.records.items():
                if rec.status != "enabled" or not rec.loaded or rec.manifest is None:
                    continue
                for p in rec.manifest.permissions:
                    code = str(p.get("code") or "").strip()
                    if not code:
                        continue
                    name = str(p.get("name") or code)
                    parts = code.split(":")
                    domain = parts[1] if len(parts) >= 3 else "core"
                    perm = db.query(AppPermission).filter(AppPermission.code == code).first()
                    if perm is None:
                        perm = AppPermission(code=code, name=name, domain=domain, owner_ext=key)
                        db.add(perm)
                        db.flush()
                    elif perm.owner_ext == key:
                        perm.name = name
                        perm.domain = domain
                    if admin is not None:
                        exists = (
                            db.query(AppRolePermission)
                            .filter(
                                AppRolePermission.role_id == admin.id,
                                AppRolePermission.permission_id == perm.id,
                            )
                            .first()
                        )
                        if exists is None:
                            db.add(AppRolePermission(role_id=admin.id, permission_id=perm.id))
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            logger.error("[extension] 权限注入失败: %s", exc)
        finally:
            db.close()

    # ---------- 状态查询 ----------
    def _update_registry(
        self,
        key: str,
        *,
        manifest: ExtensionManifest | None = None,
        checksum: str | None = None,
        status: str | None = None,
        fail_reason: str | None = None,
    ) -> None:
        try:
            db = SessionLocal()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[extension] 更新 ext_registry 失败（无法连接数据库）: %s", exc)
            return
        try:
            row = db.query(ExtRegistry).filter(ExtRegistry.key == key).first()
            now = _now()
            if row is None:
                if manifest is None:
                    return
                row = ExtRegistry(
                    key=key,
                    name=manifest.name,
                    version=manifest.version,
                    manifest_json=manifest.to_dict(),
                    checksum=checksum or "",
                    status=status or "installed",
                )
                db.add(row)
            else:
                if manifest is not None:
                    row.name = manifest.name
                    row.version = manifest.version
                    row.manifest_json = manifest.to_dict()
                if checksum is not None:
                    row.checksum = checksum
                if status is not None:
                    row.status = status
                if fail_reason is not None:
                    row.fail_reason = fail_reason
                if status == "enabled":
                    row.enabled_at = now
                row.updated_at = now
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            logger.error("[extension] 更新 ext_registry(%s) 失败: %s", key, exc)
        finally:
            db.close()

    def list_extensions(self, status: str | None = None) -> list[dict]:
        try:
            db = SessionLocal()
        except Exception as exc:  # noqa: BLE001
            raise ApiError(503, "DEPENDENCY_UNAVAILABLE", f"数据库不可用：{exc}") from exc
        try:
            rows = db.query(ExtRegistry).order_by(ExtRegistry.id).all()
            items = []
            for row in rows:
                rec = self.records.get(row.key)
                manifest = rec.manifest if rec and rec.manifest else None
                raw = row.manifest_json or {}
                items.append(
                    {
                        "key": row.key,
                        "name": row.name,
                        "version": row.version,
                        "status": row.status,
                        "fail_reason": row.fail_reason,
                        "loaded": bool(rec and rec.loaded),
                        "dependencies": [d.raw for d in manifest.dependencies]
                        if manifest
                        else raw.get("dependencies", []),
                        "hooks": manifest.hooks if manifest else raw.get("hooks", []),
                        "permissions": manifest.permissions if manifest else raw.get("permissions", []),
                        "license_required": (
                            bool(manifest.license_required)
                            if manifest
                            else bool(raw.get("license_required", False))
                        ),
                        "menus": manifest.menus if manifest else raw.get("menus", []),
                        "installed_at": _local_iso(row.installed_at),
                        "enabled_at": _local_iso(row.enabled_at),
                    }
                )
            if status:
                items = [i for i in items if i["status"] == status]
            return items
        finally:
            db.close()

    def health_info(self, key: str) -> dict:
        rec = self.records.get(key)
        if rec is None:
            raise ApiError(404, "NOT_FOUND", f"扩展不存在：{key}")
        manifest = rec.manifest
        return {
            "key": key,
            "name": manifest.name if manifest else "",
            "version": manifest.version if manifest else "",
            "status": rec.status,
            "loaded": rec.loaded,
            "fail_reason": rec.fail_reason,
            "hooks": rec.hooks_done,
            "router_mounted": rec.router_mounted,
            "permissions": manifest.permissions if manifest else [],
            "menus": manifest.menus if manifest else [],
        }

    def chk04(self) -> tuple[bool, str]:
        loaded = sum(1 for r in self.records.values() if r.status == "enabled" and r.loaded)
        try:
            db = SessionLocal()
            try:
                registry_enabled = (
                    db.query(func.count(ExtRegistry.id)).filter(ExtRegistry.status == "enabled").scalar() or 0
                )
            finally:
                db.close()
        except Exception as exc:  # noqa: BLE001
            return False, f"loaded={loaded}, registry_error={type(exc).__name__}"
        return loaded == registry_enabled, f"loaded={loaded}, registry_enabled={registry_enabled}"


manager = ExtensionManager()
