"""
管理后台 API 路由 - 应用/用户/ACL/审计日志管理
"""

import json
import logging
from typing import Optional

import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from backend.database import db
from backend.auth import require_admin
from backend.audit import log_action
from backend.domain_events import (
    AppAclMutatedEvent,
    AppCatalogMutatedEvent,
    DomainEventBus,
    PolicyCatalogMutatedEvent,
    UserAclMutatedEvent,
    UserSecurityMutatedEvent,
    domain_event_bus,
)
from backend.launch_strategies import LaunchPolicyError, launch_policy_registry
from backend.router import guac_service
from backend.request_utils import get_client_ip
from backend.resource_pool_service import ResourcePoolService
from backend.models import (
    UserInfo,
    AppCreateRequest, AppUpdateRequest, AppAdminResponse,
    UserCreateRequest, UserUpdateRequest, UserAdminResponse, UserAdminListResponse,
    AclUpdateRequest, AppAclUpdateRequest, AuditLogResponse, PaginatedResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin"])
pool_service = ResourcePoolService(db=db)
_admin_event_bus = DomainEventBus()


def _on_app_catalog_mutated(event: AppCatalogMutatedEvent) -> None:
    guac_service.invalidate_all_sessions()
    if event.cleanup_queue_app_id is not None and hasattr(pool_service, "cleanup_invalid_queue_entries"):
        pool_service.cleanup_invalid_queue_entries(requested_app_id=event.cleanup_queue_app_id)
    log_action(
        event.actor_id,
        event.actor_username,
        event.action,
        "app",
        event.app_id,
        event.app_name,
        detail=event.detail or None,
        ip_address=event.ip_address,
    )


def _on_user_acl_mutated(event: UserAclMutatedEvent) -> None:
    guac_service.invalidate_all_sessions()
    if hasattr(pool_service, "cleanup_invalid_queue_entries"):
        pool_service.cleanup_invalid_queue_entries(user_id=event.user_id)
    log_action(
        event.actor_id,
        event.actor_username,
        "admin_update_acl",
        "user",
        event.user_id,
        event.username,
        detail={"app_ids": list(event.app_ids)},
        ip_address=event.ip_address,
    )


def _on_app_acl_mutated(event: AppAclMutatedEvent) -> None:
    guac_service.invalidate_all_sessions()
    if hasattr(pool_service, "cleanup_invalid_queue_entries"):
        pool_service.cleanup_invalid_queue_entries(requested_app_id=event.app_id)
    log_action(
        event.actor_id,
        event.actor_username,
        "admin_update_app_acl",
        "app",
        event.app_id,
        event.app_name,
        detail={"user_ids": list(event.user_ids)},
        ip_address=event.ip_address,
    )


def _on_user_security_mutated(event: UserSecurityMutatedEvent) -> None:
    if event.disabled:
        _release_disabled_user_sessions(event.user_id)
    if event.invalidate_guac_session and hasattr(guac_service, "invalidate_user_session"):
        guac_service.invalidate_user_session(f"portal_u{event.user_id}")
    log_action(
        event.actor_id,
        event.actor_username,
        event.action,
        "user",
        event.user_id,
        event.username,
        ip_address=event.ip_address,
    )


def _on_policy_catalog_mutated(event: PolicyCatalogMutatedEvent) -> None:
    guac_service.invalidate_all_sessions()
    log_action(
        event.actor_id,
        event.actor_username,
        event.action,
        event.policy_type,
        event.policy_id,
        event.policy_key,
        detail=event.detail or None,
        ip_address=event.ip_address,
    )


_admin_event_bus.subscribe(AppCatalogMutatedEvent, _on_app_catalog_mutated)
_admin_event_bus.subscribe(UserAclMutatedEvent, _on_user_acl_mutated)
_admin_event_bus.subscribe(AppAclMutatedEvent, _on_app_acl_mutated)
_admin_event_bus.subscribe(UserSecurityMutatedEvent, _on_user_security_mutated)
_admin_event_bus.subscribe(PolicyCatalogMutatedEvent, _on_policy_catalog_mutated)


def _emit_admin_event(event) -> None:
    _admin_event_bus.publish(event)
    domain_event_bus.publish(event)


def _coerce_bool_flag(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _ensure_pool_exists(pool_id: int | None, conn=None):
    if pool_id is None:
        return
    pool = db.execute_query(
        "SELECT id FROM resource_pool WHERE id = %(id)s AND is_active = 1",
        {"id": pool_id},
        fetch_one=True,
        conn=conn,
    )
    if not pool:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "资源池不存在或已禁用")


def _validate_app_security_config(app: dict, conn=None):
    _ = conn
    mode = str(app.get("security_mode") or "restricted_remoteapp").strip()
    try:
        strategy = launch_policy_registry.get(mode)
        strategy.validate_config(app)
    except LaunchPolicyError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


def _runtime_health_meta(status_value: str | None) -> tuple[str, str, str]:
    status_key = str(status_value or "unknown").strip().lower() or "unknown"
    if status_key == "healthy":
        return status_key, "健康", "success"
    if status_key == "cooldown":
        return status_key, "冷却中", "warning"
    if status_key == "unreachable":
        return status_key, "不可达", "danger"
    return status_key, "未探测", "neutral"


def _upsert_catalog_bindings(app_row: dict, *, conn=None):
    app_key = f"remote-app-{app_row['id']}"
    catalog = db.execute_query(
        "SELECT id FROM catalog_app WHERE app_key = %(app_key)s",
        {"app_key": app_key},
        fetch_one=True,
        conn=conn,
    )
    if catalog:
        db.execute_update(
            """
            UPDATE catalog_app
            SET name = %(name)s,
                icon = %(icon)s,
                is_active = %(is_active)s
            WHERE id = %(catalog_id)s
            """,
            {
                "catalog_id": catalog["id"],
                "name": app_row["name"],
                "icon": app_row.get("icon") or "desktop",
                "is_active": 1 if app_row.get("is_active", 1) else 0,
            },
            conn=conn,
        )
        catalog_id = int(catalog["id"])
    else:
        db.execute_update(
            """
            INSERT INTO catalog_app (app_key, name, app_kind, icon, review_status, is_active)
            VALUES (%(app_key)s, %(name)s, 'simulation_runtime', %(icon)s, 'internal', %(is_active)s)
            """,
            {
                "app_key": app_key,
                "name": app_row["name"],
                "icon": app_row.get("icon") or "desktop",
                "is_active": 1 if app_row.get("is_active", 1) else 0,
            },
            conn=conn,
        )
        catalog_id = int(
            db.execute_query(
                "SELECT id FROM catalog_app WHERE app_key = %(app_key)s",
                {"app_key": app_key},
                fetch_one=True,
                conn=conn,
            )["id"]
        )

    gui_binding = db.execute_query(
        "SELECT id FROM app_binding WHERE remote_app_id = %(remote_app_id)s AND binding_kind = 'gui_remoteapp' LIMIT 1",
        {"remote_app_id": app_row["id"]},
        fetch_one=True,
        conn=conn,
    )
    gui_payload = {
        "app_id": catalog_id,
        "name": f"{app_row['name']} GUI",
        "remote_app_id": app_row["id"],
        "resource_pool_id": app_row.get("pool_id"),
        "requires_resource_pool": 1 if app_row.get("pool_id") else 0,
        "is_enabled": 1 if app_row.get("is_active", 1) else 0,
    }
    if gui_binding:
        db.execute_update(
            """
            UPDATE app_binding
            SET app_id = %(app_id)s,
                name = %(name)s,
                resource_pool_id = %(resource_pool_id)s,
                requires_resource_pool = %(requires_resource_pool)s,
                is_enabled = %(is_enabled)s
            WHERE id = %(binding_id)s
            """,
            {**gui_payload, "binding_id": gui_binding["id"]},
            conn=conn,
        )
    else:
        db.execute_update(
            """
            INSERT INTO app_binding (
                app_id, binding_kind, name, remote_app_id, resource_pool_id,
                requires_resource_pool, is_enabled
            )
            VALUES (
                %(app_id)s, 'gui_remoteapp', %(name)s, %(remote_app_id)s, %(resource_pool_id)s,
                %(requires_resource_pool)s, %(is_enabled)s
            )
            """,
            gui_payload,
            conn=conn,
        )


def _get_app_admin_row(app_id: int, conn=None):
    row = db.execute_query(
        """
        SELECT
            a.*,
            COALESCE(h.health_status, 'unknown') AS runtime_health_status,
            COALESCE(h.consecutive_failures, 0) AS runtime_consecutive_failures,
            h.cooldown_until AS runtime_cooldown_until,
            h.last_failure_reason AS runtime_last_failure_reason
        FROM remote_app a
        LEFT JOIN remote_app_health h
          ON h.remote_app_id = a.id
        WHERE a.id = %(id)s
        LIMIT 1
        """,
        {"id": app_id},
        fetch_one=True,
        conn=conn,
    )
    if row:
        status_key, status_label, status_tone = _runtime_health_meta(row.get("runtime_health_status"))
        row["runtime_health_status"] = status_key
        row["runtime_health_status_label"] = status_label
        row["runtime_health_status_tone"] = status_tone
        row["launch_target_kind"] = "capacity_pool_member" if row.get("pool_id") else "standalone_runtime"
    return row


# ============================================
# 应用管理
# ============================================

@router.get("/apps", response_model=list[AppAdminResponse])
def list_apps(admin: UserInfo = Depends(require_admin)):
    """列出所有应用（含 inactive）"""
    rows = db.execute_query(
        """
        SELECT
            a.*,
            COALESCE(h.health_status, 'unknown') AS runtime_health_status,
            COALESCE(h.consecutive_failures, 0) AS runtime_consecutive_failures,
            h.cooldown_until AS runtime_cooldown_until,
            h.last_failure_reason AS runtime_last_failure_reason
        FROM remote_app a
        LEFT JOIN remote_app_health h
          ON h.remote_app_id = a.id
        ORDER BY a.id
        """
    )
    for row in rows:
        status_key, status_label, status_tone = _runtime_health_meta(row.get("runtime_health_status"))
        row["runtime_health_status"] = status_key
        row["runtime_health_status_label"] = status_label
        row["runtime_health_status_tone"] = status_tone
        row["launch_target_kind"] = "capacity_pool_member" if row.get("pool_id") else "standalone_runtime"
    return rows


@router.get("/launch-modes")
def list_launch_modes(admin: UserInfo = Depends(require_admin)):
    """返回已注册的连接启动策略（支持开闭原则动态发现）。"""
    _ = admin
    return {"items": launch_policy_registry.describe_modes()}


@router.post("/apps", response_model=AppAdminResponse, status_code=201)
def create_app(
    req: AppCreateRequest,
    request: Request,
    admin: UserInfo = Depends(require_admin),
):
    """创建应用"""
    _ensure_pool_exists(req.pool_id)
    _validate_app_security_config(req.model_dump())

    with db.transaction() as conn:
        db.execute_update(
            """
            INSERT INTO remote_app
                (name, icon, protocol, app_kind, hostname, port,
                 rdp_username, rdp_password, domain, security, ignore_cert,
                 remote_app, remote_app_dir, remote_app_args,
                 security_mode,
                 color_depth, disable_gfx, resize_method,
                 enable_wallpaper, enable_font_smoothing,
                 disable_copy, disable_paste,
                 enable_audio, enable_audio_input, enable_printing,
                 disable_download, disable_upload,
                 timezone, keyboard_layout,
                 pool_id, member_max_concurrent)
            VALUES
                (%(name)s, %(icon)s, %(protocol)s, %(app_kind)s, %(hostname)s, %(port)s,
                 %(rdp_username)s, %(rdp_password)s, %(domain)s, %(security)s, %(ignore_cert)s,
                 %(remote_app)s, %(remote_app_dir)s, %(remote_app_args)s,
                 %(security_mode)s,
                 %(color_depth)s, %(disable_gfx)s, %(resize_method)s,
                 %(enable_wallpaper)s, %(enable_font_smoothing)s,
                 %(disable_copy)s, %(disable_paste)s,
                 %(enable_audio)s, %(enable_audio_input)s, %(enable_printing)s,
                 %(disable_download)s, %(disable_upload)s,
                 %(timezone)s, %(keyboard_layout)s,
                 %(pool_id)s, %(member_max_concurrent)s)
            """,
            {
                "name": req.name, "icon": req.icon, "protocol": req.protocol,
                "app_kind": req.app_kind,
                "hostname": req.hostname, "port": req.port,
                "rdp_username": req.rdp_username or None,
                "rdp_password": req.rdp_password or None,
                "domain": req.domain, "security": req.security,
                "ignore_cert": 1 if req.ignore_cert else 0,
                "remote_app": req.remote_app or None,
                "remote_app_dir": req.remote_app_dir or None,
                "remote_app_args": req.remote_app_args or None,
                "security_mode": req.security_mode,
                "color_depth": req.color_depth,
                "disable_gfx": 1 if req.disable_gfx else 0,
                "resize_method": req.resize_method,
                "enable_wallpaper": 1 if req.enable_wallpaper else 0,
                "enable_font_smoothing": 1 if req.enable_font_smoothing else 0,
                "disable_copy": 1 if req.disable_copy else 0,
                "disable_paste": 1 if req.disable_paste else 0,
                "enable_audio": 1 if req.enable_audio else 0,
                "enable_audio_input": 1 if req.enable_audio_input else 0,
                "enable_printing": 1 if req.enable_printing else 0,
                "disable_download": req.disable_download,
                "disable_upload": req.disable_upload,
                "timezone": req.timezone or None,
                "keyboard_layout": req.keyboard_layout or None,
                "pool_id": req.pool_id,
                "member_max_concurrent": req.member_max_concurrent,
            },
            conn=conn,
        )
        app = db.execute_query(
            "SELECT * FROM remote_app WHERE name = %(name)s ORDER BY id DESC LIMIT 1",
            {"name": req.name}, fetch_one=True, conn=conn,
        )
        _upsert_catalog_bindings(app, conn=conn)
        app = _get_app_admin_row(int(app["id"]), conn=conn)
    _emit_admin_event(
        AppCatalogMutatedEvent(
            action="admin_create_app",
            app_id=int(app["id"]),
            app_name=req.name,
            actor_id=admin.user_id,
            actor_username=admin.username,
            detail={"security_mode": req.security_mode},
            ip_address=get_client_ip(request),
        )
    )
    return app


@router.put("/apps/{app_id}", response_model=AppAdminResponse)
def update_app(
    app_id: int,
    req: AppUpdateRequest,
    request: Request,
    admin: UserInfo = Depends(require_admin),
):
    """修改应用"""
    existing = db.execute_query(
        "SELECT * FROM remote_app WHERE id = %(id)s", {"id": app_id}, fetch_one=True,
    )
    if not existing:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "应用不存在")

    updates = req.model_dump(exclude_unset=True)
    if not updates:
        return _get_app_admin_row(app_id)
    if "pool_id" in updates:
        _ensure_pool_exists(updates["pool_id"])
    _validate_app_security_config({**existing, **updates})

    # 构建动态 SET 子句
    _BOOL_COLUMNS = {
        "ignore_cert", "disable_gfx", "enable_wallpaper", "enable_font_smoothing",
        "disable_copy", "disable_paste", "enable_audio", "enable_audio_input",
        "enable_printing", "is_active",
    }
    set_parts = []
    params = {"id": app_id}
    for key, value in updates.items():
        if key in _BOOL_COLUMNS:
            value = 1 if value else 0
        set_parts.append(f"{key} = %({key})s")
        params[key] = value

    with db.transaction() as conn:
        if set_parts:
            db.execute_update(
                f"UPDATE remote_app SET {', '.join(set_parts)} WHERE id = %(id)s", params,
                conn=conn,
            )
        app_row = db.execute_query(
            "SELECT * FROM remote_app WHERE id = %(id)s", {"id": app_id}, fetch_one=True, conn=conn,
        )
        _upsert_catalog_bindings(app_row, conn=conn)
    _emit_admin_event(
        AppCatalogMutatedEvent(
            action="admin_update_app",
            app_id=app_id,
            app_name=str(existing["name"]),
            actor_id=admin.user_id,
            actor_username=admin.username,
            detail={
                "security_mode": updates.get("security_mode", existing.get("security_mode")),
            },
            ip_address=get_client_ip(request),
            cleanup_queue_app_id=app_id,
        )
    )
    return _get_app_admin_row(app_id)


