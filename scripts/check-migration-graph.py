"""校验 alembic 迁移图：核心（开源）链与每个扩展（闭源）链各自独立、各自单 head。

规则：
1. 每条链内部无断链、无环、revision 不重复；
2. 每条链各自只有一个 head —— 核心链与扩展链**不得共用一个 head**；
3. 扩展迁移的 down_revision 只能落在核心链的 revision 或本扩展内的 revision，
   不得引用其他扩展的 revision（扩展间先后由 manifest.dependencies 表达）；
4. revision 长度 ≤ 32（alembic_version.version_num 为 varchar(32)）。

用法：
    python scripts/check-migration-graph.py            # 核心链 + 本机已安装扩展
    python scripts/check-migration-graph.py --core     # 只校验开源链（--tracked-only 同义）
    python scripts/check-migration-graph.py --list     # 只打印各链 head 与条数
退出码 0 = 通过。
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = ROOT / "backend" / "migration" / "versions" / "core"
EXT_ROOT = ROOT / "backend" / "extensions"


def _literal(node: ast.AST):
    try:
        return ast.literal_eval(node)
    except (ValueError, SyntaxError):
        return None


def _read_revision(path: Path) -> tuple[str | None, list[str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    rev: str | None = None
    downs: list[str] = []
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if not isinstance(target, ast.Name):
                continue
            if target.id == "revision":
                val = _literal(node.value)
                rev = val if isinstance(val, str) else None
            elif target.id == "down_revision":
                val = _literal(node.value)
                if isinstance(val, str):
                    downs = [val]
                elif isinstance(val, (tuple, list)):
                    downs = [v for v in val if isinstance(v, str)]
    return rev, downs


def _load(dir_: Path, label: str) -> tuple[dict[str, list[str]], dict[str, Path], list[str]]:
    graph: dict[str, list[str]] = {}
    sources: dict[str, Path] = {}
    errors: list[str] = []
    files = sorted(p for p in dir_.rglob("*.py") if p.name != "__init__.py")
    if not files:
        errors.append(f"[{label}] 未发现迁移文件 {dir_}")
        return graph, sources, errors
    for path in files:
        rev, downs = _read_revision(path)
        if not rev:
            errors.append(f"[{label}] {path.name}: 缺少 revision 常量")
            continue
        if len(rev) > 32:
            errors.append(f"[{label}] {path.name}: revision 长度 {len(rev)} 超过 varchar(32)")
        if rev in graph:
            errors.append(f"[{label}] {path.name}: revision 重复 {rev}（已在 {sources[rev].name}）")
            continue
        graph[rev] = downs
        sources[rev] = path
    return graph, sources, errors


def _heads(graph: dict[str, list[str]]) -> list[str]:
    referenced = {d for downs in graph.values() for d in downs}
    return sorted(rev for rev in graph if rev not in referenced)


def _validate(label: str, graph: dict[str, list[str]], sources: dict[str, Path], known: set[str]):
    """校验单链：断链 / 环 / 多 head。known 为允许引用的外部 revision（核心链）。"""
    errors: list[str] = []
    for rev, downs in graph.items():
        for down in downs:
            if down not in graph and down not in known:
                errors.append(f"[{label}] {sources[rev].name}: down_revision={down} 断链（不在本链也不在核心链）")

    heads = _heads(graph)
    if len(heads) != 1:
        errors.append(f"[{label}] head 数量应为 1，实际 {len(heads)}: {heads}")

    visiting: set[str] = set()
    visited: set[str] = set()

    def walk(node: str) -> None:
        if node in visited:
            return
        if node in visiting:
            errors.append(f"[{label}] 迁移图存在环，涉及 {node}")
            return
        visiting.add(node)
        for down in graph.get(node, []):
            if down in graph:
                walk(down)
        visiting.discard(node)
        visited.add(node)

    for rev in graph:
        walk(rev)
    return errors, heads


def _extension_dirs() -> list[tuple[str, Path]]:
    """扫描 backend/extensions/*/manifest.json，返回带 migrations_dir 的扩展。"""
    if not EXT_ROOT.is_dir():
        return []
    found: list[tuple[str, Path]] = []
    for ext_dir in sorted(EXT_ROOT.iterdir()):
        manifest_file = ext_dir / "manifest.json"
        if not manifest_file.is_file():
            continue
        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        migrations_dir = manifest.get("migrations_dir")
        if not isinstance(migrations_dir, str) or not migrations_dir:
            continue
        versions = ext_dir / migrations_dir / "versions"
        if versions.is_dir() and any(versions.glob("*.py")):
            found.append((str(manifest.get("key") or ext_dir.name), versions))
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description="校验 alembic 迁移图：核心与扩展各自独立单 head")
    parser.add_argument("--core", "--tracked-only", dest="core_only", action="store_true", help="只校验开源链 versions/core")
    parser.add_argument("--list", dest="list_only", action="store_true", help="只打印各链 head 与条数")
    args = parser.parse_args()

    errors: list[str] = []
    summary: list[str] = []

    core_graph, core_sources, core_err = _load(CORE_DIR, "core")
    errors.extend(core_err)
    if core_graph:
        errs, core_heads = _validate("core", core_graph, core_sources, set())
        errors.extend(errs)
        summary.append(f"core: revisions={len(core_graph)} head={core_heads[0] if len(core_heads) == 1 else core_heads}")

    chains: list[tuple[str, dict[str, list[str]], dict[str, Path]]] = []
    if not args.core_only:
        for key, versions in _extension_dirs():
            graph, sources, errs = _load(versions, key)
            errors.extend(errs)
            if not graph:
                continue
            errs2, heads = _validate(key, graph, sources, set(core_graph))
            errors.extend(errs2)
            summary.append(f"{key}: revisions={len(graph)} head={heads[0] if len(heads) == 1 else heads}")
            chains.append((key, graph, sources))

        # 跨扩展引用：某扩展的 down_revision 落到另一个扩展的 revision 上 → 报错
        for key, graph, sources in chains:
            downs = {d for ds in graph.values() for d in ds}
            for other_key, other_graph, _ in chains:
                if other_key == key:
                    continue
                for rev in sorted(downs & set(other_graph)):
                    errors.append(
                        f"[{key}] down_revision={rev} 引用了扩展 {other_key} 的 revision；"
                        "扩展间依赖必须写在 manifest.dependencies，不得串迁移链"
                    )

    if args.list_only:
        for line in summary:
            print(line)
        return 0 if not errors else 1

    if errors:
        for err in errors:
            print(f"FAIL: {err}")
        return 1
    print("OK " + " | ".join(summary))
    print("说明：核心链单 head、每个扩展链单 head，互不共用 head")
    return 0


if __name__ == "__main__":
    sys.exit(main())
