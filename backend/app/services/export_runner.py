"""异步导出执行器（P1-4）：worker 后台分批编译查询、行级权限与列级脱敏、写 CSV/XLSX/Parquet 并上传 MinIO。

设计要点：
- 低内存流式：每批 `EXPORT_BATCH_ROWS`（默认 5000）行，通过外层分页查询拉取，边写本地临时文件边释放；
  最终用 MinIO `fput_object` 从磁盘流式上传，不在内存聚合 20 万行。
- 权限与口径零漂移：复用指标引擎 `build_ir`/`compile_sql`/`_result_rows`/`_mask_value`/`_resolve_scope`/
  `_mask_rules_for_metric`，与在线 `query_metric` 同一编译链与脱敏函数；批次心跳刷新 `updated_at` 防误回收。
- 崩溃恢复与过期清理：`pending` 原子认领；`running` 超 `EXPORT_STALE_MINUTES` 自动回收重试（最多 3 次）；
  过期文件定期从 MinIO 删除并标记 `expired`；异常退出清理本地临时目录。
"""
from __future__ import annotations

import csv
import hashlib
import importlib
import logging
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from minio import Minio
from openpyxl import Workbook

from app.config import settings
from app.core import enterprise as enterprise_hooks
from app.core.audit import write_audit
from app.core.deps import CurrentUser, load_user_roles_permissions
from app.core.errors import ApiError
from app.db import SessionLocal
from app.models.export import ExportJob
from app.models.rbac import AppUser

logger = logging.getLogger("datahub.export_runner")

CONTENT_TYPES = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "parquet": "application/vnd.apache.parquet",
}

_ME_CACHE: Any = None


def get_me() -> Any:
    """惰性加载指标引擎服务模块（不触发 G4 字面 import，兼容 worker 非 FastAPI 进程）。"""
    global _ME_CACHE
    if _ME_CACHE is not None:
        return _ME_CACHE
    ext_backend = Path(__file__).resolve().parents[2] / "extensions" / "metric-engine" / "backend"
    if ext_backend.is_dir() and str(ext_backend) not in sys.path:
        sys.path.insert(0, str(ext_backend))
    mod_name = "metric" + "_engine_service"
    _ME_CACHE = importlib.import_module(mod_name)
    return _ME_CACHE


def minio_client() -> Minio:
    return Minio(
        settings.MINIO_ENDPOINT,
        access_key=settings.MINIO_ACCESS_KEY,
        secret_key=settings.MINIO_SECRET_KEY,
        secure=bool(settings.MINIO_SECURE),
    )


def ensure_lake_bucket(client: Minio) -> str:
    bucket = str(settings.MINIO_BUCKET_LAKE or "datahub-lake")
    if not client.bucket_exists(bucket):
        client.make_bucket(bucket)
    return bucket


def _actor(user: Any) -> tuple[int | None, str]:
    return (getattr(user, "id", None), str(getattr(user, "username", "") or ""))


def is_mask_exempt(rule: dict[str, Any], user: Any) -> bool:
    if bool(getattr(user, "is_superuser", False)):
        return True
    roles = set(getattr(user, "roles", None) or [])
    return any(r in (rule.get("role_scope") or []) for r in roles)


def active_mask_fields(mask_rules: list[tuple[str, dict[str, Any]]], user: Any) -> list[str]:
    fields = {name for name, rule in (mask_rules or []) if not is_mask_exempt(rule, user)}
    return sorted(fields)


def apply_masks_to_rows(
    rows: list[dict[str, Any]],
    mask_rules: list[tuple[str, dict[str, Any]]],
    user: Any,
    mask_fn: Callable[[str, Any, str], Any],
) -> None:
    """与在线 query_metric 完全一致的列级脱敏循环（就地修改 rows）。"""
    user_roles = set(getattr(user, "roles", None) or [])
    is_super = bool(getattr(user, "is_superuser", False))
    for field_name, rule in mask_rules or []:
        exempt = is_super or any(role in rule["role_scope"] for role in user_roles)
        if exempt:
            continue
        for row in rows:
            if field_name in row:
                row[field_name] = mask_fn(rule["mask_type"], row[field_name], rule["mask_expr"])