@router.delete("/apps/{app_id}")
def delete_app(
    app_id: int,
    request: Request,
    admin: UserInfo = Depends(require_admin),
):
    """软删除应用 (is_active=0)"""
    existing = db.execute_query(
        "SELECT id, name FROM remote_app WHERE id = %(id)s", {"id": app_id}, fetch_one=True,
    )
    if not existing:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "应用不存在")

    with db.transaction() as conn:
        db.execute_update(
            "UPDATE remote_app SET is_active = 0 WHERE id = %(id)s", {"id": app_id}, conn=conn,
        )
        app_row = db.execute_query(
            "SELECT * FROM remote_app WHERE id = %(id)s", {"id": app_id}, fetch_one=True, conn=conn,
        )
        _upsert_catalog_bindings(app_row, conn=conn)
    _emit_admin_event(
        AppCatalogMutatedEvent(
            action="admin_delete_app",
            app_id=app_id,
            app_name=str(existing["name"]),
            actor_id=admin.user_id,
            actor_username=admin.username,
            ip_address=get_client_ip(request),
            cleanup_queue_app_id=app_id,
        )
    )
    return {"message": "已禁用"}


# ============================================
# 用户管理
# ============================================

@router.get("/users", response_model=list[UserAdminListResponse])
def list_users(admin: UserInfo = Depends(require_admin)):
    """列出所有用户（含配额信息）"""
    rows = db.execute_query(
        "SELECT id, username, display_name, department, is_admin, is_active, quota_bytes FROM portal_user ORDER BY id"
    )
    from backend.drive_quota import _get_usage_sync, _format_bytes, DEFAULT_QUOTA_BYTES
    for row in rows:
        row["is_admin"] = _coerce_bool_flag(row.get("is_admin"))
        row["is_active"] = _coerce_bool_flag(row.get("is_active"))
        used = _get_usage_sync(row["id"])
        row["used_bytes"] = used
        row["used_display"] = _format_bytes(used)
        qb = row.get("quota_bytes")
        row["quota_display"] = _format_bytes(qb) if qb else _format_bytes(DEFAULT_QUOTA_BYTES)
    return rows


