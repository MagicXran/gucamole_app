"""管理员异构执行节点管理 API（Windows RDS 与 Linux 容器节点配置、就绪开关与健康探测）。"""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from backend.audit import log_action
from backend.auth import require_admin
from backend.database import db
from backend.domain_events import DomainError
from backend.execution_node_service import ExecutionNodeService, MySQLExecutionNodeRepository
from backend.models import UserInfo
from backend.request_utils import get_client_ip

router = APIRouter(prefix="/api/admin/execution-nodes", tags=["admin-execution-nodes"])
execution_node_repo = MySQLExecutionNodeRepository(db=db)
execution_node_service = ExecutionNodeService(repo=execution_node_repo)


def _invalidate_guac_cache() -> None:
    from backend.router import guac_service

    guac_service.invalidate_all_sessions()


class ExecutionNodeCreateRequest(BaseModel):
    node_key: str = Field(..., min_length=2, max_length=64)
    display_name: str = Field(..., min_length=2, max_length=128)
    os_type: Literal["windows", "linux"]
    arch: Literal["x64", "arm64"] = "x64"
    host: str = Field(..., min_length=1, max_length=255)
    port: int = Field(default=3389, ge=0, le=65535)
    protocol: Literal["rdp", "docker_local", "docker_remote"] = "rdp"
    rdp_template_app_id: Optional[int] = None
    runner_ready: bool = False
    capabilities: list[str] = Field(default_factory=list)
    max_concurrent_sessions: int = Field(default=8, ge=1, le=128)
    weight: int = Field(default=100, ge=1, le=1000)
    status: Literal["active", "draining", "offline"] = "active"
    notes: str = Field(default="", max_length=500)


class ExecutionNodeUpdateRequest(BaseModel):
    display_name: Optional[str] = Field(default=None, min_length=2, max_length=128)
    host: Optional[str] = Field(default=None, min_length=1, max_length=255)
    port: Optional[int] = Field(default=None, ge=0, le=65535)
    arch: Optional[Literal["x64", "arm64"]] = None
    rdp_template_app_id: Optional[int] = None
    runner_ready: Optional[bool] = None
    capabilities: Optional[list[str]] = None
    max_concurrent_sessions: Optional[int] = Field(default=None, ge=1, le=128)
    weight: Optional[int] = Field(default=None, ge=1, le=1000)
    status: Optional[Literal["active", "draining", "offline"]] = None
    notes: Optional[str] = Field(default=None, max_length=500)


@router.get("")
def list_execution_nodes(
    os_type: Optional[str] = Query(default=None),
    admin: UserInfo = Depends(require_admin),
):
    _ = admin
    return {"items": execution_node_service.list_nodes(os_type=os_type)}


@router.post("", status_code=201)
def create_execution_node(
    req: ExecutionNodeCreateRequest,
    request: Request,
    admin: UserInfo = Depends(require_admin),
):
    try:
        node = execution_node_service.create_node(req.model_dump())
    except DomainError as exc:
        raise exc.to_http_exception() from exc
    _invalidate_guac_cache()
    log_action(
        admin.user_id,
        admin.username,
        "admin_create_execution_node",
        "app_execution_node",
        int(node["id"]),
        str(node["node_key"]),
        detail={"os_type": node["os_type"], "host": node["host"], "port": node["port"]},
        ip_address=get_client_ip(request),
    )
    return {"node": node}


@router.put("/{node_id}")
def update_execution_node(
    node_id: int,
    req: ExecutionNodeUpdateRequest,
    request: Request,
    admin: UserInfo = Depends(require_admin),
):
    try:
        node = execution_node_service.update_node(node_id, req.model_dump(exclude_unset=True))
    except DomainError as exc:
        raise exc.to_http_exception() from exc
    _invalidate_guac_cache()
    log_action(
        admin.user_id,
        admin.username,
        "admin_update_execution_node",
        "app_execution_node",
        node_id,
        str(node["node_key"]),
        detail=req.model_dump(exclude_unset=True),
        ip_address=get_client_ip(request),
    )
    return {"node": node}


@router.post("/{node_id}/probe")
def probe_execution_node(
    node_id: int,
    admin: UserInfo = Depends(require_admin),
):
    _ = admin
    try:
        node = execution_node_service.probe_node(node_id)
    except DomainError as exc:
        raise exc.to_http_exception() from exc
    return {"node": node}
