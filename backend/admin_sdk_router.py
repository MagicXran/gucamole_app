"""管理员平台版本时间线与 SDK 资产发布 API。"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.audit import log_action
from backend.auth import require_admin
from backend.database import db
from backend.models import UserInfo
from backend.request_utils import get_client_ip
from backend.sdk_center_service import SdkCenterService, SdkCenterServiceError


class PlatformVersionCreateRequest(BaseModel):
    version: str = Field(..., min_length=1, max_length=100)
    release_notes: str = Field(default="", max_length=10000)
    change_tags: list[str] = Field(default_factory=list)
    is_current_platform: bool = False
    released_at: Optional[str] = Field(default=None, max_length=32)


class PlatformVersionUpdateRequest(BaseModel):
    release_notes: Optional[str] = Field(default=None, max_length=10000)
    change_tags: Optional[list[str]] = None
    is_current_platform: Optional[bool] = None
    released_at: Optional[str] = Field(default=None, max_length=32)
    is_active: Optional[bool] = None


class SdkAssetCreateRequest(BaseModel):
    asset_kind: str = Field(default="archive", min_length=1, max_length=50)
    display_name: str = Field(..., min_length=1, max_length=255)
    download_url: str = Field(..., min_length=1, max_length=1000)
    size_bytes: Optional[int] = Field(default=None, ge=0)


router = APIRouter(prefix="/api/admin/sdk", tags=["admin-sdk"])
service = SdkCenterService(db=db)


def _translate(exc: SdkCenterServiceError):
    raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


@router.get("/timeline")
def list_admin_platform_timeline(admin: UserInfo = Depends(require_admin)):
    _ = admin
    return service.list_platform_timeline(include_inactive=True)


@router.post("/timeline", status_code=201)
def create_admin_platform_version(
    req: PlatformVersionCreateRequest,
    request: Request,
    admin: UserInfo = Depends(require_admin),
):
    try:
        created = service.create_platform_version(
            version=req.version,
            release_notes=req.release_notes,
            change_tags=req.change_tags,
            is_current_platform=req.is_current_platform,
            released_at=req.released_at,
        )
    except SdkCenterServiceError as exc:
        _translate(exc)
    log_action(
        admin.user_id,
        admin.username,
        "admin_create_platform_version",
        "sdk_version",
        created["id"],
        created["version"],
        detail={"change_tags": created["change_tags"], "is_current_platform": created["is_current_platform"]},
        ip_address=get_client_ip(request),
    )
    return created


@router.put("/timeline/{version_id}")
def update_admin_platform_version(
    version_id: int,
    req: PlatformVersionUpdateRequest,
    request: Request,
    admin: UserInfo = Depends(require_admin),
):
    try:
        updated = service.update_platform_version(
            version_id,
            release_notes=req.release_notes,
            change_tags=req.change_tags,
            is_current_platform=req.is_current_platform,
            released_at=req.released_at,
            is_active=req.is_active,
        )
    except SdkCenterServiceError as exc:
        _translate(exc)
    log_action(
        admin.user_id,
        admin.username,
        "admin_update_platform_version",
        "sdk_version",
        version_id,
        updated["version"],
        ip_address=get_client_ip(request),
    )
    return updated


@router.post("/timeline/{version_id}/assets", status_code=201)
def create_admin_sdk_asset(
    version_id: int,
    req: SdkAssetCreateRequest,
    request: Request,
    admin: UserInfo = Depends(require_admin),
):
    try:
        asset = service.add_version_asset(
            version_id,
            asset_kind=req.asset_kind,
            display_name=req.display_name,
            download_url=req.download_url,
            size_bytes=req.size_bytes,
        )
    except SdkCenterServiceError as exc:
        _translate(exc)
    log_action(
        admin.user_id,
        admin.username,
        "admin_add_sdk_asset",
        "sdk_asset",
        asset["id"],
        asset["display_name"],
        ip_address=get_client_ip(request),
    )
    return asset