@router.post("/users", response_model=UserAdminResponse, status_code=201)
def create_user(
    req: UserCreateRequest,
    request: Request,
    admin: UserInfo = Depends(require_admin),
):
    """创建用户"""
    # 检查用户名冲突
    dup = db.execute_query(
        "SELECT 1 FROM portal_user WHERE username = %(u)s", {"u": req.username}, fetch_one=True,
    )
    if dup:
        raise HTTPException(status.HTTP_409_CONFLICT, "用户名已存在")

    hashed = bcrypt.hashpw(req.password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
    quota_bytes = None
    if req.quota_gb is not None and req.quota_gb > 0:
        quota_bytes = int(req.quota_gb * 1073741824)
    db.execute_update(
        """
        INSERT INTO portal_user (username, password_hash, display_name, department, is_admin, quota_bytes)
        VALUES (%(username)s, %(hash)s, %(display)s, %(department)s, %(admin)s, %(quota)s)
        """,
        {
            "username": req.username, "hash": hashed,
            "display": req.display_name or req.username,
            "department": req.department or "",
            "admin": 1 if req.is_admin else 0,
            "quota": quota_bytes,
        },
    )
    user = db.execute_query(
        "SELECT id, username, display_name, department, is_admin, is_active FROM portal_user WHERE username = %(u)s",
        {"u": req.username}, fetch_one=True,
    )
    client_ip = get_client_ip(request)
    log_action(
        admin.user_id, admin.username, "admin_create_user",
        "user", user["id"], req.username, ip_address=client_ip,
    )
    return user


def _release_disabled_user_sessions(user_id: int) -> int:
    """停用/软删除用户时释放其残留活跃会话并放行队列。"""
    released = db.execute_update(
        """
        UPDATE active_session
        SET status = 'disconnected', ended_at = NOW(), reclaim_reason = 'admin'
        WHERE user_id = %(uid)s AND status IN ('active', 'reclaim_pending')
        """,
        {"uid": user_id},
    )
    if released and released > 0:
        from backend.monitor import dispatch_ready_queue_entries
        dispatch_ready_queue_entries()
    if hasattr(pool_service, "cleanup_invalid_queue_entries"):
        pool_service.cleanup_invalid_queue_entries(user_id=user_id)
    return int(released or 0)


@router.put("/users/{user_id}", response_model=UserAdminResponse)
def update_user(
    user_id: int,
    req: UserUpdateRequest,
    request: Request,
    admin: UserInfo = Depends(require_admin),
):
    """修改用户"""
    existing = db.execute_query(
        "SELECT * FROM portal_user WHERE id = %(id)s", {"id": user_id}, fetch_one=True,
    )
    if not existing:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "用户不存在")

    set_parts = []
    params = {"id": user_id}
    bump_auth_version = False
    disabled_user = False

    if req.display_name is not None:
        set_parts.append("display_name = %(display_name)s")
        params["display_name"] = req.display_name
    if req.department is not None:
        set_parts.append("department = %(department)s")
        params["department"] = req.department
    if req.is_admin is not None:
        is_admin = 1 if req.is_admin else 0
        if is_admin != int(existing.get("is_admin", 0)):
            set_parts.append("is_admin = %(is_admin)s")
            params["is_admin"] = is_admin
            bump_auth_version = True
    if req.is_active is not None:
        is_active = 1 if req.is_active else 0
        if is_active != int(existing.get("is_active", 0)):
            set_parts.append("is_active = %(is_active)s")
            params["is_active"] = is_active
            bump_auth_version = True
            if is_active == 0:
                disabled_user = True
    if req.password:
        hashed = bcrypt.hashpw(req.password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
        set_parts.append("password_hash = %(password_hash)s")
        params["password_hash"] = hashed
        bump_auth_version = True
    if req.quota_gb is not None:
        if req.quota_gb <= 0:
            set_parts.append("quota_bytes = NULL")
        else:
            set_parts.append("quota_bytes = %(quota_bytes)s")
            params["quota_bytes"] = int(req.quota_gb * 1073741824)

    if bump_auth_version:
        set_parts.append("auth_version = auth_version + 1")

    if not set_parts:
        return db.execute_query(
            "SELECT id, username, display_name, department, is_admin, is_active FROM portal_user WHERE id = %(id)s",
            {"id": user_id}, fetch_one=True,
        )

    db.execute_update(
        f"UPDATE portal_user SET {', '.join(set_parts)} WHERE id = %(id)s", params,
    )
    _emit_admin_event(
        UserSecurityMutatedEvent(
            user_id=user_id,
            username=str(existing["username"]),
            action="admin_update_user",
            actor_id=admin.user_id,
            actor_username=admin.username,
            disabled=disabled_user,
            invalidate_guac_session=True,
            ip_address=get_client_ip(request),
        )
    )
    return db.execute_query(
        "SELECT id, username, display_name, department, is_admin, is_active FROM portal_user WHERE id = %(id)s",
        {"id": user_id}, fetch_one=True,
    )


@router.delete("/users/{user_id}")
def delete_user(
    user_id: int,
    request: Request,
    admin: UserInfo = Depends(require_admin),
):
    """软删除用户 (is_active=0)"""
    existing = db.execute_query(
        "SELECT id, username FROM portal_user WHERE id = %(id)s", {"id": user_id}, fetch_one=True,
    )
    if not existing:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "用户不存在")
    if user_id == admin.user_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "不能删除自己")

    db.execute_update(
        "UPDATE portal_user SET is_active = 0, auth_version = auth_version + 1 WHERE id = %(id)s", {"id": user_id},
    )
    _emit_admin_event(
        UserSecurityMutatedEvent(
            user_id=user_id,
            username=str(existing["username"]),
            action="admin_delete_user",
            actor_id=admin.user_id,
            actor_username=admin.username,
            disabled=True,
            invalidate_guac_session=True,
            ip_address=get_client_ip(request),
        )
    )
    return {"message": "已禁用"}


