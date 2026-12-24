"""创建或重置首个管理员（不写死默认密码）。

用法：
    python scripts/create_admin.py --username admin            # 交互输入密码
    python scripts/create_admin.py --username admin --password '...'
"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import func  # noqa: E402

from app.core.security import hash_password, password_policy_errors  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models.rbac import AppRole, AppUser, AppUserRole  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="创建或重置 DataHub 管理员账号")
    parser.add_argument("--username", default="admin")
    parser.add_argument("--password", default=None, help="不传则交互输入")
    parser.add_argument("--display-name", default="管理员")
    args = parser.parse_args()

    password = args.password
    if password is None:
        password = getpass.getpass("管理员密码：")
        confirm = getpass.getpass("再次输入密码：")
        if password != confirm:
            print("两次输入的密码不一致")
            return 1

    errors = password_policy_errors(password)
    if errors:
        print("密码不符合策略：" + "；".join(errors))
        return 1

    username = args.username.strip()
    if not username:
        print("用户名不能为空")
        return 1

    db = SessionLocal()
    try:
        admin_role = db.query(AppRole).filter(AppRole.code == "admin").first()
        if admin_role is None:
            print("未找到内置 admin 角色，请先执行 alembic upgrade head")
            return 1
        user = db.query(AppUser).filter(func.lower(AppUser.username) == username.lower()).first()
        if user is None:
            user = AppUser(
                username=username,
                password_hash=hash_password(password),
                display_name=args.display_name,
                status="active",
                is_superuser=True,
            )
            db.add(user)
            db.flush()
            db.add(AppUserRole(user_id=user.id, role_id=admin_role.id))
            db.commit()
            print(f"已创建管理员 {username}")
        else:
            user.password_hash = hash_password(password)
            user.is_superuser = True
            user.status = "active"
            if not user.display_name:
                user.display_name = args.display_name
            has_role = (
                db.query(AppUserRole)
                .filter(AppUserRole.user_id == user.id, AppUserRole.role_id == admin_role.id)
                .first()
            )
            if has_role is None:
                db.add(AppUserRole(user_id=user.id, role_id=admin_role.id))
            db.commit()
            print(f"已重置管理员 {username} 的密码")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
