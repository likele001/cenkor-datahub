"""P1-5 共享缓存（Redis L2）冒烟：两进程并发查询 + 一端发布 v2 另一端 ≤1s 失效。

用法：
    python scripts/smoke_cache_l2.py [--user smoke_admin --password ...]
前置：
    - 真实 Redis 可达，且 backend/.env（或环境变量）配置 CACHE_BACKEND=redis、REDIS_URL。
说明：
    子进程直接调用 metric_engine_service.query_metric（独立解释器、独立 L1 TTLCache），
    父进程在两次子进程均命中共享 L2 后发布 v2，测量两子进程首次读到 v2 的延迟。
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
EXT_METRIC = ROOT / "backend" / "extensions" / "metric-engine" / "backend"
for p in (str(BACKEND), str(EXT_METRIC)):
    if p not in sys.path:
        sys.path.insert(0, p)

QUERY_BODY = {
    "dimensions": ["date"],
    "time_range": {"start": "2026-12-18", "end": "2026-12-22"},
    "limit": 0,  # 运行时随机替换
}


def _dsl(key: str, precision: int) -> str:
    return f"""
schema_version: 1
key: {key}
name: L2共享缓存冒烟指标
business_domain: production
metric_type: atom
unit: 件
precision: {precision}
source:
  table: dws_production_output_daily
  dbt_model: dws_production_output_daily
measure:
  column: finished_qty
  aggregate: sum
time_window:
  column: stat_date
  granularity: day
  default: last_7_days