# ============================================
# ACL 管理
# ============================================

@router.get("/users/{user_id}/acl")
def get_user_acl(user_id: int, admin: UserInfo = Depends(require_admin)):
    """获取用户权限（app_id 列表）"""
    rows = db.execute_query(
        "SELECT app_id FROM remote_app_acl WHERE user_id = %(uid)s",
        {"uid": user_id},
    )
    return {"user_id": user_id, "app_ids": [r["app_id"] for r in rows]}


@router.put("/users/{user_id}/acl")
def update_user_acl(
    user_id: int,
    req: AclUpdateRequest,
    request: Request,
    admin: UserInfo = Depends(require_admin),
):
    """覆盖式设置权限"""
    # 确认用户存在
    user = db.execute_query(
        "SELECT id, username, is_admin FROM portal_user WHERE id = %(id)s", {"id": user_id}, fetch_one=True,
    )
    if not user:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "用户不存在")

    app_ids = sorted(set(req.app_ids))
    apps: list[dict] = []
    if app_ids:
        params = {f"app_{index}": app_id for index, app_id in enumerate(app_ids)}
        placeholders = ", ".join(f"%({key})s" for key in params)
        apps = db.execute_query(
            f"""
            SELECT id, name, remote_app, remote_app_args, security_mode
            FROM remote_app
            WHERE id IN ({placeholders}) AND is_active = 1
            """,
            params,
        )
        if len(apps) != len(app_ids):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "应用不存在或已禁用")
        if not _coerce_bool_flag(user.get("is_admin")):
            admin_apps = [str(app["name"]) for app in apps if app.get("security_mode") == "admin_desktop"]
            if admin_apps:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    f"普通用户不能授权管理员桌面: {', '.join(admin_apps)}",
                )
        for app in apps:
            _validate_app_security_config(app)

    with db.transaction() as conn:
        db.execute_update(
            "DELETE FROM remote_app_acl WHERE user_id = %(uid)s", {"uid": user_id}, conn=conn,
        )
        for app_id in app_ids:
            db.execute_update(
                "INSERT IGNORE INTO remote_app_acl (user_id, app_id) VALUES (%(uid)s, %(aid)s)",
                {"uid": user_id, "aid": app_id},
                conn=conn,
            )
    _emit_admin_event(
        UserAclMutatedEvent(
            user_id=user_id,
            username=str(user["username"]),
            app_ids=tuple(app_ids),
            actor_id=admin.user_id,
            actor_username=admin.username,
            ip_address=get_client_ip(request),
        )
    )
    return {"user_id": user_id, "app_ids": app_ids}


