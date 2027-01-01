"""用户侧仿真 App 广场、三卡片上传探包与生命周期流转 API。"""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field

from backend.audit import log_action
from backend.auth import get_current_user
from backend.database import db
from backend.domain_events import DomainError
from backend.models import UserInfo
from backend.request_utils import get_client_ip
from backend.user_app_policy_service import UserAppPolicyService
from backend.user_app_repository import MySQLUserAppRepository
from backend.user_app_service import UserAppService


def _invalidate_guac_cache(_runtime_kind: str) -> None:
    from backend.router import guac_service
    guac_service.invalidate_all_sessions()


router = APIRouter(prefix="/api/user-apps", tags=["user-apps"])
policy_service = UserAppPolicyService(db=db)
app_repo = MySQLUserAppRepository(db=db)
user_app_service = UserAppService(
    repo=app_repo,
    policy_service=policy_service,
    on_runtime_catalog_changed=_invalidate_guac_cache,
)


class UserAppDraftCreateRequest(BaseModel):
    business_category: Literal["simulation_resource", "simulation_app", "compute_tool"]
    runtime_kind: Literal["static_h5", "external_web", "win_exe", "linux_bin", "remote_instance"]
    integration_tier: Literal["tier1_launch", "tier2_sdk"] = "tier1_launch"
    name: str = Field(..., min_length=2, max_length=64)
    app_code: str = Field(default="", max_length=48)
    version: str = Field(default="1.0.0", max_length=64)
    visibility: Literal["private", "department", "public"] = "public"
    icon: str = Field(default="desktop", max_length=524288)
    summary: str = Field(default="", max_length=500)
    manual_md: str = Field(default="", max_length=20000)
    entry_file: str = Field(default="", max_length=500)
    entry_url: str = Field(default="", max_length=1000)
    staged_upload_token: Optional[str] = Field(default=None, max_length=64)
    form_config: dict[str, Any] = Field(default_factory=dict)


class UserAppDraftUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=64)
    version: Optional[str] = Field(default=None, max_length=64)
    visibility: Optional[Literal["private", "department", "public"]] = None
    integration_tier: Optional[Literal["tier1_launch", "tier2_sdk"]] = None
    summary: Optional[str] = Field(default=None, max_length=500)
    manual_md: Optional[str] = Field(default=None, max_length=20000)
    entry_file: Optional[str] = Field(default=None, max_length=500)
    entry_url: Optional[str] = Field(default=None, max_length=1000)
    staged_upload_token: Optional[str] = Field(default=None, max_length=64)
    form_config: Optional[dict[str, Any]] = None


class RevisionCreateRequest(BaseModel):
    version: str = Field(..., min_length=1, max_length=64)


@router.get("/plaza")
def list_plaza(
    business_category: Optional[str] = Query(default=None),
    runtime_kind: Optional[str] = Query(default=None),
    keyword: Optional[str] = Query(default=None),
    user: UserInfo = Depends(get_current_user),
):
    return {
        "items": user_app_service.list_plaza_apps(
            user_id=user.user_id,
            is_admin=user.is_admin,
            business_category=business_category,
            runtime_kind=runtime_kind,
            keyword=keyword,
        )
    }


@router.get("/mine")
def list_my_apps(user: UserInfo = Depends(get_current_user)):
    return {"items": app_repo.list_apps_by_owner(user.user_id)}


@router.get("/check-name")
def check_app_name(
    name: str = Query(..., min_length=1, max_length=64),
    business_category: str = Query(default="simulation_app"),
    exclude_app_id: Optional[int] = Query(default=None),
    user: UserInfo = Depends(get_current_user),
):
    _ = user
    return user_app_service.check_duplicate_name(name, business_category, exclude_app_id=exclude_app_id)


@router.post("/upload-inspect")
def upload_and_inspect(
    runtime_kind: str = Form(...),
    file: UploadFile = File(...),
    user: UserInfo = Depends(get_current_user),
):
    _ = user
    filename = Path(file.filename or "package.bin").name
    suffix = "".join(Path(filename).suffixes[-2:]) if filename.lower().endswith(".tar.gz") else Path(filename).suffix
    if not suffix or len(suffix) > 16:
        suffix = ".bin"
    token = uuid.uuid4().hex
    staged_path = user_app_service.staging_dir / f"{token}{suffix.lower()}"
    try:
        with open(staged_path, "wb") as dst:
            shutil.copyfileobj(file.file, dst)
        info = user_app_service.inspect_uploaded_package(staged_path, filename, runtime_kind)
    except DomainError as exc:
        staged_path.unlink(missing_ok=True)
        raise exc.to_http_exception() from exc
    except Exception as exc:
        staged_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail={"code": "upload_failed", "message": str(exc)}) from exc

    return {"staged_upload_token": token, **info}


