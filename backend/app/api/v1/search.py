"""全局搜索（C-12）：数据源 / 同步任务 / 指标 / 资产目录统一检索。

指标与资产目录的实现体在闭源扩展，核心只做权限过滤与委托；扩展未启用时自动跳过。
"""
from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user, get_db
from app.core.response import ok
from app.extension.loader import manager
from app.models.sync import DataSource, SyncJob

logger = logging.getLogger("datahub.search")

router = APIRouter(prefix="/search", tags=["search"])


def _quote(value: Any) -> str:
    return quote(str(value or ""), safe="")


def source_item(source: DataSource) -> dict[str, Any]:
    return {
        "type": "source",
        "key": source.key,
        "title": source.name or source.key,
        "subtitle": f"{source.key} · {source.source_type}",
        "path": f"/source/{_quote(source.key)}",
    }


def job_item(job: SyncJob, source_key: str) -> dict[str, Any]:
    return {
        "type": "job",
        "key": job.key,
        "title": job.name or job.key,
        "subtitle": f"{job.key} · {source_key} · {job.mode} · {job.last_status}",
        "path": f"/source/{_quote(source_key)}/jobs/{_quote(job.key)}",
    }


def metric_item(metric: dict[str, Any]) -> dict[str, Any]:
    key = str(metric.get("key") or "")
    return {
        "type": "metric",
        "key": key,
        "title": str(metric.get("name") or key),
        "subtitle": f"指标 · {key} · {metric.get('status', '')}",
        "path": f"/ext/metric-engine/metric/{_quote(key)}",
    }


def asset_item(asset: dict[str, Any]) -> dict[str, Any]:
    asset_type = str(asset.get("asset_type") or "")
    asset_key = str(asset.get("asset_key") or "")
    return {
        "type": "asset",
        "key": asset_key,
        "title": str(asset.get("name") or asset_key),
        "subtitle": f"资产 · {asset_type} · {asset_key}",
        "path": f"/ext/governance/catalog/{_quote(asset_type)}/{_quote(asset_key)}",
    }


def _has_permission(user: CurrentUser, code: str) -> bool:
    return bool(user.is_superuser or code in user.permissions)


@router.get("")
def global_search(
    q: str = Query(..., min_length=1, max_length=100),
    limit: int = Query(5, ge=1, le=20),
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    keyword = q.strip()
    if not keyword:
        return ok({"items": [], "total": 0, "query": ""})
    like = f"%{keyword}%"
    items: list[dict[str, Any]] = []

    if _has_permission(user, "datahub:source:read"):
        sources = (
            db.query(DataSource)
            .filter(
                DataSource.deleted_at.is_(None),
                or_(
                    DataSource.key.ilike(like),
                    DataSource.name.ilike(like),
                    DataSource.description.ilike(like),
                ),
            )
            .order_by(DataSource.id.desc())
            .limit(limit)
            .all()
        )
        items.extend(source_item(s) for s in sources)
        jobs = (
            db.query(SyncJob, DataSource.key)
            .join(DataSource, SyncJob.source_id == DataSource.id)
            .filter(
                SyncJob.deleted_at.is_(None),
                DataSource.deleted_at.is_(None),
                or_(
                    SyncJob.key.ilike(like),
                    SyncJob.name.ilike(like),
                    SyncJob.source_table.ilike(like),
                    SyncJob.target_table.ilike(like),
                ),
            )
            .order_by(SyncJob.id.desc())
            .limit(limit)
            .all()
        )
        items.extend(job_item(job, source_key) for job, source_key in jobs)

    if _has_permission(user, "datahub:metric:read"):
        try:
            rec = manager.records.get("metric-engine")
            if rec is not None and rec.status == "enabled" and rec.loaded:
                router_mod = rec.modules.get("router")
                service = getattr(router_mod, "service", None) if router_mod is not None else None
                if service is not None:
                    result = service.list_metrics(user, q=keyword, page=1, page_size=limit)
                    items.extend(metric_item(m) for m in result.get("items", []))
        except Exception as exc:  # noqa: BLE001 - 扩展检索失败不影响核心结果
            logger.warning("[search] metric-engine search failed: %s", exc)

    if _has_permission(user, "datahub:catalog:read"):
        try:
            rec = manager.records.get("governance")
            if rec is not None and rec.status == "enabled" and rec.loaded:
                router_mod = rec.modules.get("router")
                service = getattr(router_mod, "catalog_service", None) if router_mod is not None else None
                if service is not None:
                    result = service.search_assets(user, q=keyword, page=1, page_size=limit)
                    items.extend(asset_item(a) for a in result.get("items", []))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[search] governance catalog search failed: %s", exc)

    return ok({"items": items, "total": len(items), "query": keyword})