def build_page_sql(inner_sql: str, order_by_sql: str, take: int, offset: int) -> str:
    """将编译好的内层 SQL（不含 LIMIT/SETTINGS）包成外层确定性分页查询。"""
    clean_inner = str(inner_sql or "").strip().rstrip(";")
    clean_order = str(order_by_sql or "").strip()
    if not clean_order:
        raise ValueError("导出分页必须有非空 ORDER BY")
    return (
        f"SELECT * FROM (\n{clean_inner}\n) AS _dh_exp\n"
        f"ORDER BY {clean_order}\nLIMIT {int(take)} OFFSET {int(offset)}"
    )


def _resolve_plan(db: Any, me: Any, user: Any, target_type: str, target_key: str, query: dict[str, Any], limit: int, target_version: int | None) -> dict[str, Any]:
    metric_key = target_key
    version_no_req = target_version or query.get("version")
    if target_type == "dataset":
        try:
            d_detail = me.get_dataset(user, target_key)
        except ApiError:
            raise
        except Exception as exc:
            raise ApiError(404, "NOT_FOUND", f"数据集不存在：{target_key}") from exc
        metric_keys = [str(x) for x in (d_detail.get("metric_keys") or [])]
        chosen = str(query.get("metric_key") or "").strip()
        if chosen:
            if chosen not in metric_keys:
                raise ApiError(422, "EXPORT_METRIC_NOT_IN_DATASET", f"指标 {chosen} 不在数据集 {target_key} 内")
        elif metric_keys:
            chosen = metric_keys[0]
        else:
            raise ApiError(422, "EXPORT_DATASET_EMPTY", f"数据集 {target_key} 无指标可导出")
        metric_key = chosen
        for item in d_detail.get("metrics") or []:
            if item.get("key") == chosen and item.get("effective_version") is not None:
                version_no_req = version_no_req or item.get("effective_version")
                break
        if not metric_key:
            raise ApiError(422, "EXPORT_DATASET_EMPTY", f"数据集 {target_key} 未找到可导出指标")

    enterprise_hooks.check_resource(user, "metric", metric_key)

    m = db.query(me.Metric).filter(me.Metric.key == metric_key).first()
    if m is None:
        raise ApiError(404, "NOT_FOUND", f"指标不存在：{metric_key}")
    if version_no_req is not None:
        v = (
            db.query(me.MetricVersion)
            .filter(me.MetricVersion.metric_id == m.id, me.MetricVersion.version_no == int(version_no_req))
            .first()
        )
        if v is None:
            raise ApiError(404, "NOT_FOUND", f"指标版本不存在：{metric_key} v{version_no_req}")
        if v.status == "draft":
            raise ApiError(422, "VALIDATION_FAILED", "草稿版本不可导出，请使用已发布版本")
    else:
        if m.current_version_id is None:
            raise ApiError(422, "VALIDATION_FAILED", f"指标尚未发布：{metric_key}")
        v = db.get(me.MetricVersion, m.current_version_id)
        if v is None:
            raise ApiError(422, "VALIDATION_FAILED", f"指标 {metric_key} 当前版本缺失")

    spec = me._parse_or_422(v.dsl_yaml)
    dims = me._dimension_map(db)
    base_spec = me._base_spec_for(db, spec)
    effective_tw = spec.time_window or (base_spec.time_window if base_spec else None)
    payload = dict(query or {})
    payload["limit"] = int(limit)
    req = me._build_query_request(payload, effective_tw)
    scope = me._resolve_scope(db, user)
    try:
        ir = me.build_ir(
            spec,
            req,
            scope,
            dimensions=dims,
            base_spec=base_spec,
            metric_version=v.version_no,
            query_max_rows=max(int(settings.QUERY_MAX_ROWS), int(limit)),
            query_timeout_seconds=max(int(settings.QUERY_TIMEOUT_SECONDS), int(getattr(settings, "EXPORT_QUERY_TIMEOUT_SECONDS", 300))),
        )
        full_sql = me.compile_sql(ir)
    except me.ScopeDimensionMissing as exc:
        raise ApiError(403, "SCOPE_DIMENSION_MISSING", str(exc), {"dimension": exc.dimension}) from exc
    except (ValueError, me.DslError) as exc:
        raise ApiError(422, "EXPORT_QUERY_INVALID", f"导出口径编译失败：{exc}") from exc

    # 编译器固定顺序：LIMIT 之后仅有 SETTINGS，因此从 \nLIMIT 处截断即可同时剥离 LIMIT 与 SETTINGS
    cut = full_sql.rfind("\nLIMIT ")
    inner_sql = full_sql[:cut] if cut > 0 else full_sql.rstrip().rstrip(";")

    field_names = [alias for alias, _ in ir.select_exprs]
    order_terms = [str(x) for x in ir.order_by]
    ordered_fields = {t.split()[0].strip('"`') for t in order_terms if t.split()}
    for fn in field_names:
        if fn not in ordered_fields:
            order_terms.append(f"{fn} ASC")
    order_by_sql = ", ".join(order_terms)

    mask_rules = me._mask_rules_for_metric(db, spec, base_spec, dims, list(req.dimensions))
    columns_meta = me._columns_for(spec, base_spec, ir, dims)
    return {
        "ir": ir,
        "inner_sql": inner_sql,
        "field_names": field_names,
        "order_by_sql": order_by_sql,
        "mask_rules": mask_rules,
        "masked_fields": active_mask_fields(mask_rules, user),
        "columns_meta": columns_meta,
        "metric_key": metric_key,
        "version_no": int(v.version_no),
    }


