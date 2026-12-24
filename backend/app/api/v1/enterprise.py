"""企业增强网关（B-EN-01 ~ B-EN-04）：核心只做权限校验与委托，实现体在 enterprise 扩展。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field

from app.core.deps import CurrentUser, get_current_user, require_permission
from app.core.errors import ApiError
from app.core.response import ok
from app.extension.loader import manager

router = APIRouter(prefix="/enterprise", tags=["enterprise"])

_ADMIN = require_permission("datahub:enterprise:admin")


def _service() -> Any:
    rec = manager.records.get("enterprise")
    if rec is None or rec.status != "enabled" or not rec.loaded:
        raise ApiError(
            403,
            "EXTENSION_DISABLED",
            "扩展 enterprise 未启用",
            {"ext_key": "enterprise"},
        )
    router_mod = rec.modules.get("router")
    service = getattr(router_mod, "service", None) if router_mod is not None else None
    if service is None:
        raise ApiError(503, "DEPENDENCY_UNAVAILABLE", "enterprise 未提供企业增强服务实现")
    return service


class WorkspaceCreateIn(BaseModel):
    code: str
    name: str
    description: str = ""
    owner_id: int | None = None


class WorkspaceUpdateIn(BaseModel):
    name: str | None = None
    description: str | None = None
    status: str | None = None


class MemberIn(BaseModel):
    username: str | None = None
    user_id: int | None = None
    role: str = "member"


class ResourceAssignIn(BaseModel):
    resource_type: str
    resource_key: str


class ProviderCreateIn(BaseModel):
    name: str
    provider_type: str
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)
    secret: dict[str, Any] = Field(default_factory=dict)
    mapping: dict[str, Any] = Field(default_factory=dict)


class ProviderUpdateIn(BaseModel):
    enabled: bool | None = None
    config: dict[str, Any] | None = None
    secret: dict[str, Any] | None = None
    mapping: dict[str, Any] | None = None


class MfaCodeIn(BaseModel):
    code: str


class MfaVerifyIn(BaseModel):
    challenge_id: str
    code: str


class LdapLoginIn(BaseModel):
    provider: str
    username: str
    password: str


class ApprovalCreateIn(BaseModel):
    resource_type: str
    resource_key: str
    reason: str = ""


class ReviewIn(BaseModel):
    comment: str = ""


class PolicyIn(BaseModel):
    metric: bool = False
    dashboard: bool = False


class RetentionIn(BaseModel):
    retention_days: int


class QuotaIn(BaseModel):
    max_sync_jobs: int | None = None
    max_metrics: int | None = None
    max_dashboards: int | None = None
    monthly_query_limit: int | None = None
    storage_mb_limit: int | None = None


@router.get("/workspaces")
def list_workspaces(user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(_service().list_workspaces(user))


@router.post("/workspaces")
def create_workspace(payload: WorkspaceCreateIn, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().create_workspace(user, payload.model_dump()))


@router.put("/workspaces/{code}")
def update_workspace(code: str, payload: WorkspaceUpdateIn, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().update_workspace(user, code, payload.model_dump(exclude_unset=True)))


@router.get("/workspaces/{code}/members")
def list_members(code: str, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().list_members(user, code))


@router.post("/workspaces/{code}/members")
def add_member(code: str, payload: MemberIn, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().add_member(user, code, payload.model_dump()))


@router.delete("/workspaces/{code}/members/{user_id}")
def remove_member(code: str, user_id: int, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().remove_member(user, code, user_id))


@router.get("/workspaces/{code}/resources")
def list_resources(
    code: str,
    resource_type: str | None = None,
    user: CurrentUser = Depends(_ADMIN),
) -> dict:
    return ok(_service().list_workspace_resources(user, code, resource_type))


@router.post("/workspaces/{code}/resources")
def assign_resource(code: str, payload: ResourceAssignIn, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().assign_resource_to_workspace(user, code, payload.model_dump()))


@router.delete("/workspaces/{code}/resources/{resource_type}/{resource_key}")
def unassign_resource(
    code: str, resource_type: str, resource_key: str, user: CurrentUser = Depends(_ADMIN)
) -> dict:
    return ok(_service().unassign_resource(user, code, resource_type, resource_key))


@router.get("/workspaces/{code}/quota")
def get_workspace_quota(code: str, user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(_service().get_quota(user, code))


@router.put("/workspaces/{code}/quota")
def put_workspace_quota(
    code: str, payload: QuotaIn, user: CurrentUser = Depends(_ADMIN)
) -> dict:
    return ok(_service().put_quota(user, code, payload.model_dump(exclude_unset=True)))


@router.get("/workspaces/{code}/audit-logs")
def list_workspace_audit_logs(
    code: str,
    action: str | None = None,
    target_type: str | None = None,
    actor: str | None = None,
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    return ok(
        _service().list_workspace_audit(
            user,
            code,
            {
                "action": action,
                "target_type": target_type,
                "actor": actor,
                "from": from_,
                "to": to,
                "page": page,
                "page_size": page_size,
            },
        )
    )


@router.get("/sso/providers")
def list_providers(user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().list_providers(user))


@router.post("/sso/providers")
def create_provider(payload: ProviderCreateIn, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().create_provider(user, payload.model_dump()))


@router.put("/sso/providers/{provider_id}")
def update_provider(provider_id: int, payload: ProviderUpdateIn, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().update_provider(user, provider_id, payload.model_dump(exclude_unset=True)))


@router.delete("/sso/providers/{provider_id}")
def delete_provider(provider_id: int, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().delete_provider(user, provider_id))


@router.get("/sso/providers/public")
def public_providers() -> dict:
    return ok(_service().public_providers())


@router.get("/sso/oidc/{name}/login")
def oidc_login(name: str, redirect_uri: str | None = None) -> dict:
    return ok(_service().oidc_login(name, {"redirect_uri": redirect_uri} if redirect_uri else {}))


@router.get("/sso/oidc/{name}/callback")
def oidc_callback(name: str, code: str = Query(...), state: str = Query(...)) -> dict:
    return ok(_service().oidc_callback(name, code, state))


@router.post("/sso/ldap/login")
def ldap_login(payload: LdapLoginIn) -> dict:
    return ok(_service().ldap_login(payload.model_dump()))


@router.get("/mfa/status")
def mfa_status(user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(_service().mfa_status(user))


@router.post("/mfa/setup")
def mfa_setup(user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(_service().mfa_setup(user))


@router.post("/mfa/enable")
def mfa_enable(payload: MfaCodeIn, user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(_service().mfa_enable(user, payload.code))


@router.post("/mfa/disable")
def mfa_disable(payload: MfaCodeIn, user: CurrentUser = Depends(get_current_user)) -> dict:
    return ok(_service().mfa_disable(user, payload.code))


@router.post("/mfa/verify")
def mfa_verify(payload: MfaVerifyIn) -> dict:
    return ok(_service().verify_mfa(payload.model_dump()))


@router.get("/approvals")
def list_approvals(
    status: str | None = None,
    resource_type: str | None = None,
    page: int = 1,
    page_size: int = 20,
    user: CurrentUser = Depends(_ADMIN),
) -> dict:
    return ok(
        _service().list_approvals(
            user, status=status, resource_type=resource_type, page=page, page_size=page_size
        )
    )


@router.post("/approvals")
def create_approval(payload: ApprovalCreateIn, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().create_approval(user, payload.model_dump()))


@router.post("/approvals/{approval_id}/approve")
def approve_approval(approval_id: int, payload: ReviewIn, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().approve_approval(user, approval_id, payload.comment))


@router.post("/approvals/{approval_id}/reject")
def reject_approval(approval_id: int, payload: ReviewIn, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().reject_approval(user, approval_id, payload.comment))


@router.get("/approval-policy")
def get_approval_policy(user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().get_approval_policy(user))


@router.put("/approval-policy")
def set_approval_policy(payload: PolicyIn, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().set_approval_policy(user, payload.model_dump()))


@router.get("/audit/export")
def export_audit(
    format: str = "csv",
    action: str | None = None,
    target_type: str | None = None,
    target_key: str | None = None,
    actor: str | None = None,
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    user: CurrentUser = Depends(_ADMIN),
):
    data = _service().export_audit(
        user,
        {"action": action, "target_type": target_type, "target_key": target_key, "actor": actor, "from": from_, "to": to},
        format,
    )
    if data["format"] == "csv":
        return Response(
            content="\ufeff" + data["content"],
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{data["filename"]}"'},
        )
    return ok(data)


@router.get("/audit/retention")
def get_retention(user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().get_retention(user))


@router.put("/audit/retention")
def set_retention(payload: RetentionIn, user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().set_retention(user, payload.retention_days))


@router.post("/audit/purge")
def purge_audit(user: CurrentUser = Depends(_ADMIN)) -> dict:
    return ok(_service().purge_audit(user))


@router.get("/audit/timeline")
def audit_timeline(
    target_type: str | None = None,
    target_key: str | None = None,
    actor: str | None = None,
    action: str | None = None,
    workspace: str | None = None,
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    limit: int = 200,
    user: CurrentUser = Depends(_ADMIN),
) -> dict:
    return ok(
        _service().audit_timeline(
            user,
            {"action": action, "target_type": target_type, "target_key": target_key, "actor": actor, "workspace": workspace, "from": from_, "to": to},
            limit,
        )
    )
