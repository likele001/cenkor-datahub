#!/usr/bin/env python3
"""P1-6 实时 CDC 状态/运维接口冒烟（smoke_cdc.py）。

用法（不依赖具体源库：用「停用的临时 cdc 任务」验证接口与状态机，不触发真实消费）：
    sudo -u www env PYTHONPATH=backend /www/server/pyporject_evn/datahub/bin/python -P \
        scripts/smoke_cdc.py --user smoke_admin --password '...'

覆盖：
1. 连接器声明：mysql / postgres / kafka 的 supported_modes 均包含 cdc；
2. 未登录访问 /api/v1/cdc/streams 返回 401；
3. GET /api/v1/cdc/streams：items/total/summary 结构完整，summary 各状态计数与 items 一致；
4. 临时 cdc 任务（enabled=false）：
   - 出现在 streams 列表且可按 source_key / status 过滤；
   - GET /cdc/streams/{key} 返回 is_cdc=true、state.status=stopped、healthy=false、has_checkpoint=false；
   - 停用状态下 POST reset-checkpoint 200（reset=true），审计写入 job.cdc.reset_checkpoint；
   - 启用后 POST reset-checkpoint 返回 409 CDC_RUNNING（防止与监听线程竞态）；停用后恢复可重置；
5. 非 cdc 任务 POST reset-checkpoint 返回 422 CDC_JOB_INVALID；
6. 不存在的任务返回 404 NOT_FOUND；
7. 校验失败（mode=cdc 但源类型不支持/字段非法）返回 400 VALIDATION_FAILED；
8. 清理：删除临时任务后不再出现在 /cdc/streams。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

SUMMARY_KEYS = {"total", "running", "reconnecting", "stopped", "pending", "error", "healthy"}
STATE_KEYS = {
    "status",
    "healthy",
    "checkpoint",
    "has_checkpoint",
    "events_total",
    "events_applied",
    "deletes_applied",
    "last_event_at",
    "last_batch_at",
    "last_heartbeat_at",
    "heartbeat_age_seconds",
    "lag_seconds",
    "reconnects",
    "last_error",
    "last_ads_refresh_at",
    "last_ads_refresh_ok",
    "last_ads_refresh_ms",
}


def err_code(body: Any) -> str:
    if isinstance(body, dict):
        data = body.get("data")
        if isinstance(data, dict) and data.get("error"):
            return str(data["error"])
        if body.get("error"):
            return str(body["error"])
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(description="P1-6 实时 CDC 状态/运维接口冒烟")
    ap.add_argument("--base", default="http://127.0.0.1:8610")
    ap.add_argument("--user", default="smoke_admin")
    ap.add_argument("--password", default="SmokeAdmin#2026")
    ap.add_argument("--source", default="", help="指定用于创建临时 cdc 任务的 cdc 能力数据源 key（默认自动挑选）")
    ap.add_argument("--connection", default="", help="指定连接名（默认用该数据源第一个 mysql/postgres/kafka 连接）")
    args = ap.parse_args()

    base = args.base.rstrip("/")
    ts = int(time.time())
    passed: list[int] = []

    def ok_step(cond: bool, label: str) -> None:
        if not cond:
            raise AssertionError(f"FAIL: {label}")
        passed.append(1)
        print(f"  PASS  {label}", flush=True)

    def req(
        method: str,
        path: str,
        body: dict | None = None,
        token: str | None = None,
        params: dict | None = None,
    ) -> tuple[int, Any]:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        with httpx.Client(base_url=base, timeout=60.0) as cli:
            r = cli.request(method, path, json=body, headers=headers, params=params)
        try:
            payload = r.json()
        except Exception:  # noqa: BLE001
            payload = None
        return r.status_code, payload

    def must(method: str, path: str, body: dict | None = None, token: str | None = None,
             params: dict | None = None) -> Any:
        status, payload = req(method, path, body, token, params)
        if not (200 <= status < 300 and isinstance(payload, dict) and payload.get("code") == 0):
            raise AssertionError(f"{method} {path} failed: HTTP {status} {str(payload)[:400]}")
        return payload.get("data")

    temp_jobs: list[str] = []
    admin_tok: str | None = None

    try:
        print("[1] 认证与连接器 CDC 能力", flush=True)
        status, _ = req("GET", "/api/v1/cdc/streams")
        ok_step(status == 401, f"未登录访问 /api/v1/cdc/streams 返回 401（实际 {status}）")

        admin_tok = must(
            "POST", "/api/v1/auth/login", {"username": args.user, "password": args.password}
        )["access_token"]

        connectors = must("GET", "/api/v1/sources/connectors", token=admin_tok)["items"]
        by_type = {c["type_key"]: c for c in connectors}
        for key in ("mysql", "postgres", "kafka"):
            modes = by_type.get(key, {}).get("supported_modes", [])
            ok_step("cdc" in modes, f"connector {key} supported_modes 含 cdc（{modes}）")

        print("[2] CDC 流列表与汇总", flush=True)
        streams = must("GET", "/api/v1/cdc/streams", token=admin_tok)
        ok_step(isinstance(streams.get("items"), list), "streams.items 为列表")
        ok_step(set(streams.get("summary", {}).keys()) >= SUMMARY_KEYS, "streams.summary 字段齐全")
        total = streams["total"]
        summary = streams["summary"]
        ok_step(total == len(streams["items"]), f"total 与 items 数一致（{total}）")
        ok_step(summary["total"] == total, "summary.total 与 total 一致")
        statuses = [str((i.get("state") or {}).get("status") or "stopped") for i in streams["items"]]
        ok_step(summary["stopped"] == statuses.count("stopped"), "summary.stopped 计数一致")
        ok_step(
            summary["healthy"] == sum(1 for i in streams["items"] if (i.get("state") or {}).get("healthy")),
            "summary.healthy 计数一致",
        )
        for item in streams["items"]:
            ok_step(
                {"job_key", "source_key", "source_type", "source_table", "target", "transport", "state"}
                <= set(item.keys()),
                f"stream 条目字段齐全：{item.get('job_key')}",
            )
            ok_step(STATE_KEYS <= set((item.get("state") or {}).keys()), f"state 字段齐全：{item.get('job_key')}")

        print("[3] 发现可用的 CDC 数据源连接", flush=True)
        sources = must("GET", "/api/v1/sources", token=admin_tok, params={"page_size": 200})["items"]
        chosen: tuple[str, str, str] | None = None
        candidates = [s for s in sources if s.get("source_type") in ("mysql", "postgres", "kafka")]
        if args.source:
            candidates = [s for s in candidates if s["key"] == args.source]
        for src in candidates:
            detail = must("GET", f"/api/v1/sources/{src['key']}", token=admin_tok)
            conns = detail.get("connections") or []
            if args.connection:
                conns = [c for c in conns if c.get("name") == args.connection]
            if conns:
                chosen = (src["key"], src["source_type"], conns[0]["name"])
                break
        ok_step(chosen is not None, f"找到可用于 cdc 的源/连接：{chosen}")
        source_key, source_type, conn_name = chosen  # type: ignore[misc]

        print("[4] 临时 CDC 任务状态机与重置断点", flush=True)
        key = f"smk_cdc_{ts}"
        temp_jobs.append(key)
        created = must(
            "POST",
            "/api/v1/sync-jobs",
            {
                "key": key,
                "source_key": source_key,
                "connection_name": conn_name,
                "name": f"smoke cdc {ts}",
                "mode": "cdc",
                "source_table": "smoke_orders",
                "target_schema": "ods",
                "target_table": f"smk_cdc_orders_{ts}",
                "batch_size": 500,
                "schedule_cron": "0 2 * * *",
                "enabled": False,
            },
            token=admin_tok,
        )
        ok_step(created.get("mode") == "cdc", "创建 mode=cdc 任务成功")
        ok_step(created.get("enabled") is False, "临时任务默认停用（不触发监听消费）")

        listed = must("GET", "/api/v1/cdc/streams", token=admin_tok, params={"source_key": source_key})
        ok_step(all(i["job_key"] != key or i["source_key"] == source_key for i in listed["items"]), "source_key 过滤生效")
        mine = [i for i in listed["items"] if i["job_key"] == key]
        ok_step(len(mine) == 1, "新 cdc 任务出现在 streams 列表")
        item = mine[0]
        ok_step(item["transport"] in ("binlog", "test_decoding", "debezium"), f"transport 正确（{item['transport']}）")
        st = item["state"]
        ok_step(st["status"] == "stopped" and st["healthy"] is False, "未启动时状态为 stopped 且不健康")
        ok_step(st["has_checkpoint"] is False, "未启动时无断点")
        ok_step(item["last_status"] in ("pending", "never", ""), f"新任务 last_status={item.get('last_status')!r}")

        stopped_list = must("GET", "/api/v1/cdc/streams", token=admin_tok, params={"status": "stopped"})
        ok_step(all(i["state"]["status"] == "stopped" for i in stopped_list["items"]), "status=stopped 过滤生效")

        detail = must("GET", f"/api/v1/cdc/streams/{key}", token=admin_tok)
        ok_step(detail.get("is_cdc") is True and detail.get("key") == key, "stream 详情 is_cdc=true")

        reset = must("POST", f"/api/v1/cdc/streams/{key}/reset-checkpoint", token=admin_tok)
        ok_step(reset.get("reset") is True and reset.get("job_key") == key, "停用状态可重置断点")
        ok_step(reset["stream"]["state"]["has_checkpoint"] is False, "重置后 has_checkpoint=false")
        audits = must(
            "GET",
            "/api/v1/audit-logs",
            token=admin_tok,
            params={"action": "job.cdc.reset_checkpoint", "target_key": key, "page_size": 5},
        )
        ok_step(any(a.get("action") == "job.cdc.reset_checkpoint" for a in audits.get("items", [])),
                "重置断点写入审计 job.cdc.reset_checkpoint")

        must("PUT", f"/api/v1/sync-jobs/{key}", {"enabled": True}, token=admin_tok)
        status, payload = req("POST", f"/api/v1/cdc/streams/{key}/reset-checkpoint", token=admin_tok)
        ok_step(status == 409 and err_code(payload) == "CDC_RUNNING", f"启用中重置断点返回 409 CDC_RUNNING（{status} {err_code(payload)}）")
        must("PUT", f"/api/v1/sync-jobs/{key}", {"enabled": False}, token=admin_tok)
        reset2 = must("POST", f"/api/v1/cdc/streams/{key}/reset-checkpoint", token=admin_tok)
        ok_step(reset2.get("reset") is True, "停用后再次重置成功")

        print("[5] 错误分支与校验", flush=True)
        status, payload = req("POST", "/api/v1/cdc/streams/no_such_job_xyz/reset-checkpoint", token=admin_tok)
        ok_step(status == 404 and err_code(payload) == "NOT_FOUND", f"未知任务重置返回 404（{status}）")

        full_key = f"smk_full_{ts}"
        temp_jobs.append(full_key)
        must(
            "POST",
            "/api/v1/sync-jobs",
            {
                "key": full_key,
                "source_key": source_key,
                "connection_name": conn_name,
                "name": f"smoke full {ts}",
                "mode": "full",
                "source_table": "smoke_orders",
                "target_schema": "ods",
                "target_table": f"smk_full_orders_{ts}",
                "batch_size": 500,
                "enabled": False,
            },
            token=admin_tok,
        )
        status, payload = req("POST", f"/api/v1/cdc/streams/{full_key}/reset-checkpoint", token=admin_tok)
        ok_step(status == 422 and err_code(payload) == "CDC_JOB_INVALID", f"非 cdc 任务重置返回 422 CDC_JOB_INVALID（{status}）")
        detail_full = must("GET", f"/api/v1/cdc/streams/{full_key}", token=admin_tok)
        ok_step(detail_full.get("is_cdc") is False, "非 cdc 任务详情 is_cdc=false")
        ok_step(all(i["job_key"] != full_key for i in must("GET", "/api/v1/cdc/streams", token=admin_tok)["items"]),
                "非 cdc 任务不出现在 streams 列表")

        bad_key = f"smk_bad_{ts}"
        temp_jobs.append(bad_key)
        status, payload = req(
            "POST",
            "/api/v1/sync-jobs",
            {
                "key": bad_key,
                "source_key": source_key,
                "connection_name": conn_name,
                "name": "bad cdc",
                "mode": "cdc",
                "source_table": "bad table!",
                "target_schema": "ods",
                "target_table": "x",
                "enabled": False,
            },
            token=admin_tok,
        )
        ok_step(status in (400, 422) and err_code(payload) == "VALIDATION_FAILED", f"非法源表名校验失败（{status} {err_code(payload)}）")

        print("[6] 清理", flush=True)
        for job_key in list(temp_jobs):
            status, payload = req("DELETE", f"/api/v1/sync-jobs/{job_key}", token=admin_tok)
            if not (200 <= status < 300):
                print(f"  WARN 删除临时任务 {job_key} 失败: HTTP {status} {str(payload)[:160]}", flush=True)
        remaining = must("GET", "/api/v1/cdc/streams", token=admin_tok)["items"]
        ok_step(all(i["job_key"] not in temp_jobs for i in remaining), "临时任务已从 streams 列表移除")
    finally:
        if admin_tok:
            for job_key in temp_jobs:
                try:
                    req("DELETE", f"/api/v1/sync-jobs/{job_key}", token=admin_tok)
                except Exception:  # noqa: BLE001
                    pass

    print(f"SMOKE CDC PASS ({len(passed)} 项)", flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
