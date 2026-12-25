"""Dagster 调度骨架（01 篇第 3 节）：ODS 同步 → dbt 分层建模 → ADS。

设计约束：
- dbt 不作为守护进程，只由本调度以 CLI 子进程方式调用；
- 运行前校验上游 asset 就绪（Dagster 依赖图保证）；
- `manifest.json` 由 dbt 产出，供闭源血缘解析器消费。

用法：
    dagster dev -m app.scheduler.definitions          # 本地开发（8611）
    python -m app.scheduler.definitions --materialize  # 手动跑一次全链路
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from dagster import (
    AssetExecutionContext,
    AssetSelection,
    DefaultScheduleStatus,
    DefaultSensorStatus,
    Definitions,
    ScheduleDefinition,
    SensorEvaluationContext,
    asset,
    define_asset_job,
    sensor,
)

from app.core.heartbeat import write_heartbeat

REPO_ROOT = Path(__file__).resolve().parents[3]
DBT_PROJECT_DIR = REPO_ROOT / "dbt"
DBT_PROFILES_DIR = Path(os.environ.get("DBT_PROFILES_DIR", REPO_ROOT / "data" / "dbt"))


def _dbt_env() -> dict[str, str]:
    """dbt 子进程环境：连接信息全部继承后端 .env，不在代码里写死。"""
    from app.config import settings

    env = os.environ.copy()
    env.update(
        {
            "CLICKHOUSE_HOST": settings.CLICKHOUSE_HOST,
            "CLICKHOUSE_HTTP_PORT": str(settings.CLICKHOUSE_HTTP_PORT),
            "CLICKHOUSE_USER": settings.CLICKHOUSE_USER,
            "CLICKHOUSE_PASSWORD": settings.CLICKHOUSE_PASSWORD,
            "DBT_PROFILES_DIR": str(DBT_PROFILES_DIR),
            "DBT_TARGET": settings.DBT_TARGET,
            "TZ": settings.TZ,
        }
    )
    return env


def _dbt_bin() -> str:
    found = shutil.which("dbt")
    if found:
        return found
    candidate = Path(sys.executable).parent / "dbt"
    if candidate.is_file():
        return str(candidate)
    raise RuntimeError("未找到 dbt 可执行文件，请确认已安装 dbt-core 与 dbt-clickhouse")


@asset(group_name="ods", compute_kind="connector", description="按 sync_job 全量/增量同步到 ClickHouse ODS")
def ods_sync(context: AssetExecutionContext) -> dict[str, Any]:
    from app.db import SessionLocal
    from app.models.sync import SyncJob
    from app.worker.engine import run_sync_job

    db = SessionLocal()
    try:
        rows = (
            db.query(SyncJob.key)
            .filter(
                SyncJob.enabled.is_(True),
                SyncJob.deleted_at.is_(None),
                SyncJob.mode != "cdc",  # 实时 CDC 由 cdc_listener 常驻消费
            )
            .order_by(SyncJob.id)
            .all()
        )
        keys = [r[0] for r in rows]
    finally:
        db.close()

    if not keys:
        context.log.warning("没有启用中的 sync_job，ODS 阶段跳过")
        return {"jobs": 0, "status": {}}

    status: dict[str, str] = {}
    failed: list[str] = []
    for key in keys:
        result = run_sync_job(key, trigger_type="schedule")
        status[key] = result.status
        context.log.info("%s → %s (rows=%d)", key, result.status, result.rows_written)
        if result.status not in ("success", "skipped"):
            failed.append(f"{key}:{result.status}:{result.error_msg[:120]}")
    if failed:
        raise RuntimeError("ODS 同步失败: " + "; ".join(failed))
    return {"jobs": len(keys), "status": status}


@asset(
    group_name="transform",
    compute_kind="dbt",
    deps=[ods_sync],
    description="dbt build：DWD 明细 → DWS 汇总 → ADS 物化，产出 manifest.json",
)
def dbt_build(context: AssetExecutionContext) -> dict[str, Any]:
    if not DBT_PROJECT_DIR.is_dir():
        raise RuntimeError(f"dbt 项目目录不存在: {DBT_PROJECT_DIR}")
    cmd = [_dbt_bin(), "build", "--no-use-colors"]
    context.log.info("执行: %s (cwd=%s)", " ".join(cmd), DBT_PROJECT_DIR)
    proc = subprocess.run(
        cmd,
        cwd=str(DBT_PROJECT_DIR),
        env=_dbt_env(),
        capture_output=True,
        text=True,
        timeout=3600,
    )
    tail = "\n".join(proc.stdout.strip().splitlines()[-8:])
    if proc.returncode != 0:
        context.log.error("%s\n%s", proc.stdout[-4000:], proc.stderr[-2000:])
        raise RuntimeError(f"dbt build 失败（exit={proc.returncode}）")
    manifest = DBT_PROJECT_DIR / "target" / "manifest.json"
    return {
        "exit_code": proc.returncode,
        "manifest": str(manifest),
        "manifest_exists": manifest.is_file(),
        "tail": tail,
    }


@asset(
    group_name="quality",
    compute_kind="governance",
    deps=[dbt_build],
    description="质量规则巡检：error 级失败阻断下游 ADS 刷新（M2-04 / M2-05）",
)
def quality_check(context: AssetExecutionContext) -> dict[str, Any]:
    from app.api.v1.quality import execute_quality_run_all
    from app.core.errors import ApiError

    try:
        result = execute_quality_run_all()
    except ApiError as exc:
        if exc.error == "EXTENSION_DISABLED":
            context.log.warning("governance 未启用，质量巡检跳过")
            return {"skipped": True, "reason": exc.message}
        raise
    context.log.info(
        "质量巡检完成：total=%d pass=%d fail=%d error=%d blocked=%s",
        result.get("total", 0),
        result.get("passed", 0),
        result.get("failed", 0),
        result.get("errors", 0),
        result.get("blocked"),
    )
    for run in result.get("runs", []):
        if run.get("status") != "pass":
            context.log.warning("规则 %s %s: %s", run.get("rule_key"), run.get("status"), run.get("message"))
    if result.get("blocked"):
        raise RuntimeError("质量规则 error 级失败，阻断下游 ADS 刷新")
    return result


@asset(
    group_name="ads",
    compute_kind="metric-engine",
    deps=[dbt_build, quality_check],
    description="ADS 物化刷新：对 refresh_mode=materialized 的 dataset 逐个重算 ads_* 表（M1-09）",
)
def ads_refresh(context: AssetExecutionContext) -> dict[str, Any]:
    from app.api.v1.datasets import execute_ads_refresh_all
    from app.core.errors import ApiError

    try:
        result = execute_ads_refresh_all()
    except ApiError as exc:
        if exc.error == "EXTENSION_DISABLED":
            context.log.warning("metric-engine 未启用，ADS 物化刷新跳过")
            return {"skipped": True, "reason": exc.message}
        raise
    context.log.info(
        "ADS 物化刷新完成：refreshed=%d failed=%d",
        result.get("refreshed", 0),
        len(result.get("failed", [])),
    )
    for item in result.get("failed", []):
        context.log.error("ADS 刷新失败 %s: %s", item.get("dataset"), item.get("error"))
    if result.get("failed"):
        raise RuntimeError(f"ADS 刷新存在失败：{result['failed']}")
    return result


@asset(
    group_name="alert",
    compute_kind="dashboard-studio",
    deps=[dbt_build],
    description="阈值预警评估：按 alert_rule 拉取指标并推送 Webhook（M3-06）",
)
def alert_eval(context: AssetExecutionContext) -> dict[str, Any]:
    from app.api.v1.alerts import execute_alert_eval
    from app.core.errors import ApiError

    try:
        result = execute_alert_eval()
    except ApiError as exc:
        if exc.error == "EXTENSION_DISABLED":
            context.log.warning("dashboard-studio 未启用，预警评估跳过")
            return {"skipped": True, "reason": exc.message}
        raise
    context.log.info(
        "预警评估完成：evaluated=%d triggered=%d silenced=%d",
        result.get("evaluated", 0),
        result.get("triggered", 0),
        result.get("silenced", 0),
    )
    return result


daily_pipeline_job = define_asset_job(
    name="daily_pipeline",
    selection=AssetSelection.all(),
    description="每日全链路：ODS 同步 → dbt 建模 → 质量巡检 → ADS 物化刷新 → 预警评估",
)

daily_pipeline_schedule = ScheduleDefinition(
    job=daily_pipeline_job,
    cron_schedule="30 2 * * *",
    execution_timezone="Asia/Shanghai",
    name="daily_pipeline_schedule",
    default_status=DefaultScheduleStatus.RUNNING,
)


@sensor(
    job=daily_pipeline_job,
    name="scheduler_heartbeat",
    minimum_interval_seconds=30,
    default_status=DefaultSensorStatus.RUNNING,
    description="每 30 秒写入调度心跳（CHK-13）",
)
def scheduler_heartbeat(context: SensorEvaluationContext):
    try:
        write_heartbeat("scheduler", version=context.repository_def.name if context.repository_def else "")
    except Exception as exc:  # noqa: BLE001 - 心跳失败不阻断调度
        context.log.warning("[scheduler] 心跳写入失败: %s", exc)
    return None


defs = Definitions(
    assets=[ods_sync, dbt_build, quality_check, ads_refresh, alert_eval],
    jobs=[daily_pipeline_job],
    schedules=[daily_pipeline_schedule],
    sensors=[scheduler_heartbeat],
)


def main() -> int:
    parser = argparse.ArgumentParser(description="DataHub 调度骨架自检")
    parser.add_argument("--materialize", action="store_true", help="手动执行一次全链路")
    args = parser.parse_args()
    if not args.materialize:
        print("使用 `dagster dev -m app.scheduler.definitions` 启动，或加 --materialize 自检")
        return 0

    from dagster import materialize

    result = materialize([ods_sync, dbt_build, quality_check, ads_refresh, alert_eval])
    print(json.dumps({"success": result.success}, ensure_ascii=False))
    return 0 if result.success else 1


if __name__ == "__main__":
    sys.exit(main())
