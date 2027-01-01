"""用户侧仿真 App 广场、三卡片上传探包与生命周期流转 API。"""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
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


@router.get("/{app_id}/credentials")
def get_app_credentials(app_id: int, user: UserInfo = Depends(get_current_user)):
    app_row = app_repo.get_app(app_id)
    if not app_row:
        raise HTTPException(status_code=404, detail={"code": "app_not_found", "message": "应用不存在"})
    if not user.is_admin and int(app_row.get("owner_user_id") or 0) != user.user_id:
        raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "仅作者或管理员可查看 SDK 凭证"})
    from backend.app_sdk_gateway_router import gateway_service

    return gateway_service.get_credential_status(app_id)


@router.post("/{app_id}/credentials/rotate")
def rotate_app_credentials(app_id: int, request: Request, user: UserInfo = Depends(get_current_user)):
    app_row = app_repo.get_app(app_id)
    if not app_row:
        raise HTTPException(status_code=404, detail={"code": "app_not_found", "message": "应用不存在"})
    if not user.is_admin and int(app_row.get("owner_user_id") or 0) != user.user_id:
        raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "仅作者或管理员可重置 SDK 凭证"})
    if str(app_row.get("integration_tier") or "") != "tier2_sdk":
        raise HTTPException(status_code=400, detail={"code": "not_tier2_sdk", "message": "仅 L2 SDK 应用支持签发凭证"})
    from backend.app_sdk_gateway_router import gateway_service

    creds = gateway_service.rotate_credentials(app_id)
    log_action(
        user.user_id,
        user.username,
        "user_app_rotate_credentials",
        "catalog_app",
        app_id,
        str(app_row["name"]),
        ip_address=get_client_ip(request),
    )
    return creds


@router.get("/{app_id}/versions/{version_id}/package")
def download_app_version_package(app_id: int, version_id: int, user: UserInfo = Depends(get_current_user)):
    app_row = app_repo.get_app(app_id)
    if not app_row:
        raise HTTPException(status_code=404, detail={"code": "app_not_found", "message": "应用不存在"})
    if not user.is_admin and int(app_row.get("owner_user_id") or 0) != user.user_id:
        raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "仅作者或管理员可下载安装包"})
    ver = app_repo.get_version(version_id)
    if not ver or int(ver.get("app_id") or 0) != app_id or not ver.get("package_rel_path"):
        raise HTTPException(status_code=404, detail={"code": "package_not_found", "message": "安装包不存在"})
    root = user_app_service._packages_root
    pkg_dir = (root / str(ver["package_rel_path"])).resolve()
    if not str(pkg_dir).startswith(str(root) + "/") and not str(pkg_dir).startswith(str(root) + "\\"):
        raise HTTPException(status_code=400, detail={"code": "invalid_path", "message": "包路径非法"})
    entry_name = Path(str(ver.get("entry_file") or "")).name
    target = (pkg_dir / entry_name).resolve() if entry_name else None
    if not target or not target.is_file():
        raise HTTPException(status_code=404, detail={"code": "entry_not_found", "message": "入口文件不存在"})
    return FileResponse(path=str(target), filename=target.name)