@router.post("", status_code=201)
def create_app_draft(
    req: UserAppDraftCreateRequest,
    request: Request,
    user: UserInfo = Depends(get_current_user),
):
    try:
        result = user_app_service.create_draft(owner_user_id=user.user_id, payload=req.model_dump())
    except DomainError as exc:
        raise exc.to_http_exception() from exc
    log_action(
        user.user_id,
        user.username,
        "user_app_create_draft",
        "catalog_app",
        int(result["app"]["id"]),
        str(result["app"]["name"]),
        detail={"runtime_kind": req.runtime_kind, "business_category": req.business_category, "version": req.version},
        ip_address=get_client_ip(request),
    )
    return result


@router.put("/{app_id}")
def update_app_draft(
    app_id: int,
    req: UserAppDraftUpdateRequest,
    request: Request,
    user: UserInfo = Depends(get_current_user),
):
    try:
        result = user_app_service.update_draft(
            app_id,
            actor_id=user.user_id,
            is_admin=user.is_admin,
            payload=req.model_dump(exclude_unset=True),
        )
    except DomainError as exc:
        raise exc.to_http_exception() from exc
    log_action(
        user.user_id,
        user.username,
        "user_app_update_draft",
        "catalog_app",
        app_id,
        str(result["app"]["name"]),
        ip_address=get_client_ip(request),
    )
    return result


@router.post("/{app_id}/revisions", status_code=201)
def create_app_revision(
    app_id: int,
    req: RevisionCreateRequest,
    user: UserInfo = Depends(get_current_user),
):
    try:
        return user_app_service.create_revision(
            app_id, actor_id=user.user_id, is_admin=user.is_admin, new_version=req.version
        )
    except DomainError as exc:
        raise exc.to_http_exception() from exc


@router.post("/{app_id}/submit")
def submit_app_review(
    app_id: int,
    request: Request,
    user: UserInfo = Depends(get_current_user),
):
    try:
        result = user_app_service.submit_for_review(app_id, actor_id=user.user_id, is_admin=user.is_admin)
    except DomainError as exc:
        raise exc.to_http_exception() from exc
    log_action(
        user.user_id,
        user.username,
        "user_app_submit_review",
        "catalog_app",
        app_id,
        str(result["app"]["name"]),
        ip_address=get_client_ip(request),
    )
    return result


@router.post("/{app_id}/withdraw")
def withdraw_app_review(app_id: int, user: UserInfo = Depends(get_current_user)):
    try:
        return user_app_service.withdraw_review(app_id, actor_id=user.user_id, is_admin=user.is_admin)
    except DomainError as exc:
        raise exc.to_http_exception() from exc


@router.post("/{app_id}/unpublish")
def unpublish_my_app(app_id: int, request: Request, user: UserInfo = Depends(get_current_user)):
    try:
        result = user_app_service.author_unpublish(app_id, actor_id=user.user_id, is_admin=user.is_admin)
    except DomainError as exc:
        raise exc.to_http_exception() from exc
    log_action(
        user.user_id,
        user.username,
        "user_app_author_unpublish",
        "catalog_app",
        app_id,
        str(result["app"]["name"]),
        ip_address=get_client_ip(request),
    )
    return result


@router.post("/{app_id}/republish")
def republish_my_app(app_id: int, request: Request, user: UserInfo = Depends(get_current_user)):
    try:
        result = user_app_service.author_republish(app_id, actor_id=user.user_id, is_admin=user.is_admin)
    except DomainError as exc:
        raise exc.to_http_exception() from exc
    log_action(
        user.user_id,
        user.username,
        "user_app_author_republish",
        "catalog_app",
        app_id,
        str(result["app"]["name"]),
        ip_address=get_client_ip(request),
    )
    return result


@router.delete("/{app_id}")
def delete_or_archive_app(app_id: int, request: Request, user: UserInfo = Depends(get_current_user)):
    try:
        result = user_app_service.archive_app(app_id, actor_id=user.user_id, is_admin=user.is_admin)
    except DomainError as exc:
        raise exc.to_http_exception() from exc
    log_action(
        user.user_id,
        user.username,
        "user_app_archive",
        "catalog_app",
        app_id,
        str(result["app"]["name"]),
        ip_address=get_client_ip(request),
    )
    return result


@router.get("/{app_id}/versions")
def get_app_versions(app_id: int, user: UserInfo = Depends(get_current_user)):
    app_row = app_repo.get_app(app_id)
    if not app_row:
        raise HTTPException(status_code=404, detail={"code": "app_not_found", "message": "应用不存在"})
    if not user.is_admin and int(app_row.get("owner_user_id") or 0) != user.user_id:
        raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "无权查看版本历史"})
    return {"items": app_repo.list_app_versions(app_id)}
