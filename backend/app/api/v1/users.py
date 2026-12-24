"""用户与角色管理（权限 datahub:admin）。"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.config import settings
from app.core.audit import write_audit
from app.core.deps import CurrentUser, get_db, require_permission
from app.core.errors import ApiError
from app.core.security import hash_password, password_policy_errors
from app.core.response import ok
from app.models.rbac import AppPermission, AppRole, AppRolePermission, AppUser, AppUserRole

router = APIRouter(tags=["rbac"])

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,64}$")
_ADMIN = require_permission("datahub:admin")


def _local_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(ZoneInfo(settings.TZ)).isoformat()


def _roles_map(db: Session, user_ids: list[int]) -> dict[int, list[str]]:
    result: dict[int, list[str]] = {uid: [] for uid in user_ids}
    if not user_ids:
        return result
    rows = db.execute(
        text(
            "SELECT ur.user_id, r.code FROM app_user_role ur JOIN app_role r ON r.id = ur.role_id "
            "WHERE ur.user_id = ANY(:ids) ORDER BY r.code"
        ),
        {"ids": user_ids},
    ).all()
    for uid, code in rows:
        result[int(uid)].append(code)
    return result


def _serialize_user(user: AppUser, roles: list[str]) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "email": user.email,
        "phone": user.phone,
        "status": user.status,
        "is_superuser": user.is_superuser,
        "roles": roles,
        "last_login_at": _local_iso(user.last_login_at),
        "created_at": _local_iso(user.created_at),
    }


def _ensure_roles_exist(db: Session, role_codes: list[str]) -> list[AppRole]:
    if not role_codes:
        return []
    uniq = sorted(set(role_codes))
    roles = db.query(AppRole).filter(AppRole.code.in_(uniq)).all()
    found = {r.code for r in roles}
    missing = [c for c in uniq if c not in found]
    if missing:
        raise ApiError(
            422,
            "VALIDATION_FAILED",
            "角色不存在：" + ", ".join(missing),
            {"errors": [{"field": "roles", "message": f"未知角色 {c}"} for c in missing]},
        )
    return roles


class UserCreateIn(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=128)
    display_name: str = Field(default="", max_length=64)
    email: str = Field(default="", max_length=128)
    phone: str = Field(default="", max_length=32)
    roles: list[str] = Field(default_factory=list)
    is_superuser: bool = False


class UserUpdateIn(BaseModel):
    display_name: str | None = Field(default=None, max_length=64)
    email: str | None = Field(default=None, max_length=128)
    phone: str | None = Field(default=None, max_length=32)
    status: str | None = None
    roles: list[str] | None = None
    is_superuser: bool | None = None
    password: str | None = Field(default=None, max_length=128)


@router.get("/users")
def list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    _: CurrentUser = Depends(_ADMIN),
    db: Session = Depends(get_db),
) -> dict:
    total = db.query(func.count(AppUser.id)).scalar() or 0
    users = (
        db.query(AppUser)
        .order_by(AppUser.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    roles_map = _roles_map(db, [u.id for u in users])
    return ok(
        {
            "items": [_serialize_user(u, roles_map.get(u.id, [])) for u in users],
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@router.post("/users")
def create_user(
    body: UserCreateIn,
    admin: CurrentUser = Depends(_ADMIN),
    db: Session = Depends(get_db),
) -> dict:
    username = body.username.strip()
    if not _USERNAME_RE.match(username):
        raise ApiError(
            422,
            "VALIDATION_FAILED",
            "用户名只能包含字母、数字、_ . -，长度 3~64",
            {"errors": [{"field": "username", "message": "格式不合法"}]},
        )
    policy_errors = password_policy_errors(body.password)
    if policy_errors:
        raise ApiError(
            422,
            "VALIDATION_FAILED",
            "密码不符合策略：" + "；".join(policy_errors),
            {"errors": [{"field": "password", "message": e} for e in policy_errors]},
        )
    exists = db.query(AppUser).filter(func.lower(AppUser.username) == username.lower()).first()
    if exists is not None:
        raise ApiError(409, "CONFLICT", f"用户名已存在：{username}")
    roles = _ensure_roles_exist(db, body.roles)

    user = AppUser(
        username=username,
        password_hash=hash_password(body.password),
        display_name=body.display_name,
        email=body.email,
        phone=body.phone,
        status="active",
        is_superuser=body.is_superuser,
    )
    db.add(user)
    db.flush()
    for role in roles:
        db.add(AppUserRole(user_id=user.id, role_id=role.id))
    db.commit()
    db.refresh(user)
    return ok(_serialize_user(user, sorted(r.code for r in roles)))


@router.put("/users/{username}")
def update_user(
    username: str,
    body: UserUpdateIn,
    admin: CurrentUser = Depends(_ADMIN),
    db: Session = Depends(get_db),
) -> dict:
    user = db.query(AppUser).filter(func.lower(AppUser.username) == username.lower()).first()
    if user is None:
        raise ApiError(404, "NOT_FOUND", f"用户不存在：{username}")

    if body.status is not None:
        if body.status not in ("active", "disabled"):
            raise ApiError(
                422,
                "VALIDATION_FAILED",
                "status 只能是 active 或 disabled",
                {"errors": [{"field": "status", "message": "非法取值"}]},
            )
        if user.username == admin.username and body.status == "disabled":
            raise ApiError(
                422,
                "VALIDATION_FAILED",
                "不能禁用当前登录账号",
                {"errors": [{"field": "status", "message": "不能禁用自己"}]},
            )
        user.status = body.status
    if body.display_name is not None:
        user.display_name = body.display_name
    if body.email is not None:
        user.email = body.email
    if body.phone is not None:
        user.phone = body.phone
    if body.is_superuser is not None:
        if user.username == admin.username and not body.is_superuser:
            raise ApiError(
                422,
                "VALIDATION_FAILED",
                "不能取消当前登录账号的超级管理员标记",
                {"errors": [{"field": "is_superuser", "message": "不能修改自己"}]},
            )
        user.is_superuser = body.is_superuser
    if body.password is not None:
        policy_errors = password_policy_errors(body.password)
        if policy_errors:
            raise ApiError(
                422,
                "VALIDATION_FAILED",
                "密码不符合策略：" + "；".join(policy_errors),
                {"errors": [{"field": "password", "message": e} for e in policy_errors]},
            )
        user.password_hash = hash_password(body.password)
    if body.roles is not None:
        roles = _ensure_roles_exist(db, body.roles)
        db.query(AppUserRole).filter(AppUserRole.user_id == user.id).delete()
        for role in roles:
            db.add(AppUserRole(user_id=user.id, role_id=role.id))
    user.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(user)
    roles_map = _roles_map(db, [user.id])
    return ok(_serialize_user(user, roles_map.get(user.id, [])))


@router.get("/roles")
def list_roles(_: CurrentUser = Depends(_ADMIN), db: Session = Depends(get_db)) -> dict:
    roles = db.query(AppRole).order_by(AppRole.id).all()
    perms = db.query(AppPermission).order_by(AppPermission.code).all()
    perm_codes = {p.id: p.code for p in perms}
    role_perms: dict[int, list[str]] = {r.id: [] for r in roles}
    for rp in db.query(AppRolePermission).all():
        code = perm_codes.get(rp.permission_id)
        if code:
            role_perms.setdefault(rp.role_id, []).append(code)
    return ok(
        {
            "items": [
                {
                    "code": r.code,
                    "name": r.name,
                    "description": r.description,
                    "is_builtin": r.is_builtin,
                    "permissions": sorted(role_perms.get(r.id, [])),
                }
                for r in roles
            ],
            "permissions": [
                {"code": p.code, "name": p.name, "domain": p.domain, "owner_ext": p.owner_ext}
                for p in perms
            ],
        }
    )


class RolePermissionsIn(BaseModel):
    permissions: list[str]


@router.put("/roles/{code}/permissions")
def update_role_permissions(
    code: str,
    body: RolePermissionsIn,
    request: Request,
    admin: CurrentUser = Depends(_ADMIN),
    db: Session = Depends(get_db),
) -> dict:
    role = db.query(AppRole).filter(AppRole.code == code).first()
    if role is None:
        raise ApiError(404, "NOT_FOUND", f"角色不存在：{code}")

    wanted = sorted(set(body.permissions))
    perms = db.query(AppPermission).filter(AppPermission.code.in_(wanted)).all() if wanted else []
    found = {p.code: p for p in perms}
    missing = [c for c in wanted if c not in found]
    if missing:
        raise ApiError(
            422,
            "VALIDATION_FAILED",
            "权限码不存在：" + ", ".join(missing),
            {"errors": [{"field": "permissions", "message": f"未知权限码 {c}"} for c in missing]},
        )

    perm_codes = {p.id: p.code for p in db.query(AppPermission).all()}
    before = sorted(
        perm_codes[rp.permission_id]
        for rp in db.query(AppRolePermission).filter(AppRolePermission.role_id == role.id).all()
        if rp.permission_id in perm_codes
    )
    db.query(AppRolePermission).filter(AppRolePermission.role_id == role.id).delete()
    for c in wanted:
        db.add(AppRolePermission(role_id=role.id, permission_id=found[c].id))
    role.updated_at = datetime.now(timezone.utc)
    write_audit(
        db,
        "perm.role_update",
        request=request,
        actor_id=admin.id,
        actor_name=admin.username,
        target_type="role",
        target_key=role.code,
        detail={"target": role.code, "before": before, "after": wanted},
    )
    db.commit()
    return ok({"code": role.code, "name": role.name, "permissions": wanted})