@router.get("/apps/{app_id}/acl")
def get_app_acl(app_id: int, admin: UserInfo = Depends(require_admin)):
    """获取某应用已授权的用户 ID 列表（支持按应用维度批量授权）。"""
    _ = admin
    app = db.execute_query(
        "SELECT id, name FROM remote_app WHERE id = %(id)s",
        {"id": app_id},
        fetch_one=True,
    )
    if not app:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "应用不存在")
    rows = db.execute_query(
        "SELECT user_id FROM remote_app_acl WHERE app_id = %(aid)s ORDER BY user_id",
        {"aid": app_id},
    )
    return {"app_id": app_id, "user_ids": [int(r["user_id"]) for r in rows]}


@router.put("/apps/{app_id}/acl")
def update_app_acl(
    app_id: int,
    req: AppAclUpdateRequest,
    request: Request,
    admin: UserInfo = Depends(require_admin),
):
    """覆盖式设置某应用授权的用户列表（校验普通用户不可授权管理员桌面，P5 Fail-Closed）。"""
    app = db.execute_query(
        """
        SELECT id, name, remote_app, remote_app_args, security_mode, is_active
        FROM remote_app
        WHERE id = %(id)s AND is_active = 1
        """,
        {"id": app_id},
        fetch_one=True,
    )
    if not app:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "应用不存在或已禁用")
    _validate_app_security_config(app)

    user_ids = sorted(set(int(uid) for uid in req.user_ids))
    if user_ids:
        params = {f"u_{idx}": uid for idx, uid in enumerate(user_ids)}
        placeholders = ", ".join(f"%({k})s" for k in params)
        users = db.execute_query(
            f"SELECT id, username, is_admin FROM portal_user WHERE id IN ({placeholders}) AND is_active = 1",
            params,
        )
        if len(users) != len(user_ids):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "存在不存在或已禁用的用户")
        if app.get("security_mode") == "admin_desktop":
            non_admins = [str(u["username"]) for u in users if not _coerce_bool_flag(u.get("is_admin"))]
            if non_admins:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    f"普通用户不能授权管理员桌面: {', '.join(non_admins)}",
                )

    with db.transaction() as conn:
        db.execute_update(
            "DELETE FROM remote_app_acl WHERE app_id = %(aid)s",
            {"aid": app_id},
            conn=conn,
        )
        for uid in user_ids:
            db.execute_update(
                "INSERT IGNORE INTO remote_app_acl (user_id, app_id) VALUES (%(uid)s, %(aid)s)",
                {"uid": uid, "aid": app_id},
                conn=conn,
            )

    _emit_admin_event(
        AppAclMutatedEvent(
            app_id=app_id,
            app_name=str(app["name"]),
            user_ids=tuple(user_ids),
            actor_id=admin.user_id,
            actor_username=admin.username,
            ip_address=get_client_ip(request),
        )
    )
    return {"app_id": app_id, "user_ids": user_ids}


