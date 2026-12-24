"""认证：登录 / 登出 / 当前用户 / 改密（契约见 06 篇第 3 节）。"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.core import enterprise as enterprise_hooks
from app.core.audit import write_audit
from app.core.deps import CurrentUser, get_current_user, get_db
from app.core.errors import ApiError
from app.core.net import client_ip
from app.core.response import ok
from app.core.security import (
    create_access_token,
    hash_password,
    password_policy_errors,
    verify_password,
)
from app.models.rbac import AppSetting, AppUser, LoginAttempt

router = APIRouter(prefix="/auth", tags=["auth"])


def _aware(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class PasswordIn(BaseModel):
    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class ProfileIn(BaseModel):
    display_name: str = Field(default="", max_length=64)
    email: str = Field(default="", max_length=128)
    phone: str = Field(default="", max_length=32)


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^[0-9+\-\s()]{3,32}$")


def _profile_payload(user: CurrentUser, db: Session) -> dict:
    """当前登录用户的资料视图（含联系方式，不含密码等敏感字段）。"""
    row = db.get(AppUser, user.id)
    scopes: dict[str, list[str]] = {}
    try:
        from sqlalchemy import text

        rows = db.execute(
            text("SELECT dimension_key, allowed_values FROM user_dimension_scope WHERE user_id = :uid"),
            {"uid": user.id},
        ).all()
        for dim, values in rows:
            scopes[str(dim)] = [str(v) for v in (values or [])]
    except Exception:  # noqa: BLE001 - 未启用 governance 时表不存在
        scopes = {}
    return {
        "username": user.username,
        "display_name": row.display_name if row is not None else user.display_name,
        "email": row.email if row is not None else "",
        "phone": row.phone if row is not None else "",
        "roles": user.roles,
        "permissions": sorted(user.permissions),
        "scopes": scopes,
    }


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)) -> dict:
    username = body.username.strip()
    username_key = username.lower()
    ip = client_ip(request)
    now = datetime.now(timezone.utc)
    lock_minutes = max(int(settings.LOGIN_LOCK_MINUTES), 1)
    max_failures = max(int(settings.LOGIN_MAX_FAILURES), 1)

    # 顺带清理一天前的登录尝试记录，避免表无限增长
    db.query(LoginAttempt).filter(
        LoginAttempt.attempted_at < now - timedelta(days=1)
    ).delete(synchronize_session=False)

    window_start = now - timedelta(minutes=lock_minutes)
    fail_query = db.query(func.count(LoginAttempt.id)).filter(
        func.lower(LoginAttempt.username) == username_key,
        LoginAttempt.success.is_(False),
        LoginAttempt.attempted_at >= window_start,
    )
    failures = int(fail_query.scalar() or 0)
    if failures >= max_failures:
        latest = (
            db.query(func.max(LoginAttempt.attempted_at))
            .filter(
                func.lower(LoginAttempt.username) == username_key,
                LoginAttempt.success.is_(False),
                LoginAttempt.attempted_at >= window_start,
            )
            .scalar()
        )
        locked_until = _aware(latest) + timedelta(minutes=lock_minutes)
        if locked_until > now:
            retry_after = max(int((locked_until - now).total_seconds()), 1)
            write_audit(
                db,
                "auth.login_locked",
                request=request,
                actor_id=None,
                actor_name=username,
                target_type="user",
                target_key=username,
                detail={
                    "username": username,
                    "ip": ip,
                    "failures": failures,
                    "locked_until": locked_until.astimezone(ZoneInfo(settings.TZ)).isoformat(),
                },
            )
            db.commit()
            raise ApiError(
                423,
                "ACCOUNT_LOCKED",
                f"登录失败次数过多，账号已锁定，请 {max(retry_after // 60, 1)} 分钟后重试",
                {
                    "locked_until": locked_until.astimezone(ZoneInfo(settings.TZ)).isoformat(),
                    "retry_after_seconds": retry_after,
                },
            )

    user = db.query(AppUser).filter(func.lower(AppUser.username) == username_key).first()
    if user is None or not verify_password(body.password, user.password_hash):
        db.add(
            LoginAttempt(
                username=username_key,
                ip=ip,
                success=False,
                attempted_at=now,
            )
        )
        write_audit(
            db,
            "auth.login_failed",
            request=request,
            actor_id=user.id if user else None,
            actor_name=user.username if user else username,
            target_type="user",
            target_key=username,
            detail={"username": username, "reason": "bad_credentials", "ip": ip},
        )
        db.commit()
        raise ApiError(401, "UNAUTHORIZED", "用户名或密码错误")
    if user.status != "active":
        write_audit(
            db,
            "auth.login_failed",
            request=request,
            actor_id=user.id,
            actor_name=user.username,
            target_type="user",
            target_key=user.username,
            detail={"username": user.username, "reason": "disabled", "ip": ip},
        )
        db.commit()
        raise ApiError(401, "UNAUTHORIZED", "账号已禁用")

    mfa = enterprise_hooks.mfa_challenge(user)
    if mfa and mfa.get("mfa_required"):
        db.query(LoginAttempt).filter(
            func.lower(LoginAttempt.username) == username_key
        ).delete(synchronize_session=False)
        db.add(LoginAttempt(username=username_key, ip=ip, success=True, attempted_at=now))
        db.commit()
        return ok(mfa)

    token, expires_in = create_access_token(user.id, user.username, user.is_superuser)
    user.last_login_at = now
    # 登录成功：清空该账号失败计数并记录一条成功尝试
    db.query(LoginAttempt).filter(
        func.lower(LoginAttempt.username) == username_key
    ).delete(synchronize_session=False)
    db.add(LoginAttempt(username=username_key, ip=ip, success=True, attempted_at=now))
    write_audit(
        db,
        "auth.login",
        request=request,
        actor_id=user.id,
        actor_name=user.username,
        target_type="user",
        target_key=user.username,
        detail={"username": user.username, "ip": ip},
    )
    db.commit()
    return ok(
        {
            "access_token": token,
            "token_type": "bearer",
            "expires_in": expires_in,
            "user": {
                "username": user.username,
                "display_name": user.display_name,
                "is_superuser": user.is_superuser,
            },
        }
    )


@router.post("/logout")
def logout(request: Request, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    key = f"jwt:blacklist:{user.jti}"
    if db.query(AppSetting).filter(AppSetting.key == key).first() is None:
        db.add(
            AppSetting(
                key=key,
                value_json={"username": user.username, "exp": user.token_exp},
                remark="jwt jti blacklist",
                updated_by=user.id,
            )
        )
        db.commit()
    return ok(None)


@router.get("/me")
def me(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return ok(_profile_payload(user, db))


@router.put("/profile")
def update_profile(
    body: ProfileIn,
    request: Request,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """当前登录用户修改自己的账号资料（显示名 / 邮箱 / 手机号）。"""
    row = db.get(AppUser, user.id)
    if row is None:
        raise ApiError(401, "UNAUTHORIZED", "账号不存在")
    display_name = body.display_name.strip()
    email = body.email.strip()
    phone = body.phone.strip()
    if email and not _EMAIL_RE.match(email):
        raise ApiError(
            422,
            "VALIDATION_FAILED",
            "邮箱格式不正确",
            {"errors": [{"field": "email", "message": "邮箱格式不正确"}]},
        )
    if phone and not _PHONE_RE.match(phone):
        raise ApiError(
            422,
            "VALIDATION_FAILED",
            "手机号格式不正确",
            {"errors": [{"field": "phone", "message": "手机号格式不正确"}]},
        )
    row.display_name = display_name
    row.email = email
    row.phone = phone
    row.updated_at = datetime.now(timezone.utc)
    write_audit(
        db,
        "auth.profile_updated",
        request=request,
        actor_id=user.id,
        actor_name=user.username,
        target_type="user",
        target_key=user.username,
        detail={"display_name": display_name, "email": email, "phone": phone},
    )
    db.commit()
    return ok(_profile_payload(user, db))


@router.post("/password")
def change_password(
    body: PasswordIn,
    request: Request,
    user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    row = db.get(AppUser, user.id)
    if row is None:
        raise ApiError(401, "UNAUTHORIZED", "账号不存在")
    if not verify_password(body.old_password, row.password_hash):
        raise ApiError(
            422,
            "VALIDATION_FAILED",
            "原密码不正确",
            {"errors": [{"field": "old_password", "message": "原密码不正确"}]},
        )
    policy_errors = password_policy_errors(body.new_password)
    if policy_errors:
        raise ApiError(
            422,
            "VALIDATION_FAILED",
            "新密码不符合策略：" + "；".join(policy_errors),
            {"errors": [{"field": "new_password", "message": e} for e in policy_errors]},
        )
    row.password_hash = hash_password(body.new_password)
    row.updated_at = datetime.now(timezone.utc)
    write_audit(
        db,
        "auth.password_changed",
        request=request,
        actor_id=user.id,
        actor_name=user.username,
        target_type="user",
        target_key=user.username,
        detail={},
    )
    db.commit()
    return ok(None)
