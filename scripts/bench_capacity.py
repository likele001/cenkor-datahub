#!/usr/bin/env python3
"""C-13 容量压测脚本（仅标准库）。

用法示例：
  python3 scripts/bench_capacity.py --base-url http://127.0.0.1:8610 \
    --username admin --password '***' --label 2C2G --out docs/reports/capacity-2c2g.md

输出：Markdown 报告（同时打印到 stdout），包含主机规格、各接口并发延迟分位、吞吐与资源采样。
在 4C8G 目标机上使用同一命令即可得到对应档位实测报告。
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path


def http_call(base: str, method: str, path: str, token: str | None = None, body: dict | None = None, timeout: float = 15.0):
    url = base.rstrip("/") + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    start = time.perf_counter()
    status = 0
    error = ""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
            resp.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
        try:
            exc.read()
        except Exception:  # noqa: BLE001
            pass
    except Exception as exc:  # noqa: BLE001
        error = str(exc)
    latency_ms = (time.perf_counter() - start) * 1000.0
    return status, latency_ms, error


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * pct / 100.0
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    frac = rank - low
    return ordered[low] + (ordered[high] - ordered[low]) * frac


def meminfo() -> dict[str, int]:
    out: dict[str, int] = {}
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                key, _, rest = line.partition(":")
                parts = rest.split()
                if parts:
                    out[key] = int(parts[0])  # kB
    except OSError:
        pass
    return out


def top_processes(limit: int = 8) -> list[tuple[str, int]]:
    try:
        r = subprocess.run(
            ["ps", "-eo", "rss,comm", "--sort=-rss"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        rows: list[tuple[str, int]] = []
        for line in r.stdout.splitlines()[1:]:
            parts = line.strip().split(None, 1)
            if len(parts) == 2 and parts[0].isdigit():
                rows.append((parts[1], int(parts[0])))
            if len(rows) >= limit:
                break
        return rows
    except Exception:  # noqa: BLE001
        return []


class Sampler(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.stop_event = threading.Event()
        self.min_available_kb = 10**12
        self.max_used_kb = 0
        self.max_disk_pct = 0.0
        self.samples = 0

    def run(self) -> None:
        while not self.stop_event.is_set():
            info = meminfo()
            total = info.get("MemTotal", 0)
            avail = info.get("MemAvailable", info.get("MemFree", 0))
            if total:
                self.min_available_kb = min(self.min_available_kb, avail)
                self.max_used_kb = max(self.max_used_kb, total - avail)
                try:
                    usage = shutil.disk_usage("/")
                    self.max_disk_pct = max(self.max_disk_pct, usage.used / usage.total * 100.0)
                except OSError:
                    pass
                self.samples += 1
            self.stop_event.wait(0.2)

    def stop(self) -> None:
        self.stop_event.set()
        self.join(timeout=2)


def run_scenario(base: str, token: str, path: str, concurrency: int, requests: int) -> dict:
    latencies: list[float] = []
    statuses: dict[int, int] = {}
    errors = 0
    lock = threading.Lock()

    def worker(_: int) -> None:
        nonlocal errors
        status, latency_ms, err = http_call(base, "GET", path, token=token)
        with lock:
            latencies.append(latency_ms)
            statuses[status] = statuses.get(status, 0) + 1
            if err:
                errors += 1

    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        list(pool.map(worker, range(requests)))
    elapsed = time.perf_counter() - start
    ok = statuses.get(200, 0)
    return {
        "path": path,
        "requests": requests,
        "concurrency": concurrency,
        "ok": ok,
        "errors": requests - ok,
        "statuses": statuses,
        "elapsed_s": elapsed,
        "rps": requests / elapsed if elapsed > 0 else 0.0,
        "avg_ms": statistics.mean(latencies) if latencies else 0.0,
        "p50_ms": percentile(latencies, 50),
        "p95_ms": percentile(latencies, 95),
        "p99_ms": percentile(latencies, 99),
        "max_ms": max(latencies) if latencies else 0.0,
    }


def build_report(args: argparse.Namespace, login_ms: float, results: list[dict], sampler: Sampler, top: list[tuple[str, int]]) -> str:
    info = meminfo()
    total_mb = info.get("MemTotal", 0) / 1024
    cpu_count = os.cpu_count() or 0
    disk = shutil.disk_usage("/")
    lines: list[str] = []
    lines.append(f"# 容量压测报告 · {args.label}")
    lines.append("")
    lines.append(f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S %Z')}")
    lines.append(f"- 目标 API：`{args.base_url}`")
    lines.append(f"- 压测参数：每个场景 {args.requests} 请求、并发 {args.concurrency}、超时 {args.timeout}s")
    lines.append(f"- 主机：`{socket.gethostname()}` · {cpu_count} vCPU · 内存 {total_mb:.0f} MiB · 根分区 {disk.total / 1024**3:.1f} GiB（已用 {disk.used / disk.total * 100:.1f}%）")
    lines.append(f"- 系统：{platform.system()} {platform.release()} · Python {platform.python_version()}")
    lines.append(f"- 登录接口耗时：{login_ms:.1f} ms")
    lines.append("")
    lines.append("## 1. 接口压测结果")
    lines.append("")
    lines.append("| 场景 | 路径 | 请求数 | 并发 | 成功 | 失败 | 吞吐 (req/s) | 平均 (ms) | P50 (ms) | P95 (ms) | P99 (ms) | 最大 (ms) |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for r in results:
        lines.append(
            f"| {r['name']} | `{r['path']}` | {r['requests']} | {r['concurrency']} | {r['ok']} | {r['errors']} | "
            f"{r['rps']:.1f} | {r['avg_ms']:.1f} | {r['p50_ms']:.1f} | {r['p95_ms']:.1f} | {r['p99_ms']:.1f} | {r['max_ms']:.1f} |"
        )
    lines.append("")
    lines.append("## 2. 资源采样")
    lines.append("")
    if sampler.samples:
        lines.append(f"- 内存峰值占用：{sampler.max_used_kb / 1024:.0f} MiB（最低可用 {sampler.min_available_kb / 1024:.0f} MiB，采样 {sampler.samples} 次）")
        lines.append(f"- 根分区最高使用率：{sampler.max_disk_pct:.1f}%")
    else:
        lines.append("- 资源采样不可用（非 Linux 或 /proc 不可读）")
    if top:
        lines.append("")
        lines.append("| 进程 | 常驻内存 (MiB) |")
        lines.append("|---|---:|")
        for name, rss_kb in top:
            lines.append(f"| `{name}` | {rss_kb / 1024:.1f} |")
    lines.append("")
    lines.append("## 3. 结论与建议")
    lines.append("")
    lines.append(args.notes.strip() if args.notes else "- 以上为单次采样结果，生产容量规划建议连续多轮取 P95/P99 与峰值内存。")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Cenkor DataHub 容量压测")
    parser.add_argument("--base-url", default="http://127.0.0.1:8610")
    parser.add_argument("--username", default="admin")
    parser.add_argument("--password", default=os.environ.get("DATAHUB_ADMIN_PASSWORD", ""))
    parser.add_argument("--label", default="2C2G")
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--requests", type=int, default=120)
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--out", default="")
    parser.add_argument("--notes", default="")
    parser.add_argument(
        "--scenarios",
        default="health:/api/v1/health,sources:/api/v1/sources?page=1&page_size=20,search:/api/v1/search?q=datahub,metrics:/api/v1/metrics?page=1&page_size=20",
        help="逗号分隔的 name:path 列表",
    )
    args = parser.parse_args()
    if not args.password:
        print("缺少 --password 或 DATAHUB_ADMIN_PASSWORD", file=sys.stderr)
        return 2

    status, login_ms, err = http_call(
        args.base_url, "POST", "/api/v1/auth/login", body={"username": args.username, "password": args.password}, timeout=args.timeout
    )
    if status != 200:
        print(f"登录失败 status={status} err={err}", file=sys.stderr)
        return 1
    # 重新取 token 需要响应体，单独请求一次
    req = urllib.request.Request(
        args.base_url.rstrip("/") + "/api/v1/auth/login",
        data=json.dumps({"username": args.username, "password": args.password}).encode(),
        method="POST",
    )
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=args.timeout) as resp:
        token = json.loads(resp.read().decode())["data"]["access_token"]

    scenarios: list[tuple[str, str]] = []
    for item in args.scenarios.split(","):
        if ":" in item:
            name, path = item.split(":", 1)
            scenarios.append((name.strip(), path.strip()))

    for _, path in scenarios:
        for _ in range(args.warmup):
            http_call(args.base_url, "GET", path, token=token, timeout=args.timeout)

    sampler = Sampler()
    sampler.start()
    results: list[dict] = []
    try:
        for name, path in scenarios:
            r = run_scenario(args.base_url, token, path, args.concurrency, args.requests)
            r["name"] = name
            results.append(r)
            print(
                f"[{name}] ok={r['ok']}/{r['requests']} rps={r['rps']:.1f} p50={r['p50_ms']:.1f}ms p95={r['p95_ms']:.1f}ms p99={r['p99_ms']:.1f}ms",
                file=sys.stderr,
            )
    finally:
        sampler.stop()

    report = build_report(args, login_ms, results, sampler, top_processes())
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(report, encoding="utf-8")
        print(f"报告已写入 {out_path}", file=sys.stderr)
    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