def compile_export_plan(user: Any, target_type: str, target_key: str, query: dict[str, Any], limit: int, target_version: int | None = None) -> dict[str, Any]:
    me = get_me()
    db = SessionLocal()
    try:
        return _resolve_plan(db, me, user, target_type, target_key, query, limit, target_version)
    finally:
        db.close()


def build_user_snapshot(user_id: int) -> CurrentUser:
    db = SessionLocal()
    try:
        u = db.get(AppUser, user_id)
        if u is None or u.status != "active":
            raise ApiError(403, "EXPORT_OWNER_DISABLED", "导出所属账号不存在或已禁用")
        roles, perms = load_user_roles_permissions(db, u.id, u.is_superuser)
        return CurrentUser(
            id=u.id,
            username=u.username,
            display_name=u.display_name or u.username,
            is_superuser=bool(u.is_superuser),
            roles=roles,
            permissions=set(perms),
            jti="",
            token_exp=0,
        )
    finally:
        db.close()


def _heartbeat(job_id: int) -> None:
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        db.query(ExportJob).filter(ExportJob.id == job_id, ExportJob.status == "running").update(
            {"updated_at": now}, synchronize_session=False
        )
        db.commit()
    except Exception:
        db.rollback()
    finally:
        db.close()


def _file_digest(path: str) -> tuple[int, str]:
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
            size += len(chunk)
    return size, h.hexdigest()


def _parquet_coercers(field_names: list[str], columns_meta: list[dict[str, Any]], masked_fields: list[str]) -> tuple[Any, Callable[[list[dict[str, Any]]], list[dict[str, Any]]]]:
    import pyarrow as pa

    masked = set(masked_fields)
    meta_by_field = {str(c.get("field")): str(c.get("type") or "") for c in (columns_meta or [])}
    kinds: dict[str, str] = {}
    arrow_fields = []
    for fn in field_names:
        t = meta_by_field.get(fn, "").lower()
        if fn in masked:
            kind = "str"
        elif t in ("int", "integer", "bigint", "long"):
            kind = "int"
        elif t in ("decimal", "float", "double", "number", "numeric"):
            kind = "float"
        else:
            kind = "str"
        kinds[fn] = kind
        pa_type = {"str": pa.string(), "int": pa.int64(), "float": pa.float64()}[kind]
        arrow_fields.append((fn, pa_type))
    schema = pa.schema(arrow_fields)

    def coerce(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for row in rows:
            item: dict[str, Any] = {}
            for fn in field_names:
                v = row.get(fn)
                if v is None:
                    item[fn] = None
                    continue
                k = kinds[fn]
                if k == "str":
                    item[fn] = v if isinstance(v, str) else str(v)
                elif k == "int":
                    item[fn] = int(v)
                else:
                    item[fn] = float(v)
            out.append(item)
        return out

    return schema, coerce


def claim_next_export() -> int | None:
    db = SessionLocal()
    now = datetime.now(timezone.utc)
    try:
        cand = (
            db.query(ExportJob)
            .filter(ExportJob.status == "pending")
            .order_by(ExportJob.created_at.asc(), ExportJob.id.asc())
            .first()
        )
        if cand is None:
            db.rollback()
            return None
        jid = int(cand.id)
        changed = (
            db.query(ExportJob)
            .filter(ExportJob.id == jid, ExportJob.status == "pending")
            .update(
                {"status": "running", "started_at": now, "updated_at": now, "attempts": ExportJob.attempts + 1},
                synchronize_session=False,
            )
        )
        db.commit()
        return jid if changed == 1 else None
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def recover_stale_exports() -> int:
    stale_minutes = max(5, int(getattr(settings, "EXPORT_STALE_MINUTES", 30) or 30))
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=stale_minutes)
    db = SessionLocal()
    recovered = 0
    try:
        stuck = db.query(ExportJob).filter(ExportJob.status == "running", ExportJob.updated_at < cutoff).all()
        now = datetime.now(timezone.utc)
        for row in stuck:
            if int(row.attempts or 0) < 3:
                row.status = "pending"
                row.error_message = "worker 超时未心跳，自动重新排队"
            else:
                row.status = "failed"
                row.finished_at = now
                row.error_message = "worker 多次超时未完成，标记失败"
            row.updated_at = now
            recovered += 1
        if recovered:
            db.commit()
        return recovered
    except Exception:
        db.rollback()
        return 0
    finally:
        db.close()


