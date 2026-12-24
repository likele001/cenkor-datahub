"""依赖注入：DB 会话、当前用户（JWT）、权限码校验（权限实时读库，不缓存）。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterator

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.core.security import decode_access_token
from app.db import SessionLocal
from app.models.rbac import AppSetting, AppUser

_bearer = HTTPBearer(auto_error=False)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@dataclass
class CurrentUser:
    id: int
    username: str
    display_name: str
    is_superuser: bool
    roles: list[str]
    permissions: set[str]
    jti: str
    token_exp: int


def load_user_roles_permissions(db: Session, user_id: int, is_superuser: bool) -> tuple[list[str], set[str]]:
    roles = db.execute(
        text(
            "SELECT r.code FROM app_role r JOIN app_user_role ur ON ur.role_id = r.id "
            "WHERE ur.user_id = :uid ORDER BY r.code"
        ),
        {"uid": user_id},
    ).scalars().all()
    if is_superuser:
        perms = db.execute(text("SELECT code FROM app_permission ORDER BY code")).scalars().all()
    else:
        perms = db.execute(
            text(
                "SELECT DISTINCT p.code FROM app_permission p "
                "JOIN app_role_permission rp ON rp.permission_id = p.id "
                "JOIN app_user_role ur ON ur.role_id = rp.role_id "
                "WHERE ur.user_id = :uid ORDER BY p.code"
            ),
            {"uid": user_id},
        ).scalars().all()
    return list(roles), set(perms)


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> CurrentUser:
    if credentials is None or not credentials.credentials:
        raise ApiError(401, "UNAUTHORIZED", "未登录或缺少 Token")
    try:
        payload = decode_access_token(credentials.credentials)
    except jwt.ExpiredSignatureError:
        raise ApiError(401, "UNAUTHORIZED", "登录已过期，请重新登录")
    except jwt.PyJWTError:
        raise ApiError(401, "UNAUTHORIZED", "Token 无效")

    jti = str(payload.get("jti", ""))
    blacklisted = db.query(AppSetting).filter(AppSetting.key == f"jwt:blacklist:{jti}").first()
    if blacklisted is not None:
        raise ApiError(401, "UNAUTHORIZED", "Token 已失效，请重新登录")

    try:
        user_id = int(payload["sub"])
    except (KeyError, TypeError, ValueError):
        raise ApiError(401, "UNAUTHORIZED", "Token 无效")

    user = db.get(AppUser, user_id)
    if user is None or user.status != "active":
        raise ApiError(401, "UNAUTHORIZED", "账号不存在或已禁用")

    roles, permissions = load_user_roles_permissions(db, user.id, user.is_superuser)
    current = CurrentUser(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        is_superuser=user.is_superuser,
        roles=roles,
        permissions=permissions,
        jti=jti,
        token_exp=int(payload.get("exp", 0)),
    )
    request.state.current_user = current
    return current


def require_permission(code: str) -> Callable[..., CurrentUser]:
    def checker(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not user.is_superuser and code not in user.permissions:
            raise ApiError(403, "FORBIDDEN", f"缺少权限：{code}", {"permission": code})
        return user

    return checker
