"""异步导出 API（P1-4）：创建导出、任务查询、一次性签名下载 URL 与下载兑换。"""
from __future__ import annotations

from typing import Any, Iterator

from fastapi import APIRouter, Depends, Query
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.core.deps import CurrentUser, get_current_user, require_permission
from app.core.errors import ApiError
from app.core.response import ok
from app.services import export_service as svc
from app.services.export_runner import minio_client

router = APIRouter(prefix="/exports", tags=["exports"])

_READ = require_permission("datahub:export:read")
_WRITE = require_permission("datahub:export:write")


class ExportCreateIn(BaseModel):
    target_type: str = "metric"
    target_key: str | None = None
    metric_key: str | None = None
    dataset_key: str | None = None
    format: str = "csv"
    dimensions: list[str] | None = None
    filters: list[dict[str, Any]] | None = None
    time_range: dict[str, Any] | None = None
    granularity: str | None = None
    order_by: list[dict[str, Any]] | None = None
    version: int | None = None
    limit: int | None = None
    query: dict[str, Any] | None = None


@router.post("")
def create_export(payload: ExportCreateIn, user: CurrentUser = Depends(_WRITE)) -> dict:
    body = payload.model_dump(exclude_none=True)
    return ok(svc.create_export(user, body))


@router.get("")
def list_exports(
    status: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    user: CurrentUser = Depends(_READ),
) -> dict:
    return ok(svc.list_exports(user, status=status, page=page, page_size=page_size))


@router.get("/download/{token}")
def redeem_download(
    token: str,
    stream: bool = Query(False),
    user: CurrentUser = Depends(get_current_user),
):
    info = svc.redeem_download_token(token, user)
    filename_ascii = info["filename"]
    disposition = f'attachment; filename="{filename_ascii}"'
    if stream:
        client = minio_client()
        try:
            obj = client.get_object(info["bucket"], info["object_key"])
        except Exception as exc:
            raise ApiError(410, "EXPORT_FILE_GONE", "导出文件在对象存储中不可读") from exc

        def _iter() -> Iterator[bytes]:
            try:
                for chunk in obj.stream(64 * 1024):
                    yield chunk
            finally:
                obj.close()
                obj.release_conn()

        return StreamingResponse(
            _iter(),
            media_type=info["content_type"],
            headers={
                "Content-Disposition": disposition,
                "X-Export-Row-Count": str(info["row_count"]),
            },
        )

    # 默认：一次性令牌核销后 302 跳转 MinIO 预签名下载 URL（短时有效）
    from app.config import settings

    presign_ttl = max(60, int(getattr(settings, "EXPORT_PRESIGN_TTL_SECONDS", 300) or 300))
    from datetime import timedelta

    presigned = minio_client().presigned_get_object(
        info["bucket"],
        info["object_key"],
        expires=timedelta(seconds=presign_ttl),
        response_headers={"response-content-disposition": disposition},
    )
    return RedirectResponse(url=presigned, status_code=302)


@router.get("/{job_id}")
def get_export(job_id: int, user: CurrentUser = Depends(_READ)) -> dict:
    return ok(svc.get_export(user, job_id))


@router.post("/{job_id}/download-url")
def mint_download_url(job_id: int, user: CurrentUser = Depends(_READ)) -> dict:
    return ok(svc.mint_download_token(user, job_id))


@router.post("/{job_id}/retry")
def retry_export(job_id: int, user: CurrentUser = Depends(_WRITE)) -> dict:
    return ok(svc.retry_export(user, job_id))
