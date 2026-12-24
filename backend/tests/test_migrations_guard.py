"""迁移图与双仓边界门禁（C-04）：核心链单 head、guard G1/G3 能拦截破坏。"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_core_migration_graph_single_head():
    script = ROOT / "scripts" / "check-migration-graph.py"
    result = subprocess.run(
        [sys.executable, str(script), "--core"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "core: revisions=" in result.stdout
    assert "head=20261223_1300_notify_channel" in result.stdout


def test_core_chain_heads_single_head():
    from app.api.v1.health import _chain_heads

    assert _chain_heads(None) == ["20261223_1300_notify_channel"]


def test_extension_chain_head_ignores_new_core_head(tmp_path):
    """核心链新增迁移后，扩展链 head 仍应是扩展自己的 head（不因合并出现多 head）。"""
    from alembic.config import Config

    from app.extension.loader import manager

    mdir = tmp_path / "ext" / "backend" / "migrations"
    versions = mdir / "versions"
    versions.mkdir(parents=True)
    (versions / "20261222_9999_ext_demo.py").write_text(
        'revision = "20261222_9999_ext_demo"\n'
        'down_revision = "20261221_1100_rbac_full"\n'
        "branch_labels = None\n"
        "depends_on = None\n",
        encoding="utf-8",
    )
    core_versions = ROOT / "backend" / "migration" / "versions" / "core"
    cfg = Config(str(ROOT / "backend" / "migration" / "alembic.ini"))
    cfg.set_main_option("version_path_separator", "space")
    cfg.set_main_option("version_locations", f"{versions} {core_versions}")
    head, anchor = manager._extension_chain_info(mdir, cfg)
    assert head == "20261222_9999_ext_demo"
    assert anchor == "20261221_1100_rbac_full"


def _copy_guard_env(tmp_path: Path) -> None:
    (tmp_path / "scripts").mkdir(parents=True)
    for name in ("guard.sh", "check-migration-graph.py"):
        shutil.copy2(ROOT / "scripts" / name, tmp_path / "scripts" / name)
    shutil.copytree(
        ROOT / "backend" / "migration" / "versions" / "core",
        tmp_path / "backend" / "migration" / "versions" / "core",
    )


def _run_guard(target: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(target / "scripts" / "guard.sh"), str(target)],
        cwd=str(target),
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 环境不保证 bash 可用")
def test_guard_passes_on_repo():
    if shutil.which("bash") is None:
        pytest.skip("bash 不可用")
    result = subprocess.run(
        ["bash", str(ROOT / "scripts" / "guard.sh"), str(ROOT)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "GUARD PASS" in result.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 环境不保证 bash 可用")
def test_guard_fails_on_closed_source_table_in_migration(tmp_path):
    if shutil.which("bash") is None:
        pytest.skip("bash 不可用")
    _copy_guard_env(tmp_path)
    broken = tmp_path / "backend" / "migration" / "versions" / "core" / "20261223_9999_bad.py"
    broken.write_text(
        'revision = "20261223_9999_bad"\n'
        'down_revision = "20261223_1000_security_baseline"\n'
        'SQL = "CREATE TABLE metric_version (id int)"\n',
        encoding="utf-8",
    )
    result = _run_guard(tmp_path)
    assert result.returncode != 0
    assert "FAIL [G1]" in result.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 环境不保证 bash 可用")
def test_guard_fails_on_metric_yaml(tmp_path):
    if shutil.which("bash") is None:
        pytest.skip("bash 不可用")
    _copy_guard_env(tmp_path)
    metrics_dir = tmp_path / "metrics"
    metrics_dir.mkdir()
    (metrics_dir / "oee.yaml").write_text("key: oee\n", encoding="utf-8")
    result = _run_guard(tmp_path)
    assert result.returncode != 0
    assert "FAIL [G3]" in result.stdout
