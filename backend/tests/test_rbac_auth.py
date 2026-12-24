"""RBAC 权限校验与未登录保护。"""
from __future__ import annotations

import pytest

from app.core.deps import CurrentUser, get_current_user, require_permission
from app.core.errors import ApiError


def _user(permissions: set[str], is_superuser: bool = False) -> CurrentUser:
    return CurrentUser(
        id=1,
        username="tester",
        display_name="Tester",
        is_superuser=is_superuser,
        roles=[],
        permissions=permissions,
        jti="jti",
        token_exp=0,
    )


def test_require_permission_allows_holder_and_superuser():
    checker = require_permission("datahub:source:write")
    assert checker(_user({"datahub:source:write"})).username == "tester"
    assert checker(_user(set(), is_superuser=True)).username == "tester"


def test_require_permission_denies_missing_permission():
    checker = require_permission("datahub:source:write")
    with pytest.raises(ApiError) as exc:
        checker(_user({"datahub:source:read"}))
    assert exc.value.http_status == 403
    assert exc.value.data()["permission"] == "datahub:source:write"


def test_get_current_user_requires_token():
    class _Request:
        pass

    with pytest.raises(ApiError) as exc:
        get_current_user(_Request(), None, None)  # type: ignore[arg-type]
    assert exc.value.http_status == 401