@router.post("/{app_id}/launch")
async def launch_user_app(
    app_id: int,
    request: Request,
    user: UserInfo = Depends(get_current_user),
):
    """启动已上架的自研 Windows .exe 应用（通过 ||portal-userapp-runner 接入 Guacamole RemoteApp）。"""
    app_row = app_repo.get_app(app_id)
    if not app_row or not app_row.get("is_active", 1):
        raise HTTPException(status_code=404, detail={"code": "app_not_found", "message": "应用不存在或已停用"})
    is_owner = int(app_row.get("owner_user_id") or 0) == user.user_id
    if app_row.get("review_status") != "published" and not (user.is_admin or is_owner):
        raise HTTPException(status_code=403, detail={"code": "app_not_published", "message": "应用尚未上架"})
    if not user.is_admin and not is_owner:
        vis = str(app_row.get("visibility") or "public")
        if vis == "private":
            raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "该应用仅作者可见"})
        if vis == "department":
            my_dept = app_repo.get_user_department(user.user_id)
            owner_dept = app_repo.get_user_department(int(app_row.get("owner_user_id") or 0))
            if not my_dept or my_dept != owner_dept:
                raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "该应用仅同部门可见"})

    runtime_kind = str(app_row.get("runtime_kind") or "")
    if runtime_kind != "win_exe":
        raise HTTPException(
            status_code=400,
            detail={"code": "unsupported_launch_runtime", "message": f"运行形态 {runtime_kind} 请通过对应宿主入口启动"},
        )

    ver_id = app_row.get("published_version_id") or app_row.get("editing_version_id")
    ver = app_repo.get_version(int(ver_id)) if ver_id else None
    if not ver or not ver.get("entry_file"):
        raise HTTPException(status_code=404, detail={"code": "version_not_found", "message": "应用版本或入口文件缺失"})

    host = (
        request.headers.get("host")
        or request.headers.get("x-forwarded-host", "").split(",")[0].strip()
    )
    scheme = (request.headers.get("x-forwarded-proto", "http").split(",")[0].strip() or "http")
    dynamic_external_url = f"{scheme}://{host}/guacamole" if host else ""
    sdk_endpoint = f"{scheme}://{host}/api/app-sdk/v1" if host else ""

    form_cfg = ver.get("form_config_json") or {}
    safe_args = str(form_cfg.get("safe_args_template") or "")
    pkg_dir = user_app_service._packages_root / str(ver.get("package_rel_path") or "")
    direct_exe_sha = None
    try:
        if pkg_dir.is_dir() and len(list(pkg_dir.iterdir())) == 1:
            direct_exe_sha = str(ver.get("package_sha256") or "") or None
    except OSError:
        direct_exe_sha = None

    task_id: str | None = None
    app_token: str | None = None
    integration_tier = str(app_row.get("integration_tier") or "tier1_launch")
    if integration_tier == "tier2_sdk":
        from backend.app_sdk_gateway_router import gateway_service

        task_row = gateway_service.create_task(
            app_id=app_id,
            user_id=user.user_id,
            title=f"{app_row['name']} v{ver['version']}",
            entry_path=str(ver["entry_file"]),
            params={"runtime_kind": "win_exe", "version": ver["version"]},
            task_kind="external_app_task",
        )
        task_id = str(task_row["task_id"])
        department = app_repo.get_user_department(user.user_id)
        app_token = gateway_service.mint_app_session_token(
            app_id=app_id,
            user_id=user.user_id,
            username=user.username,
            department=department,
        )

    from backend.router import _build_all_connections_with_errors, build_user_win_exe_connection, guac_service

    connections, _ = _build_all_connections_with_errors(user.user_id)
    try:
        connection_name, win_conn, rds_host = build_user_win_exe_connection(
            user_id=user.user_id,
            app_id=app_id,
            app_code=str(app_row["app_code"]),
            version=str(ver["version"]),
            entry_file=str(ver["entry_file"]),
            sha256=direct_exe_sha,
            safe_args=safe_args,
            task_id=task_id,
            sdk_endpoint=sdk_endpoint if task_id else None,
            app_token=app_token,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail={"code": "rds_not_configured", "message": str(exc)}) from exc

    connections.update(win_conn)
    guac_username = f"portal_u{user.user_id}"
    if integration_tier == "tier2_sdk":
        guac_service.invalidate_user_session(guac_username)

    try:
        redirect_url = await guac_service.launch_connection(
            username=guac_username,
            connections=connections,
            target_connection_name=connection_name,
            external_url=dynamic_external_url,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": "guacamole_launch_failed", "message": f"Guacamole 通道启动失败: {exc}"},
        ) from exc

    log_action(
        user.user_id,
        user.username,
        "user_app_launch_win_exe",
        "catalog_app",
        app_id,
        str(app_row["name"]),
        detail={"version": ver["version"], "integration_tier": integration_tier, "task_id": task_id, "rds_host": rds_host},
        ip_address=get_client_ip(request),
    )
    return {
        "status": "started",
        "redirect_url": redirect_url,
        "connection_name": connection_name,
        "app_id": app_id,
        "app_name": str(app_row["name"]),
        "version": str(ver["version"]),
        "runtime_kind": runtime_kind,
        "integration_tier": integration_tier,
        "runner_alias": "||portal-userapp-runner",
        "rds_host": rds_host,
        "task_id": task_id,
        "sdk_endpoint": sdk_endpoint if task_id else None,
    }
