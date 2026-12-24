"""扩展声明文件（manifest.json）v2 的读取与校验（10 篇第 2.2 节）。"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger("datahub.extension")

_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z.-]+)?$")
_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
_DEP_RE = re.compile(r"^([a-z0-9][a-z0-9-]{1,63})(?:>=(\d+\.\d+\.\d+))?$")

KNOWN_HOOKS = (
    "register_routes",
    "register_models",
    "register_metric_compiler",
    "register_quality_rules",
    "register_migrations",
    "on_startup",
    "on_shutdown",
)


class ManifestError(ValueError):
    """manifest 不合法。"""


def parse_semver(value: str) -> tuple[int, int, int]:
    m = _SEMVER_RE.match(value or "")
    if not m:
        raise ManifestError(f"版本号不符合 semver：{value!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


@dataclass
class ExtensionDependency:
    key: str
    min_version: tuple[int, int, int] | None = None
    raw: str = ""


@dataclass
class ExtensionManifest:
    key: str
    name: str
    version: str
    manifest_version: int = 2
    min_core_version: str = "0.0.0"
    description: str = ""
    icon: str = ""
    category: str = ""
    vendor: str = ""
    license_required: bool = False
    dependencies: list[ExtensionDependency] = field(default_factory=list)
    order: int = 100
    hooks: list[str] = field(default_factory=list)
    migrations_dir: str = ""
    permissions: list[dict] = field(default_factory=list)
    menus: list[dict] = field(default_factory=list)
    frontend: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "manifest_version": self.manifest_version,
            "key": self.key,
            "name": self.name,
            "version": self.version,
            "min_core_version": self.min_core_version,
            "description": self.description,
            "icon": self.icon,
            "category": self.category,
            "vendor": self.vendor,
            "license_required": self.license_required,
            "dependencies": [d.raw for d in self.dependencies],
            "order": self.order,
            "hooks": list(self.hooks),
            "migrations_dir": self.migrations_dir,
            "permissions": list(self.permissions),
            "menus": list(self.menus),
            "frontend": dict(self.frontend),
        }


def _parse_dependency(raw: str) -> ExtensionDependency:
    if not isinstance(raw, str) or not raw.strip():
        raise ManifestError(f"dependencies 项必须是字符串：{raw!r}")
    text = raw.strip()
    m = _DEP_RE.match(text)
    if not m:
        raise ManifestError(f"依赖声明不合法：{text!r}（示例 metric-engine 或 metric-engine>=1.0.0）")
    min_version = parse_semver(m.group(2)) if m.group(2) else None
    return ExtensionDependency(key=m.group(1), min_version=min_version, raw=text)


def load_manifest(
    ext_dir: Path,
    check_dir_name: bool = True,
    core_version: str | None = None,
) -> ExtensionManifest:
    """读取并校验扩展目录下的 manifest.json。

    check_dir_name=False 用于安装场景（manifest 尚未落入以 key 命名的目录）。
    v1（无 manifest_version）按"无钩子"处理并告警。
    """
    file = ext_dir / "manifest.json"
    if not file.is_file():
        raise ManifestError(f"缺少 manifest.json: {file}")
    try:
        raw = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ManifestError(f"manifest.json 读取失败: {exc}") from exc
    if not isinstance(raw, dict):
        raise ManifestError("manifest.json 必须是 JSON 对象")

    manifest_version = raw.get("manifest_version", 1)
    if not isinstance(manifest_version, int) or manifest_version not in (1, 2):
        raise ManifestError(f"不支持的 manifest_version：{manifest_version!r}")
    if manifest_version == 1:
        logger.warning("[extension] %s 使用 manifest v1，按无钩子处理", ext_dir.name)

    for name in ("key", "name", "version"):
        value = raw.get(name)
        if not value or not isinstance(value, str):
            raise ManifestError(f"manifest.json 缺少必填字段 {name}")

    key = raw["key"]
    if not _KEY_RE.match(key):
        raise ManifestError(f"扩展 key 不合法：{key!r}（小写字母/数字/连字符，2~64 位）")
    if check_dir_name and ext_dir.name != key:
        raise ManifestError(f"manifest key（{key}）与目录名（{ext_dir.name}）不一致")

    version = raw["version"]
    parse_semver(version)

    min_core = str(raw.get("min_core_version") or "0.0.0")
    parse_semver(min_core)
    if core_version and parse_semver(min_core) > parse_semver(core_version):
        raise ManifestError(f"扩展 {key} 需要核心版本 >= {min_core}（当前 {core_version}）")

    deps_raw = raw.get("dependencies") or []
    if not isinstance(deps_raw, list):
        raise ManifestError("dependencies 必须是数组")
    dependencies = [_parse_dependency(d) for d in deps_raw]

    hooks_raw = raw.get("hooks") or []
    if not isinstance(hooks_raw, list) or not all(isinstance(h, str) for h in hooks_raw):
        raise ManifestError("hooks 必须是字符串数组")
    hooks: list[str] = []
    for h in hooks_raw:
        if h not in KNOWN_HOOKS:
            logger.warning("[extension] %s 声明了未知钩子 %s，已忽略", key, h)
            continue
        if h not in hooks:
            hooks.append(h)

    permissions = raw.get("permissions") or []
    if not isinstance(permissions, list):
        raise ManifestError("permissions 必须是数组")
    clean_permissions = []
    for p in permissions:
        if isinstance(p, dict) and str(p.get("code") or "").strip():
            clean_permissions.append({"code": str(p["code"]).strip(), "name": str(p.get("name") or p["code"])})

    menus = raw.get("menus") or []
    if not isinstance(menus, list):
        raise ManifestError("menus 必须是数组")
    clean_menus = [m for m in menus if isinstance(m, dict) and m.get("path")]

    order = raw.get("order", 100)
    if not isinstance(order, int):
        raise ManifestError("order 必须是整数")

    frontend = raw.get("frontend") or {}
    if not isinstance(frontend, dict):
        raise ManifestError("frontend 必须是对象")

    return ExtensionManifest(
        key=key,
        name=raw["name"],
        version=version,
        manifest_version=manifest_version,
        min_core_version=min_core,
        description=str(raw.get("description") or ""),
        icon=str(raw.get("icon") or ""),
        category=str(raw.get("category") or ""),
        vendor=str(raw.get("vendor") or ""),
        license_required=bool(raw.get("license_required", False)),
        dependencies=dependencies,
        order=order,
        hooks=hooks,
        migrations_dir=str(raw.get("migrations_dir") or ""),
        permissions=clean_permissions,
        menus=clean_menus,
        frontend=frontend,
    )