dimensions: [date, workshop, line]
"""


def _purge_metric(key: str) -> None:
    from sqlalchemy import text

    from app.db import SessionLocal

    db = SessionLocal()
    try:
        row = db.execute(text("SELECT id FROM metric WHERE key = :k"), {"k": key}).first()
        if row:
            mid = int(row[0])
            db.execute(text("UPDATE metric SET current_version_id = NULL WHERE id = :i"), {"i": mid})
            if db.execute(text("SELECT to_regclass('dataset_version_pin') IS NOT NULL")).scalar():
                db.execute(text("DELETE FROM dataset_version_pin WHERE metric_id = :i"), {"i": mid})
            db.execute(text("DELETE FROM metric_dimension WHERE metric_id = :i"), {"i": mid})
            db.execute(text("DELETE FROM metric_version WHERE metric_id = :i"), {"i": mid})
            db.execute(text("DELETE FROM metric WHERE id = :i"), {"i": mid})
            db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _child_main(args: argparse.Namespace) -> int:
    from metric_engine_service import query_metric

    body = dict(QUERY_BODY, limit=args.limit)
    deadline = time.monotonic() + args.duration
    out_path = Path(args.out)
    with out_path.open("w", encoding="utf-8") as fh:
        while time.monotonic() < deadline:
            try:
                res = query_metric(None, args.key, body)
                row = {"t": time.time(), "v": int(res.get("metric_version") or 0), "cached": bool(res.get("cached"))}
            except Exception as exc:  # noqa: BLE001
                row = {"t": time.time(), "err": str(exc)}
            fh.write(json.dumps(row) + "\n")
            fh.flush()
            time.sleep(args.interval)
    return 0


def _read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--child", action="store_true")
    parser.add_argument("--key", default="")
    parser.add_argument("--out", default="")
    parser.add_argument("--limit", type=int, default=12345)
    parser.add_argument("--duration", type=float, default=9.0)
    parser.add_argument("--interval", type=float, default=0.1)
    parser.add_argument("--user", default="smoke_admin")
    parser.add_argument("--password", default="")
    args = parser.parse_args()

    if args.child:
        return _child_main(args)

    from app.config import settings
    from app.core.cache_l2 import RedisL2Cache

    cache_backend = str(getattr(settings, "CACHE_BACKEND", "memory")).lower()
    redis_url = str(getattr(settings, "REDIS_URL", "") or "")
    print(f"INFO CACHE_BACKEND={cache_backend} REDIS_URL={redis_url!r}")
    if cache_backend != "redis" or not redis_url:
        print("FAIL 需配置 CACHE_BACKEND=redis 与 REDIS_URL")
        return 1

    l2_probe = RedisL2Cache(redis_url, prefix="datahub:smoke-probe:")
    if not l2_probe.ping():
        print("FAIL Redis ping 失败")
        return 1
    l2_probe.delete_prefix("")

    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(f"{'PASS' if ok else 'FAIL'} {name}" + (f" | {detail}" if detail else ""))
        if not ok:
            failures.append(name)

    # 1) 同进程两个独立 L1 实例通过 L2 共享数据与按前缀失效
    from metric_engine_cache import SharedMetricCache

    c1 = SharedMetricCache()
    c2 = SharedMetricCache()
    probe_key = f"smoke_shared_{random.randint(100000, 999999)}"
    c1.set(probe_key, {"v": 42})
    c2_val = c2.get(probe_key)  # c2 本地 L1 必为空，只能来自 L2
    check("跨实例 L2 共享读取", c2_val == {"v": 42}, f"val={c2_val}")
    c1.invalidate_prefix(probe_key)
    c3 = SharedMetricCache()
    check("L1+L2 按前缀同步失效", c3.get(probe_key) is None)

    # 2) 真实指标两进程并发查询与发布失效
    import subprocess

    from metric_engine_service import create_metric, publish_metric, update_metric

    key = f"l2_cache_smoke_{random.randint(10000, 99999)}"
    limit = random.randint(111, 999)
    _purge_metric(key)
    tmpdir = Path(tempfile.mkdtemp(prefix="dh_l2_smoke_"))
    out_a, out_b = tmpdir / "a.jsonl", tmpdir / "b.jsonl"
    procs: list[subprocess.Popen] = []
    try:
        create_metric(None, {"dsl_yaml": _dsl(key, 0), "changelog": "v1"})
        publish_metric(None, key, {"changelog": "publish v1"})

        cmd_base = [
            sys.executable, str(Path(__file__).resolve()), "--child",
            "--key", key, "--limit", str(limit), "--duration", "10", "--interval", "0.1",
        ]
        procs = [
            subprocess.Popen(cmd_base + ["--out", str(out_a)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True),
            subprocess.Popen(cmd_base + ["--out", str(out_b)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True),
        ]

        # 等两个子进程都至少出现一次 v1 的缓存命中（证明跨进程 L2 命中而非只走各自 L1）
        deadline = time.monotonic() + 5.0
        saw_cache_both = False
        while time.monotonic() < deadline:
            ra, rb = _read_rows(out_a), _read_rows(out_b)
            a_hit = any(r.get("v") == 1 and r.get("cached") for r in ra)
            b_hit = any(r.get("v") == 1 and r.get("cached") for r in rb)
            if a_hit and b_hit:
                saw_cache_both = True
                break
            time.sleep(0.15)
        check("两独立子进程均命中共享 L2 缓存", saw_cache_both)

        # 发布 v2（改 precision，生成新 compiled_hash）
        update_metric(None, key, {"dsl_yaml": _dsl(key, 3), "changelog": "v2"})
        publish_metric(None, key, {"changelog": "publish v2"})
        t_commit = time.time()

        for p in procs:
            p.wait(timeout=15)
        check("两子进程正常退出", all(p.returncode == 0 for p in procs))

        for name, path in (("A", out_a), ("B", out_b)):
            rows = _read_rows(path)
            errs = [r["err"] for r in rows if "err" in r]
            v2_rows = [r for r in rows if r.get("v") == 2]
            first_t = v2_rows[0]["t"] if v2_rows else None
            lag = (first_t - t_commit) if first_t is not None else 999.0
            # 发布时间窗之后不允许再出现 v1（首次 v2 之后）
            post_v1 = [r for r in rows if first_t is not None and r["t"] > first_t and r.get("v") == 1]
            check(
                f"子进程 {name} 在 1s 内读到 v2 且不回退旧版本",
                first_t is not None and 0 <= lag <= 1.0 and not errs and not post_v1,
                f"lag={lag:.3f}s errs={len(errs)} post_v1={len(post_v1)}",
            )
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
        _purge_metric(key)
        metric_cache_invalidate(key)

    print(f"RESULT: {'FAIL' if failures else 'PASS'} failures={len(failures)}")
    return 1 if failures else 0


def metric_cache_invalidate(key: str) -> None:
    from metric_engine_cache import metric_cache

    metric_cache.invalidate_prefix(f"m:{key}:")


if __name__ == "__main__":
    raise SystemExit(main())
