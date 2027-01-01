"""管理员仿真 App 全局防重与版本共存策略 API。"""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from backend.audit import log_action
from backend.auth import require_admin
from backend.database import db
from backend.domain_events import PolicyCatalogMutatedEvent, domain_event_bus
from backend.models import UserInfo
from backend.request_utils import get_client_ip
from backend.user_app_policy_service import UserAppPolicyService


class UserAppPolicyUpdateRequest(BaseModel):
    disallow_duplicate_name: bool = True
    duplicate_name_scope: Literal["global", "category"] = "global"
    disallow_duplicate_artifact: bool = True
    version_coexistence_mode: Literal["single_replace", "strict_overwrite", "multi_active"] = "single_replace"
    auto_purge_superseded_packages: bool = True
    private_h5_auto_publish: bool = False


class UserAppPolicyResponse(UserAppPolicyUpdateRequest):
    updated_by: Optional[str] = None
    updated_at: Optional[str] = None


router = APIRouter(prefix="/api/admin/app-policies", tags=["admin-app-policies"])
policy_service = UserAppPolicyService(db=db)


@router.get("", response_model=UserAppPolicyResponse)
def get_user_app_policies(admin: UserInfo = Depends(require_admin)):
    _ = admin
    return policy_service.get_policies()


@router.put("", response_model=UserAppPolicyResponse)
def update_user_app_policies(
    req: UserAppPolicyUpdateRequest,
    request: Request,
    admin: UserInfo = Depends(require_admin),
):
    try:
        saved = policy_service.update_policies(req.model_dump(), updated_by=admin.username)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    client_ip = get_client_ip(request)
    log_action(
        admin.user_id,
        admin.username,
        "admin_update_user_app_policies",
        "setting",
        None,
        "user_app_policies",
        detail={
            "disallow_duplicate_name": saved["disallow_duplicate_name"],
            "duplicate_name_scope": saved["duplicate_name_scope"],
            "disallow_duplicate_artifact": saved["disallow_duplicate_artifact"],
            "version_coexistence_mode": saved["version_coexistence_mode"],
            "auto_purge_superseded_packages": saved["auto_purge_superseded_packages"],
            "private_h5_auto_publish": saved["private_h5_auto_publish"],
        },
        ip_address=client_ip,
    )
    domain_event_bus.publish(
        PolicyCatalogMutatedEvent(
            policy_type="user_app_policies",
            policy_id=0,
            policy_key="user_app_policies",
            action="updated",
            actor_id=admin.user_id,
            actor_username=admin.username,
            detail=saved,
            ip_address=client_ip,
        )
    )
    return saved
