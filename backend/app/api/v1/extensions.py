"""扩展管理接口（权限 datahub:extension:admin，契约见 06 篇第 9 节）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from sqlalchemy.orm import Session

from app.core.audit import write_audit
from app.core.deps import CurrentUser, get_current_user, get_db, require_permission
from app.core.response import ok
from app.extension.loader import manager

router = APIRouter(prefix="/extensions", tags=["extensions"])
_ADMIN = require_permission("datahub:extension:admin")


def _bind(request: Request) -> None:
    manager.app = request.app


@router.get("")
def list_extensions(
    status: str | None = Query(default=None),
    _: CurrentUser = Depends(_ADMIN),
) -> dict:
    return ok({"items": manager.list_extensions(status)})


@router.get("/enabled")
def list_enabled_extensions(_: CurrentUser = Depends(get_current_user)) -> dict:
    """任意登录用户可读：前端据此加载插件资源（只暴露渲染所需字段）。"""
    items = [
        {
            "key": row["key"],
            "name": row.get("name", ""),
            "version": row.get("version", ""),
            "status": row.get("status", ""),
        }
        for row in manager.list_extensions("enabled")
    ]
    return ok({"items": items})


@router.get("/enabled")
def list_enabled_extensions(_: CurrentUser = Depends()) -> dict:
    """任意登录用户可读：前端加载已启用扩展的 plugin.js（只读用户也需要扩展菜单与路由）。"""
    items = manager.list_extensions("enabled")
    return ok(
        {
            "items": [
                {
                    "key": item.get("key"),
                    "name": item.get("name"),
                    "version": item.get("version"),
                    "status": item.get("status"),
                }
                for item in items
                if item.get("loaded", True)
            ]
        }
    )


@router.post("/install")
async def install_extension(
    request: Request,
    file: UploadFile = File(...),
    admin: CurrentUser = Depends(_ADMIN),
    db: Session = Depends(get_db),
) -> dict:
    _bind(request)
    data = await file.read()
    manifest = manager.install_zip(file.filename or "extension.zip", data)
    write_audit(
        db,
        "ext.install",
        request=request,
        actor_id=admin.id,
        actor_name=admin.username,
        target_type="extension",
        target_key=manifest.key,
        detail={"ext_key": manifest.key, "version": manifest.version, "result": "installed"},
    )
    db.commit()
    return ok(
        {
            "key": manifest.key,
            "name": manifest.name,
            "version": manifest.version,
            "status": "installed",
        }
    )


@router.post("/{key}/enable")
def enable_extension(
    key: str,
    request: Request,
    admin: CurrentUser = Depends(_ADMIN),
    db: Session = Depends(get_db),
) -> dict:
    _bind(request)
    rec = manager.enable_extension(key)
    write_audit(
        db,
        "ext.enable",
        request=request,
        actor_id=admin.id,
        actor_name=admin.username,
        target_type="extension",
        target_key=key,
        detail={
            "ext_key": key,
            "version": rec.manifest.version if rec.manifest else "",
            "result": "enabled",
        },
    )
    db.commit()
    return ok(manager.health_info(key))


@router.post("/{key}/disable")
def disable_extension(
    key: str,
    request: Request,
    admin: CurrentUser = Depends(_ADMIN),
    db: Session = Depends(get_db),
) -> dict:
    _bind(request)
    manager.disable_extension(key)
    write_audit(
        db,
        "ext.disable",
        request=request,
        actor_id=admin.id,
        actor_name=admin.username,
        target_type="extension",
        target_key=key,
        detail={"ext_key": key, "result": "disabled"},
    )
    db.commit()
    return ok(manager.health_info(key))


@router.delete("/{key}")
def uninstall_extension(
    key: str,
    request: Request,
    purge: bool = Query(default=False),
    admin: CurrentUser = Depends(_ADMIN),
    db: Session = Depends(get_db),
) -> dict:
    _bind(request)
    manager.uninstall_extension(key, purge=purge)
    write_audit(
        db,
        "ext.uninstall",
        request=request,
        actor_id=admin.id,
        actor_name=admin.username,
        target_type="extension",
        target_key=key,
        detail={"ext_key": key, "result": "uninstalled", "purge": purge},
    )
    db.commit()
    return ok({"key": key, "uninstalled": True, "purge": purge})


@router.get("/{key}/health")
def extension_health(key: str, _: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(manager.health_info(key))
