"""管理员仿真 App 审核队列、Diff 对比、通过/驳回与强制下架 API。"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from backend.audit import log_action
from backend.auth import require_admin
from backend.domain_events import DomainError
from backend.models import UserInfo
from backend.request_utils import get_client_ip
from backend.user_app_router import app_repo, user_app_service


class AdminApproveRequest(BaseModel):
    publish_immediately: bool = True


class AdminRejectRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=1000)


class AdminForceUnpublishRequest(BaseModel):
    reason: str = Field(default="管理员强制下架", max_length=500)
    terminate_active_tasks: bool = False


router = APIRouter(prefix="/api/admin/user-apps", tags=["admin-user-apps"])


@router.get("")
def list_admin_user_apps(
    status: Optional[str] = Query(default=None),
    admin: UserInfo = Depends(require_admin),
):
    _ = admin
    return {"items": app_repo.list_apps_for_admin(status_filter=status)}


@router.get("/{app_id}/diff")
def get_admin_app_diff(app_id: int, admin: UserInfo = Depends(require_admin)):
    _ = admin
    try:
        return user_app_service.compute_version_diff(app_id)
    except DomainError as exc:
        raise exc.to_http_exception() from exc


@router.post("/{app_id}/approve")
def approve_user_app(
    app_id: int,
    req: AdminApproveRequest,
    request: Request,
    admin: UserInfo = Depends(require_admin),
):
    try:
        result = user_app_service.admin_approve(
            app_id,
            publish_immediately=req.publish_immediately,
            admin_user_id=admin.user_id,
        )
    except DomainError as exc:
        raise exc.to_http_exception() from exc
    if req.publish_immediately and result["app"].get("integration_tier") == "tier2_sdk":
        from backend.app_sdk_gateway_router import gateway_service

        issued_creds = gateway_service.ensure_credentials(app_id)
        if issued_creds is not None:
            result["sdk_credentials"] = issued_creds
    log_action(
        admin.user_id,
        admin.username,
        "admin_approve_user_app",
        "catalog_app",
        app_id,
        str(result["app"]["name"]),
        detail={"publish_immediately": req.publish_immediately, "coexistence_mode": result["coexistence_mode"]},
        ip_address=get_client_ip(request),
    )
    return result


@router.post("/{app_id}/reject")
def reject_user_app(
    app_id: int,
    req: AdminRejectRequest,
    request: Request,
    admin: UserInfo = Depends(require_admin),
):
    try:
        result = user_app_service.admin_reject(
            app_id,
            reason=req.reason,
            admin_user_id=admin.user_id,
        )
    except DomainError as exc:
        raise exc.to_http_exception() from exc
    log_action(
        admin.user_id,
        admin.username,
        "admin_reject_user_app",
        "catalog_app",
        app_id,
        str(result["app"]["name"]),
        detail={"reason": req.reason},
        ip_address=get_client_ip(request),
    )
    return result


@router.post("/{app_id}/force-unpublish")
def force_unpublish_user_app(
    app_id: int,
    req: AdminForceUnpublishRequest,
    request: Request,
    admin: UserInfo = Depends(require_admin),
):
    try:
        result = user_app_service.admin_force_unpublish(
            app_id,
            reason=req.reason,
            terminate_active_tasks=req.terminate_active_tasks,
            admin_user_id=admin.user_id,
        )
    except DomainError as exc:
        raise exc.to_http_exception() from exc
    log_action(
        admin.user_id,
        admin.username,
        "admin_force_unpublish_user_app",
        "catalog_app",
        app_id,
        str(result["app"]["name"]),
        detail={"reason": req.reason, "terminate_active_tasks": req.terminate_active_tasks, "cancelled_task_count": result["cancelled_task_count"]},
        ip_address=get_client_ip(request),
    )
    return result


@router.post("/purge-superseded")
def trigger_purge_superseded(admin: UserInfo = Depends(require_admin)):
    _ = admin
    return {"purged_count": user_app_service.purge_superseded_packages()}
