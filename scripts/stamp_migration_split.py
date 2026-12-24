"""把「核心 + 扩展共用一条 alembic 链」的旧状态拆成按组件独立的版本表。

旧状态：alembic_version 只有一行，值通常是最后一个扩展的 revision
        （例如 20261222_1600_dashboard_studio），开源链 head 实际上被闭源覆盖。
新状态：alembic_version        = 核心（开源）head
        alembic_version_<key> = 各扩展自己的 head，一个扩展一张表

只改版本表，不动任何业务表；幂等，可重复执行；不需要重启后端进程。

用法：
    python scripts/stamp_migration_split.py --dry-run
    python scripts/stamp_migration_split.py
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
CORE_DIR = BACKEND_DIR / "migration" / "versions" / "core"
EXT_ROOT = BACKEND_DIR / "extensions"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import text  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import engine  # noqa: E402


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
                try:
                    val = ast.literal_eval(node.value)
                except (ValueError, SyntaxError):
                    continue
                rev = val if isinstance(val, str) else None
            elif target.id == "down_revision":
                try:
                    val = ast.literal_eval(node.value)
                except (ValueError, SyntaxError):
                    continue
                if isinstance(val, str):
                    downs = [val]
                elif isinstance(val, (tuple, list)):
                    downs = [v for v in val if isinstance(v, str)]
    return rev, downs


def _chain_head(dir_: Path, label: str) -> str:
    graph: dict[str, list[str]] = {}
    for path in sorted(p for p in dir_.rglob("*.py") if p.name != "__init__.py"):
        rev, downs = _read_revision(path)
        if rev is None:
            raise SystemExit(f"FAIL: [{label}] {path.name} 缺少 revision 常量")
        if rev in graph:
            raise SystemExit(f"FAIL: [{label}] revision 重复 {rev}")
        graph[rev] = downs
    if not graph:
        raise SystemExit(f"FAIL: [{label}] 未发现迁移文件 {dir_}")
    referenced = {d for downs in graph.values() for d in downs}
    heads = sorted(rev for rev in graph if rev not in referenced)
    if len(heads) != 1:
        raise SystemExit(f"FAIL: [{label}] head 数量为 {len(heads)}: {heads}；先合并或修复迁移图再拆分")
    return heads[0]


def _extension_dirs() -> list[tuple[str, Path]]:
    if not EXT_ROOT.is_dir():
        return []
    found: list[tuple[str, Path]] = []
    for ext_dir in sorted(EXT_ROOT.iterdir()):
        manifest_file = ext_dir / "manifest.json"
        if not manifest_file.is_file():
            continue
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        migrations_dir = manifest.get("migrations_dir")
        if not isinstance(migrations_dir, str) or not migrations_dir:
            continue
        versions = ext_dir / migrations_dir / "versions"
        if versions.is_dir() and any(versions.glob("*.py")):
            found.append((str(manifest.get("key") or ext_dir.name), versions))
    return found


def _extension_table(key: str) -> str:
    safe = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in key.lower())
    return f"alembic_version_{safe}"


def _rows(conn, table: str) -> list[str]:
    if conn.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar() is None:
        return []
    return [str(r) for r in conn.execute(text(f'SELECT version_num FROM "{table}"')).scalars().all()]


def _stamp(conn, table: str, version: str) -> None:
    conn.execute(
        text(
            f'CREATE TABLE IF NOT EXISTS "{table}" ('
            "version_num VARCHAR(32) NOT NULL, "
            f'CONSTRAINT "{table}_pkc" PRIMARY KEY (version_num))'
        )
    )
    conn.execute(text(f'DELETE FROM "{table}"'))
    conn.execute(text(f'INSERT INTO "{table}" (version_num) VALUES (:v)'), {"v": version})


def main() -> int:
    parser = argparse.ArgumentParser(description="按组件拆分 alembic 版本表（核心 + 每个扩展各一表）")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不写数据库")
    args = parser.parse_args()

    core_head = _chain_head(CORE_DIR, "core")
    ext_targets = [(key, _chain_head(versions, key)) for key, versions in _extension_dirs()]

    print(f"目标：core -> alembic_version = {core_head}")
    for key, head in ext_targets:
        print(f"      {key} -> {_extension_table(key)} = {head}")

    with engine.begin() as conn:
        current = _rows(conn, "alembic_version")
        print(f"当前 alembic_version = {current or '(空)'}")
        if len(current) > 1:
            print("FAIL: 核心版本表有多行（多 head 未合并），先跑 alembic merge 再执行本脚本")
            return 1

        for key, head in ext_targets:
            table = _extension_table(key)
            print(f"当前 {table} = {_rows(conn, table) or '(空)'}")

        already = set(current) == {core_head} and all(
            set(_rows(conn, _extension_table(key))) == {head} for key, head in ext_targets
        )
        if already:
            print("OK: 已经是拆分后的状态，无需改动")
            return 0

        if args.dry_run:
            print("DRY-RUN: 未写入数据库")
            return 0

        _stamp(conn, "alembic_version", core_head)
        for key, head in ext_targets:
            _stamp(conn, _extension_table(key), head)

        print("已写入，回读校验：")
        print(f"  alembic_version = {_rows(conn, 'alembic_version')}")
        for key, head in ext_targets:
            table = _extension_table(key)
            print(f"  {table} = {_rows(conn, table)}")

    print("DONE: 核心链与扩展链已各自独立（核心 alembic_version，扩展 alembic_version_<key>）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
