"""异步导出 API 业务层（P1-4）：创建校验、列表/详情属主隔离、一次性签名下载令牌与兑换。"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func

from app.config import settings
from app.core import enterprise as enterprise_hooks
from app.core.audit import write_audit
from app.core.errors import ApiError
from app.db import SessionLocal
from app.models.export import ExportJob
from app.services.export_runner import (
    CONTENT_TYPES,
    compile_export_plan,
    minio_client,
)

FORMATS = ("csv", "xlsx", "parquet")
QUERY_KEYS = ("dimensions", "filters", "time_range", "granularity", "order_by", "metric_key")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _actor(user: Any) -> tuple[int | None, str]:
    return (getattr(user, "id", None), str(getattr(user, "username", "") or ""))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def normalize_format(value: Any) -> str:
    raw = str(value or "csv").strip().lower()
    if raw == "excel":
        raw = "xlsx"
    if raw not in FORMATS:
        raise ApiError(422, "EXPORT_FORMAT_INVALID", f"导出格式仅支持 csv / xlsx(excel) / parquet，收到：{value}")
    return raw


def job_to_dict(row: ExportJob) -> dict[str, Any]:
    q = dict(row.query_json or {})
    public_q = {k: v for k, v in q.items() if not str(k).startswith("_")}
    return {
        "id": int(row.id),
        "job_no": row.job_no,
        "user_id": int(row.user_id),
        "username": row.username,
        "target_type": row.target_type,
        "target_key": row.target_key,
        "format": row.format,
        "query_json": public_q,
        "target_version": row.target_version,
        "status": row.status,
        "attempts": int(row.attempts or 0),
        "row_count": int(row.row_count or 0),
        "file_size": int(row.file_size or 0),
        "file_sha256": row.file_sha256,
        "bucket": row.bucket,
        "object_key": row.object_key if row.status != "expired" else "",
        "columns": list(row.columns_json or []),
        "masks_applied": list(row.masks_applied or []),
        "error_message": row.error_message or "",
        "started_at": _iso(row.started_at),
        "finished_at": _iso(row.finished_at),
        "expires_at": _iso(row.expires_at),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def create_export(user: Any, payload: dict[str, Any]) -> dict[str, Any]:
    fmt = normalize_format(payload.get("format"))
    target_type = str(payload.get("target_type") or "metric").strip().lower()
    if target_type not in ("metric", "dataset"):
        raise ApiError(422, "EXPORT_TARGET_INVALID", "target_type 仅支持 metric 或 dataset")
    target_key = str(
        payload.get("target_key") or payload.get("metric_key") or payload.get("dataset_key") or payload.get("key") or ""
    ).strip()
    if not target_key:
        raise ApiError(422, "VALIDATION_FAILED", "缺少导出目标 target_key / metric_key")

    q_raw = payload.get("query") if isinstance(payload.get("query"), dict) else {}
    query: dict[str, Any] = dict(q_raw)
    for k in QUERY_KEYS:
        if k in payload and payload[k] is not None and k not in query:
            query[k] = payload[k]
    if "version" in payload and payload.get("version") is not None and "version" not in query:
        query["version"] = payload["version"]

    max_rows = max(1, int(getattr(settings, "EXPORT_MAX_ROWS", 1_000_000) or 1_000_000))
    raw_limit = payload.get("limit") if payload.get("limit") is not None else query.get("limit")
    try:
        limit = int(raw_limit if raw_limit is not None else min(200000, max_rows))
    except (TypeError, ValueError) as exc:
        raise ApiError(422, "VALIDATION_FAILED", "limit 必须为整数") from exc
    if limit < 1 or limit > max_rows:
        raise ApiError(422, "EXPORT_LIMIT_INVALID", f"limit 需在 1 ~ {max_rows} 之间")
    query["limit"] = limit

    # 创建即校验资源 ACL 与口径合法性（编译一次确认维度/过滤/版本/行级范围合法），避免无效任务进入队列
    if target_type == "metric":
        enterprise_hooks.check_resource(user, "metric", target_key)
    else:
        enterprise_hooks.check_resource(user, "dataset", target_key)
    plan = compile_export_plan(user, target_type, target_key, query, limit, payload.get("target_version"))

    max_active = max(1, int(getattr(settings, "EXPORT_MAX_ACTIVE_PER_USER", 5) or 5))
    db = SessionLocal()
    try:
        active_cnt = (
            db.query(func.count(ExportJob.id))
            .filter(ExportJob.user_id == int(user.id), ExportJob.status.in_(("pending", "running")))
            .scalar()
            or 0
        )
        if int(active_cnt) >= max_active:
            raise ApiError(429, "EXPORT_BUSY", f"当前排队/执行中的导出任务已达上限 {max_active}，请稍后再试")
        now = _now()
        job_no = "exp_" + secrets.token_hex(8)
        row = ExportJob(
            job_no=job_no,
            user_id=int(user.id),
            username=str(getattr(user, "username", "") or ""),
            target_type=target_type,
            target_key=target_key,
            format=fmt,
            query_json=query,
            target_version=int(plan["version_no"]),
            status="pending",
            attempts=0,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        db.flush()
        actor_id, actor_name = _actor(user)
        write_audit(
            db, "export.create", actor_id=actor_id, actor_name=actor_name,
            target_type="export_job", target_key=row.job_no,
            detail={"target_type": target_type, "target_key": target_key, "format": fmt, "limit": limit, "version": plan["version_no"]},
        )
        db.commit()
        return job_to_dict(row)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def list_exports(user: Any, *, status: str | None = None, page: int = 1, page_size: int = 50) -> dict[str, Any]:
    db = SessionLocal()
    try:
        q = db.query(ExportJob).filter(ExportJob.user_id == int(user.id))
        if status:
            q = q.filter(ExportJob.status == status)
        total = q.count()
        rows = (
            q.order_by(ExportJob.id.desc())
            .offset((max(1, page) - 1) * max(1, min(page_size, 200)))
            .limit(max(1, min(page_size, 200)))
            .all()
        )
        return {"items": [job_to_dict(r) for r in rows], "total": total, "page": page, "page_size": page_size}
    finally:
        db.close()


def _get_owned(db: Any, user: Any, job_id: int) -> ExportJob:
    row = db.get(ExportJob, int(job_id))
    if row is None:
        raise ApiError(404, "NOT_FOUND", "导出任务不存在")
    # 严格属主隔离：他人导出任务即使持有高权限也不可见/不可下载
    if int(row.user_id) != int(getattr(user, "id", 0)):
        raise ApiError(403, "EXPORT_FORBIDDEN", "无权访问或下载他人的导出任务")
    return row


def get_export(user: Any, job_id: int) -> dict[str, Any]:
    db = SessionLocal()
    try:
        return job_to_dict(_get_owned(db, user, job_id))
    finally:
        db.close()


def retry_export(user: Any, job_id: int) -> dict[str, Any]:
    db = SessionLocal()
    try:
        row = _get_owned(db, user, job_id)
        if row.status not in ("failed", "expired"):
            raise ApiError(422, "EXPORT_RETRY_STATE", f"仅 failed/expired 任务可重新排队，当前状态 {row.status}")
        now = _now()
        row.status = "pending"
        row.attempts = 0
        row.error_message = ""
        row.finished_at = None
        row.download_token_hash = ""
        row.download_token_used = False
        row.updated_at = now
        actor_id, actor_name = _actor(user)
        write_audit(db, "export.retry", actor_id=actor_id, actor_name=actor_name,
                    target_type="export_job", target_key=row.job_no, detail={})
        db.commit()
        return job_to_dict(row)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def mint_download_token(user: Any, job_id: int) -> dict[str, Any]:
    db = SessionLocal()
    try:
        row = _get_owned(db, user, job_id)
        now = _now()
        if row.status != "succeeded":
            raise ApiError(422, "EXPORT_NOT_READY", f"导出文件尚未就绪，当前状态 {row.status}")
        if row.expires_at is not None and row.expires_at <= now:
            raise ApiError(410, "EXPORT_FILE_EXPIRED", "导出文件已过保留期，请重新导出")
        try:
            minio_client().stat_object(row.bucket, row.object_key)
        except Exception as exc:
            raise ApiError(410, "EXPORT_FILE_GONE", "导出文件在对象存储中已不存在，请重新导出") from exc

        ttl = max(30, int(getattr(settings, "EXPORT_TOKEN_TTL_SECONDS", 300) or 300))
        token = secrets.token_urlsafe(32)
        row.download_token_hash = _token_hash(token)
        row.download_token_expires_at = now + timedelta(seconds=ttl)
        row.download_token_used = False
        row.updated_at = now
        actor_id, actor_name = _actor(user)
        write_audit(
            db, "export.mint_download", actor_id=actor_id, actor_name=actor_name,
            target_type="export_job", target_key=row.job_no, detail={"ttl_seconds": ttl, "export_id": int(row.id)},
        )
        db.commit()
        return {
            "url": f"/api/v1/exports/download/{token}",
            "stream_url": f"/api/v1/exports/download/{token}?stream=1",
            "expires_at": _iso(row.download_token_expires_at),
            "expires_in": ttl,
            "one_time": True,
            "export_id": int(row.id),
            "job_no": row.job_no,
            "format": row.format,
            "row_count": int(row.row_count or 0),
            "file_size": int(row.file_size or 0),
            "file_sha256": row.file_sha256,
        }
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def redeem_download_token(token: str, user: Any) -> dict[str, Any]:
    token = (token or "").strip()
    if len(token) < 20 or len(token) > 200:
        raise ApiError(404, "NOT_FOUND", "下载链接无效")
    th = _token_hash(token)
    now = _now()
    db = SessionLocal()
    try:
        row = db.query(ExportJob).filter(ExportJob.download_token_hash == th).first()
        if row is None:
            raise ApiError(404, "NOT_FOUND", "下载链接无效或已失效")
        # 先校验属主（非属主不消耗他人一次性令牌）
        if int(row.user_id) != int(getattr(user, "id", 0)):
            raise ApiError(403, "EXPORT_FORBIDDEN", "无权下载他人的导出文件")
        if row.download_token_used:
            raise ApiError(410, "EXPORT_LINK_USED", "一次性下载链接已被使用，请重新获取下载链接")
        if row.download_token_expires_at is None or row.download_token_expires_at <= now:
            raise ApiError(410, "EXPORT_LINK_EXPIRED", "一次性下载链接已过期，请重新获取下载链接")
        if row.status != "succeeded" or (row.expires_at is not None and row.expires_at <= now):
            raise ApiError(410, "EXPORT_FILE_EXPIRED", "导出文件已失效或已过保留期")

        changed = (
            db.query(ExportJob)
            .filter(
                ExportJob.id == int(row.id),
                ExportJob.download_token_used.is_(False),
                ExportJob.download_token_expires_at > now,
            )
            .update({"download_token_used": True, "updated_at": now}, synchronize_session=False)
        )
        db.commit()
        if changed != 1:
            raise ApiError(410, "EXPORT_LINK_USED", "一次性下载链接已被并发使用")

        job_id = int(row.id)
        bucket, obj_key = str(row.bucket), str(row.object_key)
        filename = f"{row.job_no}.{row.format}"
        row_count = int(row.row_count or 0)
        file_size = int(row.file_size or 0)
        fmt = str(row.format)

        actor_id, actor_name = _actor(user)
        write_audit(
            db, "export.download", actor_id=actor_id, actor_name=actor_name,
            target_type="export_job", target_key=filename.rsplit(".", 1)[0],
            detail={"export_id": job_id, "row_count": row_count},
        )
        db.commit()
        return {
            "bucket": bucket, "object_key": obj_key, "filename": filename,
            "row_count": row_count, "file_size": file_size, "format": fmt,
            "content_type": CONTENT_TYPES.get(fmt, "application/octet-stream"),
            "job_id": job_id,
        }
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