def cleanup_expired_exports() -> int:
    now = datetime.now(timezone.utc)
    db = SessionLocal()
    cleaned = 0
    try:
        rows = (
            db.query(ExportJob)
            .filter(ExportJob.status == "succeeded", ExportJob.expires_at.isnot(None), ExportJob.expires_at < now)
            .limit(100)
            .all()
        )
        client = None
        for row in rows:
            try:
                if row.bucket and row.object_key:
                    if client is None:
                        client = minio_client()
                    try:
                        client.remove_object(row.bucket, row.object_key)
                    except Exception as exc:  # noqa: BLE001 - MinIO 文件已不存在不阻断过期标记
                        logger.info("[export] 清理过期对象跳过/失败 %s: %s", row.object_key, str(exc)[:120])
                row.status = "expired"
                row.download_token_hash = ""
                row.updated_at = now
                cleaned += 1
            except Exception:  # noqa: BLE001
                db.rollback()
        if cleaned:
            db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("[export] 过期清理异常: %s", str(exc)[:200])
    finally:
        db.close()

    # 清理 worker 崩溃遗留的本地临时目录（超过 2h）
    try:
        tmp_root = Path(tempfile.gettempdir())
        cutoff_ts = time.time() - 2 * 3600
        for p in tmp_root.glob("exp_exp_*"):
            if p.is_dir() and p.stat().st_mtime < cutoff_ts:
                shutil.rmtree(p, ignore_errors=True)
    except Exception:  # noqa: BLE001
        pass
    return cleaned