# ============================================
# 审计日志
# ============================================

@router.get("/audit-logs", response_model=PaginatedResponse)
def get_audit_logs(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    username: Optional[str] = Query(default=None),
    action: Optional[str] = Query(default=None),
    date_start: Optional[str] = Query(default=None, description="YYYY-MM-DD"),
    date_end: Optional[str] = Query(default=None, description="YYYY-MM-DD"),
    admin: UserInfo = Depends(require_admin),
):
    """分页查询审计日志"""
    where_parts = []
    params = {}

    if username:
        where_parts.append("username = %(username)s")
        params["username"] = username
    if action:
        where_parts.append("action = %(action)s")
        params["action"] = action
    if date_start:
        where_parts.append("created_at >= %(date_start)s")
        params["date_start"] = date_start
    if date_end:
        where_parts.append("created_at < DATE_ADD(%(date_end)s, INTERVAL 1 DAY)")
        params["date_end"] = date_end

    where_clause = " AND ".join(where_parts) if where_parts else "1=1"

    # 总数
    count_row = db.execute_query(
        f"SELECT COUNT(*) AS cnt FROM audit_log WHERE {where_clause}", params, fetch_one=True,
    )
    total = count_row["cnt"] if count_row else 0

    # 分页数据
    offset = (page - 1) * page_size
    params["limit"] = page_size
    params["offset"] = offset
    items = db.execute_query(
        f"""
        SELECT id, user_id, username, action, target_type, target_id,
               target_name, detail, ip_address, created_at
        FROM audit_log
        WHERE {where_clause}
        ORDER BY id DESC
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    )

    # datetime 序列化
    for item in items:
        if item.get("created_at"):
            item["created_at"] = str(item["created_at"])

    return PaginatedResponse(items=items, total=total, page=page, page_size=page_size)
