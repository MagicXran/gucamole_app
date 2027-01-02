"""L2 仿真 App SDK 开放网关路由（/api/app-sdk/v1/*）。"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from backend.app_sdk_gateway_service import AppSdkGatewayService
from backend.auth import get_current_user
from backend.database import db
from backend.domain_events import DomainError
from backend.models import UserInfo
from backend.user_app_router import app_repo

router = APIRouter(prefix="/api/app-sdk/v1", tags=["app-sdk-gateway"])
gateway_service = AppSdkGatewayService(db=db, app_repo=app_repo)


class IssueLaunchCodeRequest(BaseModel):
    app_id: int = Field(..., ge=1)


class ExchangeLaunchCodeRequest(BaseModel):
    client_id: str = Field(..., min_length=4, max_length=64)
    timestamp: int
    signature: str = Field(..., min_length=16, max_length=128)
    launch_code: str = Field(..., min_length=8, max_length=128)


class SdkTaskCreateRequest(BaseModel):
    app_id: Optional[int] = Field(default=None, ge=1)
    title: str = Field(default="", max_length=200)
    external_task_id: Optional[str] = Field(default=None, max_length=200)
    entry_path: str = Field(default="", max_length=1000)
    params: dict[str, Any] = Field(default_factory=dict)


class SdkProgressRequest(BaseModel):
    status: str = Field(default="running", max_length=30)
    progress_percent: int = Field(..., ge=0, le=100)
    stage_label: str = Field(default="", max_length=200)


class SdkLogsRequest(BaseModel):
    items: list[dict[str, Any]] = Field(default_factory=list)


class SdkArtifactRequest(BaseModel):
    artifact_kind: str = Field(default="workspace_output", max_length=30)
    display_name: str = Field(..., min_length=1, max_length=255)
    relative_path: Optional[str] = Field(default=None, max_length=1000)
    external_url: Optional[str] = Field(default=None, max_length=1000)
    size_bytes: Optional[int] = Field(default=None, ge=0)


class SdkCompleteRequest(BaseModel):
    result_summary: dict[str, Any] = Field(default_factory=dict)


class SdkFailRequest(BaseModel):
    error_message: str = Field(default="任务执行失败", max_length=1000)


def _resolve_actor_token(authorization: str | None) -> tuple[dict[str, Any], bool]:
    """同时支持第三方 AppSessionToken 与门户宿主代理（static_h5 postMessage 桥接）。"""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail={"code": "missing_token", "message": "缺少认证令牌"})
    raw = authorization[7:].strip()
    try:
        payload = gateway_service.verify_app_session_token(raw)
        return payload, True
    except DomainError:
        from backend.auth import JWT_ALGORITHM, JWT_SECRET
        import jwt
        try:
            portal_payload = jwt.decode(raw, JWT_SECRET, algorithms=[JWT_ALGORITHM])
            return portal_payload, False
        except jwt.InvalidTokenError as exc:
            raise HTTPException(status_code=401, detail={"code": "invalid_token", "message": "令牌无效或已过期"}) from exc


@router.post("/auth/issue-launch-code")
def issue_launch_code(
    req: IssueLaunchCodeRequest,
    request: Request,
    user: UserInfo = Depends(get_current_user),
):
    host = request.headers.get("host") or request.headers.get("x-forwarded-host", "").split(",")[0].strip()
    scheme = request.headers.get("x-forwarded-proto", "http").split(",")[0].strip() or "http"
    try:
        return gateway_service.issue_launch_context(
            app_id=req.app_id,
            user_id=user.user_id,
            username=user.username,
            is_admin=user.is_admin,
            portal_host=host,
            scheme=scheme,
        )
    except DomainError as exc:
        raise exc.to_http_exception() from exc


@router.post("/auth/exchange")
def exchange_launch_code(req: ExchangeLaunchCodeRequest):
    try:
        return gateway_service.exchange_launch_code(
            client_id=req.client_id,
            timestamp=req.timestamp,
            signature=req.signature,
            launch_code=req.launch_code,
        )
    except DomainError as exc:
        raise exc.to_http_exception() from exc


@router.post("/tasks", status_code=201)
def create_sdk_task(
    req: SdkTaskCreateRequest,
    authorization: Optional[str] = Header(default=None),
):
    payload, is_app_token = _resolve_actor_token(authorization)
    app_id = int(payload["app_id"]) if is_app_token else int(req.app_id or 0)
    if app_id <= 0:
        raise HTTPException(status_code=400, detail={"code": "missing_app_id", "message": "缺少 app_id"})
    created = gateway_service.create_task(
        app_id=app_id,
        user_id=int(payload["user_id"]),
        title=req.title,
        external_task_id=req.external_task_id,
        entry_path=req.entry_path,
        params=req.params,
        task_kind="external_app_task" if is_app_token else "app_sdk_task",
    )
    gateway_service.mark_sdk_verified(app_id, source="runtime")
    return created


@router.get("/tasks")
def list_sdk_tasks(
    app_id: Optional[int] = Query(default=None),
    user: UserInfo = Depends(get_current_user),
):
    return {"items": gateway_service.list_user_app_tasks(user_id=user.user_id, app_id=app_id)}


@router.get("/tasks/{task_id}")
def get_sdk_task_detail(task_id: str, user: UserInfo = Depends(get_current_user)):
    try:
        return gateway_service.get_task_detail_for_user(task_id, user_id=user.user_id, is_admin=user.is_admin)
    except DomainError as exc:
        raise exc.to_http_exception() from exc


@router.post("/tasks/{task_id}/cancel")
def cancel_sdk_task(task_id: str, user: UserInfo = Depends(get_current_user)):
    try:
        return gateway_service.request_cancel_by_user(task_id, user_id=user.user_id, is_admin=user.is_admin)
    except DomainError as exc:
        raise exc.to_http_exception() from exc


@router.post("/tasks/{task_id}/progress")
def report_sdk_task_progress(
    task_id: str,
    req: SdkProgressRequest,
    authorization: Optional[str] = Header(default=None),
):
    payload, is_app_token = _resolve_actor_token(authorization)
    try:
        return gateway_service.report_progress(
            task_id,
            app_id=int(payload["app_id"]) if is_app_token else None,
            user_id=None if is_app_token else int(payload["user_id"]),
            status=req.status,
            progress_percent=req.progress_percent,
            stage_label=req.stage_label,
        )
    except DomainError as exc:
        raise exc.to_http_exception() from exc


@router.post("/tasks/{task_id}/logs")
def append_sdk_task_logs(
    task_id: str,
    req: SdkLogsRequest,
    authorization: Optional[str] = Header(default=None),
):
    payload, is_app_token = _resolve_actor_token(authorization)
    try:
        return gateway_service.append_logs(
            task_id,
            app_id=int(payload["app_id"]) if is_app_token else None,
            user_id=None if is_app_token else int(payload["user_id"]),
            items=req.items,
        )
    except DomainError as exc:
        raise exc.to_http_exception() from exc


@router.post("/tasks/{task_id}/artifacts")
def register_sdk_task_artifact(
    task_id: str,
    req: SdkArtifactRequest,
    authorization: Optional[str] = Header(default=None),
):
    payload, is_app_token = _resolve_actor_token(authorization)
    try:
        return gateway_service.register_artifact(
            task_id,
            app_id=int(payload["app_id"]) if is_app_token else None,
            user_id=None if is_app_token else int(payload["user_id"]),
            artifact_kind=req.artifact_kind,
            display_name=req.display_name,
            relative_path=req.relative_path,
            external_url=req.external_url,
            size_bytes=req.size_bytes,
        )
    except DomainError as exc:
        raise exc.to_http_exception() from exc


@router.post("/tasks/{task_id}/complete")
def complete_sdk_task(
    task_id: str,
    req: SdkCompleteRequest,
    authorization: Optional[str] = Header(default=None),
):
    payload, is_app_token = _resolve_actor_token(authorization)
    try:
        return gateway_service.complete_task(
            task_id,
            app_id=int(payload["app_id"]) if is_app_token else None,
            user_id=None if is_app_token else int(payload["user_id"]),
            result_summary=req.result_summary,
        )
    except DomainError as exc:
        raise exc.to_http_exception() from exc


@router.post("/tasks/{task_id}/fail")
def fail_sdk_task(
    task_id: str,
    req: SdkFailRequest,
    authorization: Optional[str] = Header(default=None),
):
    payload, is_app_token = _resolve_actor_token(authorization)
    try:
        return gateway_service.fail_task(
            task_id,
            app_id=int(payload["app_id"]) if is_app_token else None,
            user_id=None if is_app_token else int(payload["user_id"]),
            error_message=req.error_message,
        )
    except DomainError as exc:
        raise exc.to_http_exception() from exc


@router.post("/apps/{app_id}/sdk-verified")
def mark_app_sdk_verified(app_id: int, user: UserInfo = Depends(get_current_user)):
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
    return gateway_service.mark_sdk_verified(app_id, source="runtime")


@router.get("/workspace/list")
def list_sdk_workspace(
    path: str = Query(default=""),
    user: UserInfo = Depends(get_current_user),
):
    try:
        return {"items": gateway_service.list_workspace_files_for_user(user.user_id, path)}
    except DomainError as exc:
        raise exc.to_http_exception() from exc