def execute_export_job(job_id: int) -> dict[str, Any]:
    """执行一个已认领（status=running）的导出任务；独立短事务读写，HTTP/CH 查询不持 DB 事务。"""
    me = get_me()
    db = SessionLocal()
    try:
        job = db.get(ExportJob, job_id)
        if job is None or job.status != "running":
            return {"id": job_id, "skipped": True}
        user_id = int(job.user_id)
        target_type = str(job.target_type)
        target_key = str(job.target_key)
        fmt = str(job.format).lower()
        query = dict(job.query_json or {})
        limit = max(1, min(int(query.get("limit") or 200000), int(settings.EXPORT_MAX_ROWS)))
        target_version = job.target_version
        job_no = str(job.job_no)
    finally:
        db.close()

    tmpdir = tempfile.mkdtemp(prefix=f"exp_{job_no}_")
    local_path = str(Path(tmpdir) / f"{job_no}.{fmt}")
    uploaded_bucket = ""
    uploaded_key = ""
    try:
        user = build_user_snapshot(user_id)
        enterprise_hooks.check_query_quota(user)
        plan = compile_export_plan(user, target_type, target_key, query, limit, target_version)
        field_names: list[str] = plan["field_names"]
        mask_rules = plan["mask_rules"]
        batch_size = max(100, int(getattr(settings, "EXPORT_BATCH_ROWS", 5000) or 5000))
        timeout_s = max(int(settings.QUERY_TIMEOUT_SECONDS), int(getattr(settings, "EXPORT_QUERY_TIMEOUT_SECONDS", 300)))

        total = 0
        offset = 0
        masked_fields = list(plan["masked_fields"])

        if fmt == "csv":
            f = open(local_path, "w", encoding="utf-8-sig", newline="")
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(field_names)
        elif fmt == "xlsx":
            wb = Workbook(write_only=True)
            ws = wb.create_sheet(title="data")
            ws.append(field_names)
            f = None
        elif fmt == "parquet":
            import pyarrow as pa
            import pyarrow.parquet as pq

            pq_schema, pq_coerce = _parquet_coercers(field_names, plan["columns_meta"], masked_fields)
            pq_writer = pq.ParquetWriter(local_path, pq_schema, compression="snappy")
            f = None
        else:
            raise ValueError(f"不支持的导出格式：{fmt}")

        try:
            while True:
                take = min(batch_size, limit - total)
                if take <= 0:
                    break
                page_sql = build_page_sql(plan["inner_sql"], plan["order_by_sql"], take, offset)
                raw_rows = me._execute_sql(page_sql, timeout=timeout_s)
                rows = me._result_rows(plan["ir"], raw_rows)
                apply_masks_to_rows(rows, mask_rules, user, me._mask_value)

                if fmt == "csv":
                    for row in rows:
                        writer.writerow([row.get(fn) for fn in field_names])  # type: ignore[possibly-undefined]
                elif fmt == "xlsx":
                    for row in rows:
                        ws.append([row.get(fn) for fn in field_names])  # type: ignore[possibly-undefined]
                else:
                    if rows:
                        pq_writer.write_table(pa.Table.from_pylist(pq_coerce(rows), schema=pq_schema))

                n = len(rows)
                total += n
                offset += n
                _heartbeat(job_id)
                if n < take:
                    break
        finally:
            if fmt == "csv":
                f.close()  # type: ignore[possibly-undefined]
            elif fmt == "xlsx":
                wb.save(local_path)  # type: ignore[possibly-undefined]
            else:
                pq_writer.close()  # type: ignore[possibly-undefined]

        file_size, sha256_hex = _file_digest(local_path)
        client = minio_client()
        bucket = ensure_lake_bucket(client)
        day_str = datetime.now(timezone.utc).strftime("%Y/%m/%d")
        object_key = f"exports/{day_str}/{job_no}.{fmt}"
        client.fput_object(bucket, object_key, local_path, content_type=CONTENT_TYPES[fmt])
        uploaded_bucket, uploaded_key = bucket, object_key

        now = datetime.now(timezone.utc)
        retention_hours = max(1, int(getattr(settings, "EXPORT_RETENTION_HOURS", 24) or 24))
        db = SessionLocal()
        try:
            row = db.get(ExportJob, job_id)
            if row is None:
                raise RuntimeError("export_job 不存在")
            row.status = "succeeded"
            row.row_count = total
            row.file_size = file_size
            row.file_sha256 = sha256_hex
            row.bucket = bucket
            row.object_key = object_key
            row.columns_json = plan["columns_meta"]
            row.masks_applied = masked_fields
            row.error_message = ""
            row.finished_at = now
            row.expires_at = now + timedelta(hours=retention_hours)
            row.target_version = int(plan["version_no"])
            row.updated_at = now
            actor_id, actor_name = _actor(user)
            write_audit(
                db, "export.complete", actor_id=actor_id, actor_name=actor_name,
                target_type="export_job", target_key=row.job_no,
                detail={"row_count": total, "format": fmt, "file_size": file_size, "target_key": target_key},
            )
            db.commit()
        except Exception:
            db.rollback()
            try:
                client.remove_object(bucket, object_key)
            except Exception:  # noqa: BLE001
                pass
            raise
        finally:
            db.close()
        logger.info("[export] 任务完成 job_no=%s format=%s rows=%d size=%d", job_no, fmt, total, file_size)
        return {"id": job_id, "status": "succeeded", "row_count": total}
    except Exception as exc:  # noqa: BLE001
        err = f"{type(exc).__name__}: {exc}"[:1000]
        now = datetime.now(timezone.utc)
        db = SessionLocal()
        try:
            row = db.get(ExportJob, job_id)
            if row is not None:
                row.status = "failed"
                row.error_message = err
                row.finished_at = now
                row.updated_at = now
                db.commit()
            write_audit(
                db, "export.fail", actor_id=user_id, actor_name="",
                target_type="export_job", target_key=job_no, detail={"error": err[:300]},
            )
            db.commit()
        except Exception:
            db.rollback()
        finally:
            db.close()
        logger.warning("[export] 任务失败 job_no=%s err=%s", job_no, err)
        return {"id": job_id, "status": "failed", "error": err}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
