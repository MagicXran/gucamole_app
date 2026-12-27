"""
FastAPI 路由 - RemoteApp 门户 API
"""

import logging
import re
import uuid
from typing import List

from fastapi import APIRouter, Body, Depends, HTTPException, Request, status

from backend.database import db, CONFIG
from backend.models import (
    LaunchOrQueueResponse,
    LaunchQueueConsumeRequest,
    QueueStatusResponse,
    ResourcePoolCardResponse,
    UserInfo,
)
from backend.guacamole_crypto import GuacamoleCrypto
from backend.guacamole_service import GuacamoleService
from backend.resource_pool_service import ResourcePoolService
from backend.vscode_policy_service import (
    VscodePolicyError,
    build_vscode_arguments,
    profile_from_row,
    validate_restricted_arguments,
)
from backend.auth import get_current_user
from backend.audit import log_action

logger = logging.getLogger(__name__)

_RDP_LABEL_BAD_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
_AUTO_REMOTE_APP_DIRS = {
    r"\\tsclient\GuacDrive",
    r"\\tsclient\用户数据目录",
    r"\\tsclient\UserFiles",
    r"\\tsclient\用户空间",
}
_CLIENT_NAME_MAX_LENGTH = 31
_DRIVE_NAME_MAX_LENGTH = 64
_DEFAULT_CLIENT_NAME = "Workspace"
_USER_SPACE_LABEL = "用户空间"

router = APIRouter(
    prefix=CONFIG["api"]["prefix"],
    tags=["remote-apps"],
)

# 初始化 Guacamole 服务
_guac_cfg = CONFIG["guacamole"]
guac_service = GuacamoleService(
    secret_key_hex=_guac_cfg["json_secret_key"],
    internal_url=_guac_cfg["internal_url"],
    external_url=_guac_cfg["external_url"],
    expire_minutes=_guac_cfg["token_expire_minutes"],
    db=db,
)
pool_service = ResourcePoolService(db=db)


def _resolve_transfer_policy(override_value, global_value: bool) -> bool:
    """解析 tri-state 传输策略：NULL=继承, 1=禁用, 0=允许。"""
    if override_value is None:
        return bool(global_value)
    if isinstance(override_value, str):
        value = override_value.strip().lower()
        if value in ("", "null", "none"):
            return bool(global_value)
        if value in ("1", "true"):
            return True
        if value in ("0", "false"):
            return False
    return bool(override_value)


def _build_compatible_rdp_label(
    label: object,
    *,
    fallback: str,
    max_length: int,
) -> str:
    """清理自定义 RDP 标签；固定中文回退值由定制 guacd 提供兼容。"""
    candidate = str(label or fallback).strip()
    safe_name = _RDP_LABEL_BAD_CHARS.sub("_", candidate).strip("._-")
    safe_name = safe_name[:max_length].rstrip("._-")
    return safe_name or fallback


def _build_rdp_client_name(client_label: object = _DEFAULT_CLIENT_NAME) -> str:
    """生成稳定 ASCII RDP 客户端名，避免 Windows 组合标题乱码。"""
    candidate = str(client_label or "").strip()
    if not candidate or candidate == _USER_SPACE_LABEL:
        return _DEFAULT_CLIENT_NAME
    return _build_compatible_rdp_label(
        candidate,
        fallback=_DEFAULT_CLIENT_NAME,
        max_length=_CLIENT_NAME_MAX_LENGTH,
    )


def _build_rdp_drive_name(drive_label: object = _USER_SPACE_LABEL) -> str:
    """生成用户可见 RDPDR 共享名；中文仅允许固定的兼容标签。"""
    if str(drive_label or "").strip() == _USER_SPACE_LABEL:
        if len(_USER_SPACE_LABEL.encode("utf-8")) <= _DRIVE_NAME_MAX_LENGTH:
            return _USER_SPACE_LABEL
    return _build_compatible_rdp_label(
        drive_label,
        fallback=_USER_SPACE_LABEL,
        max_length=_DRIVE_NAME_MAX_LENGTH,
    )


def _build_all_connections_with_errors(user_id: int) -> tuple[dict, dict[str, str]]:
    """查询该用户所有可用应用，构建完整的 connections dict。

    将所有应用打包到一个 token 中，确保同一用户的所有标签
    共享同一个 Guacamole session（解决 localStorage 多标签冲突）。
    """
    query = """
        SELECT a.id, a.hostname, a.port, a.rdp_username, a.rdp_password,
               a.domain, a.security, a.ignore_cert,
               a.remote_app, a.remote_app_dir, a.remote_app_args,
               a.color_depth, a.disable_gfx, a.resize_method,
               a.enable_wallpaper, a.enable_font_smoothing,
               a.disable_copy, a.disable_paste,
               a.enable_audio, a.enable_audio_input,
               a.enable_printing, a.disable_download, a.disable_upload,
               a.timezone, a.keyboard_layout,
               a.security_mode, a.vscode_control_profile_id,
               vcp.id AS vcp_id,
               vcp.profile_key AS vcp_profile_key,
               vcp.display_name AS vcp_display_name,
               vcp.description AS vcp_description,
               vcp.policy_version AS vcp_policy_version,
               vcp.is_active AS vcp_is_active,
               vcp.revision AS vcp_revision,
               vcp.permissions_json AS vcp_permissions_json,
               vcp.allowed_shells_json AS vcp_allowed_shells_json,
               vcp.allowed_tools_json AS vcp_allowed_tools_json,
               vcp.allowed_debuggers_json AS vcp_allowed_debuggers_json,
               vcp.allowed_extensions_json AS vcp_allowed_extensions_json,
               vcp.allowed_network_targets_json AS vcp_allowed_network_targets_json,
               vcp.user_data_root AS vcp_user_data_root,
               vcp.extensions_root AS vcp_extensions_root,
               vcp.default_workspace_template AS vcp_default_workspace_template,
               vcp.created_at AS vcp_created_at,
               vcp.updated_at AS vcp_updated_at
        FROM remote_app a
        JOIN remote_app_acl acl ON a.id = acl.app_id
        JOIN portal_user u ON u.id = acl.user_id
        LEFT JOIN vscode_control_profile vcp ON vcp.id = a.vscode_control_profile_id
        WHERE acl.user_id = %(user_id)s
          AND a.is_active = 1
          AND (a.security_mode <> 'admin_desktop' OR u.is_admin = 1)
    """
    apps = db.execute_query(query, {"user_id": user_id})

    # Drive redirection 全局配置
    guacamole_cfg = CONFIG.get("guacamole", {})
    webrtc_cfg = CONFIG.get("webrtc") or {}
    drive_cfg = guacamole_cfg.get("drive", {})
    client_name = _build_rdp_client_name(
        guacamole_cfg.get("client_name", _DEFAULT_CLIENT_NAME)
    )
    drive_enabled = drive_cfg.get("enabled", False)
    drive_name = _build_rdp_drive_name(drive_cfg.get("name", _USER_SPACE_LABEL))
    drive_base = drive_cfg.get("base_path", "/drive")
    drive_create = drive_cfg.get("create_path", True)
    drive_disable_download = bool(drive_cfg.get("disable_download", False))
    drive_disable_upload = bool(drive_cfg.get("disable_upload", False))

    connections = {}
    errors: dict[str, str] = {}
    from backend.webrtc_router import is_sidecar_mapped_alias
    for app in apps:
        connection_name = f"app_{app['id']}"
        # Per-user 隔离: /drive/portal_u{user_id}
        user_drive_path = f"{drive_base}/portal_u{user_id}" if drive_enabled else ""
        try:
            security_mode = str(app.get("security_mode") or "restricted_remoteapp")
            remote_app = str(app.get("remote_app") or "").strip()
            remote_app_dir = str(app.get("remote_app_dir") or "").strip()
            remote_app_args = str(app.get("remote_app_args") or "")
            if security_mode in {"restricted_remoteapp", "restricted_vscode"} and not remote_app:
                raise VscodePolicyError("受限模式缺少 remote_app，已阻止完整桌面回退")
            if remote_app and drive_enabled and (
                not remote_app_dir or remote_app_dir in _AUTO_REMOTE_APP_DIRS
            ):
                remote_app_dir = f"\\\\tsclient\\{drive_name}"

            app_disable_download = _resolve_transfer_policy(app.get("disable_download"), drive_disable_download)
            app_disable_upload = _resolve_transfer_policy(app.get("disable_upload"), drive_disable_upload)
            disable_copy = bool(app.get("disable_copy", 0))
            disable_paste = bool(app.get("disable_paste", 0))
            enable_audio = bool(app.get("enable_audio", 1))
            enable_audio_input = bool(app.get("enable_audio_input", 0))
            enable_printing = bool(app.get("enable_printing", 0))

            if security_mode == "restricted_remoteapp":
                remote_app_args = validate_restricted_arguments(remote_app_args)
                disable_copy = True
                disable_paste = True
                app_disable_download = True
                app_disable_upload = True
                enable_audio_input = False
                enable_printing = False
            elif security_mode == "restricted_vscode":
                if not app.get("vcp_id"):
                    raise VscodePolicyError("受限 VSCode 未绑定控制策略")
                validate_restricted_arguments(remote_app_args, allow_user_id=True)
                profile = profile_from_row(app, prefix="vcp_")
                remote_app_args = build_vscode_arguments(
                    profile,
                    user_id,
                    drive_name=drive_name,
                )
                permissions = profile["permissions"]
                disable_copy = not permissions["copy_remote_to_local"]
                disable_paste = not permissions["paste_local_to_remote"]
                app_disable_upload = not permissions["browser_upload"]
                app_disable_download = not permissions["browser_download"]
                enable_printing = permissions["printing"]
                enable_audio = permissions["audio_output"]
                enable_audio_input = permissions["audio_input"]
            elif security_mode != "admin_desktop":
                raise VscodePolicyError("未知安全模式")

            conn = GuacamoleCrypto.build_rdp_connection(
                name=connection_name,
                hostname=app["hostname"],
                port=app["port"],
                username=app.get("rdp_username") or "",
                password=app.get("rdp_password") or "",
                domain=app.get("domain") or "",
                security=app.get("security") or "nla",
                ignore_cert=bool(app.get("ignore_cert", True)),
                client_name=client_name,
                remote_app=remote_app,
                remote_app_dir=remote_app_dir,
                remote_app_args=remote_app_args,
                enable_drive=drive_enabled,
                drive_name=drive_name,
                drive_path=user_drive_path,
                create_drive_path=drive_create,
                disable_download=app_disable_download,
                disable_upload=app_disable_upload,
                color_depth=app.get("color_depth"),
                disable_gfx=bool(app.get("disable_gfx", 1)),
                resize_method=app.get("resize_method") or "display-update",
                enable_wallpaper=bool(app.get("enable_wallpaper", 0)),
                enable_font_smoothing=bool(app.get("enable_font_smoothing", 1)),
                disable_copy=disable_copy,
                disable_paste=disable_paste,
                enable_audio=enable_audio,
                enable_audio_input=enable_audio_input,
                enable_printing=enable_printing,
                timezone=app.get("timezone") or None,
                keyboard_layout=app.get("keyboard_layout") or None,
            )
            connections.update(conn)
            mapped_rtc_alias = is_sidecar_mapped_alias(remote_app, webrtc_cfg)
            if mapped_rtc_alias:
                rtc_conn = GuacamoleCrypto.build_rdp_connection(
                    name=f"{connection_name}_rtc",
                    hostname=app["hostname"],
                    port=app["port"],
                    username=app.get("rdp_username") or "",
                    password=app.get("rdp_password") or "",
                    domain=app.get("domain") or "",
                    security=app.get("security") or "nla",
                    ignore_cert=bool(app.get("ignore_cert", True)),
                    client_name=client_name,
                    remote_app=f"||{mapped_rtc_alias}",
                    remote_app_dir=f"\\\\tsclient\\{drive_name}" if drive_enabled else remote_app_dir,
                    remote_app_args="",
                    enable_drive=drive_enabled,
                    drive_name=drive_name,
                    drive_path=user_drive_path,
                    create_drive_path=drive_create,
                    disable_download=app_disable_download,
                    disable_upload=app_disable_upload,
                    color_depth=app.get("color_depth"),
                    disable_gfx=bool(app.get("disable_gfx", 1)),
                    resize_method=app.get("resize_method") or "display-update",
                    enable_wallpaper=bool(app.get("enable_wallpaper", 0)),
                    enable_font_smoothing=bool(app.get("enable_font_smoothing", 1)),
                    disable_copy=disable_copy,
                    disable_paste=disable_paste,
                    enable_audio=enable_audio,
                    enable_audio_input=enable_audio_input,
                    enable_printing=enable_printing,
                    timezone=app.get("timezone") or None,
                    keyboard_layout=app.get("keyboard_layout") or None,
                )
                connections.update(rtc_conn)
        except (VscodePolicyError, ValueError, TypeError, KeyError, UnicodeError) as exc:
            errors[connection_name] = str(exc)
            logger.warning("跳过无效受限连接: app_id=%s reason=%s", app.get("id"), exc)
    return connections, errors


def _build_all_connections(user_id: int) -> dict:
    connections, _ = _build_all_connections_with_errors(user_id)
    return connections


@router.get("/", response_model=List[ResourcePoolCardResponse])
def list_apps(user: UserInfo = Depends(get_current_user)):
    """获取当前用户可访问的启动卡片列表"""
    return pool_service.list_user_pools(user.user_id)


@router.get("/queue/{queue_id}", response_model=QueueStatusResponse)
def get_queue_status(
    queue_id: int,
    user: UserInfo = Depends(get_current_user),
):
    try:
        return pool_service.get_queue_status(queue_id=queue_id, user_id=user.user_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc))


@router.delete("/queue/{queue_id}", response_model=QueueStatusResponse)
def cancel_queue(
    queue_id: int,
    user: UserInfo = Depends(get_current_user),
):
    try:
        result = pool_service.cancel_queue(queue_id=queue_id, user_id=user.user_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc))
    from backend.monitor import dispatch_ready_queue_entries
    dispatch_ready_queue_entries()
    return result


@router.post("/launch/{app_id}", response_model=LaunchOrQueueResponse)
async def launch_app(
    app_id: int,
    request: Request,
    req: LaunchQueueConsumeRequest | None = Body(default=None),
    user: UserInfo = Depends(get_current_user),
):
    """启动资源池成员或进入排队。"""
    try:
        decision = pool_service.prepare_launch(
            user_id=user.user_id,
            requested_app_id=app_id,
            queue_id=req.queue_id if req else None,
        )
    except ValueError as exc:
        detail = str(exc)
        code = status.HTTP_403_FORBIDDEN if "无权访问" in detail else status.HTTP_409_CONFLICT
        raise HTTPException(code, detail)

    if decision["status"] != "started":
        return LaunchOrQueueResponse(
            status=str(decision["status"]),
            queue_id=int(decision.get("queue_id") or 0),
            position=int(decision.get("position") or 0),
            pool_id=decision.get("pool_id"),
        )

    # 构建该用户所有可用成员的连接参数；同时检查是否命中 WebRTC 3D 流化引擎
    member_app_id = int(decision["member_app_id"])
    connection_name = str(decision["connection_name"])
    app_meta = db.execute_query(
        """
        SELECT id, name, hostname, remote_app, remote_app_dir, remote_app_args,
               security_mode, disable_copy, disable_paste, disable_download, disable_upload,
               stream_engine, gpu_policy, allow_guac_fallback, stream_agent_id, max_fps, color_sampling
        FROM remote_app
        WHERE id = %(aid)s
        LIMIT 1
        """,
        {"aid": member_app_id},
        fetch_one=True,
    ) or {}

    stream_engine = str(app_meta.get("stream_engine") or "guacamole").strip().lower()
    allow_guac_fallback = bool(app_meta.get("allow_guac_fallback", 1))
    requested_mode = str(req.launch_mode if req else "auto").strip().lower()
    webrtc_cfg = CONFIG.get("webrtc") or {}
    webrtc_enabled = webrtc_cfg.get("enabled", True) is not False
    allow_all_trial = webrtc_cfg.get("allow_all_apps_trial") is True
    active_engine = "guacamole"
    active_tier: str | None = None
    fallback_notice = ""
    session_id = str(uuid.uuid4())
    redirect_url = ""

    try_enhanced = webrtc_enabled and (
        (requested_mode == "enhanced" and (allow_all_trial or stream_engine in ("webrtc", "auto")))
        or (requested_mode == "auto" and stream_engine in ("webrtc", "auto"))
    )

    if try_enhanced:
        from backend.webrtc_router import (
            TIER_GUACAMOLE_FALLBACK,
            StreamSessionBinding,
            is_sidecar_mapped_alias,
            managed_remoteapp_alias,
            signaling_hub,
        )
        agent = signaling_hub.resolve_agent(
            stream_agent_id=app_meta.get("stream_agent_id"),
            hostname=app_meta.get("hostname"),
        )
        raw_remote_app = str(app_meta.get("remote_app") or "").strip()
        sidecar_alias = managed_remoteapp_alias(raw_remote_app, webrtc_cfg)
        mapped_alias = is_sidecar_mapped_alias(raw_remote_app, webrtc_cfg)
        scoped_remoteapp = sidecar_alias is not None
        sidecar_connection_name = f"{connection_name}_rtc" if mapped_alias else connection_name
        if agent is not None or scoped_remoteapp:
            active_engine = "webrtc"
            active_tier = "CPU_WARP_SOFT" if scoped_remoteapp else agent.effective_tier
            drive_cfg = CONFIG.get("guacamole", {}).get("drive", {})
            disable_download = _resolve_transfer_policy(
                app_meta.get("disable_download"),
                bool(drive_cfg.get("disable_download", False)),
            )
            disable_upload = _resolve_transfer_policy(
                app_meta.get("disable_upload"),
                bool(drive_cfg.get("disable_upload", False)),
            )
            disable_copy = bool(app_meta.get("disable_copy", 0))
            disable_paste = bool(app_meta.get("disable_paste", 0))
            security_mode = str(app_meta.get("security_mode") or "restricted_remoteapp")
            if security_mode == "restricted_remoteapp":
                disable_copy = True
                disable_paste = True
                disable_download = True
                disable_upload = True
            signaling_hub.bind_session(
                StreamSessionBinding(
                    session_id=session_id,
                    user_id=user.user_id,
                    app_id=member_app_id,
                    agent_id=f"session_{session_id}" if scoped_remoteapp else agent.agent_id,
                    tier=active_tier,
                    policy={
                        "allow_clipboard_read": not disable_copy,
                        "allow_clipboard_write": not disable_paste,
                        "allow_upload": not disable_upload,
                        "allow_download": not disable_download,
                        "security_mode": security_mode,
                    },
                    app_launch={
                        "remoteapp_sidecar": scoped_remoteapp,
                        "sidecar_alias": sidecar_alias,
                        "sidecar_connection_name": sidecar_connection_name,
                        "app_id": member_app_id,
                        "app_name": str(app_meta.get("name") or decision["requested_app_name"]),
                        "remote_app": raw_remote_app,
                        "remote_app_dir": str(app_meta.get("remote_app_dir") or ""),
                        "remote_app_args": str(app_meta.get("remote_app_args") or ""),
                        "gpu_policy": str(app_meta.get("gpu_policy") or "preferred"),
                        "max_fps": int(app_meta.get("max_fps") or 60),
                        "color_sampling": str(app_meta.get("color_sampling") or "auto"),
                        "allow_guac_fallback": allow_guac_fallback,
                    },
                )
            )
            redirect_url = f"/stream.html?session_id={session_id}"
        elif stream_engine == "webrtc" and not allow_guac_fallback:
            failure_reason = "高清交互节点当前离线，且该应用已禁用极速直连回退"
            pool_service.mark_runtime_launch_failure(member_app_id, failure_reason)
            if decision.get("queue_id"):
                pool_service.requeue_after_launch_failure(
                    queue_id=int(decision["queue_id"]),
                    last_error=failure_reason,
                )
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=failure_reason)
        else:
            active_tier = TIER_GUACAMOLE_FALLBACK
            if requested_mode == "enhanced":
                fallback_notice = "当前应用节点暂未接入高清交互通道，已自动切换至极速直连模式"

    if active_engine == "guacamole":
        connections, connection_errors = _build_all_connections_with_errors(user.user_id)
        if connection_name not in connections:
            failure_reason = connection_errors.get(connection_name, "连接构建异常")
            pool_service.mark_runtime_launch_failure(member_app_id, failure_reason)
            if decision.get("queue_id"):
                pool_service.requeue_after_launch_failure(
                    queue_id=int(decision["queue_id"]),
                    last_error=failure_reason,
                )
            client_ip = request.client.host if request.client else "unknown"
            log_action(
                user_id=user.user_id,
                username=user.username,
                action="launch_blocked_by_security_policy",
                target_type="app",
                target_id=member_app_id,
                target_name=str(decision["requested_app_name"]),
                detail={"reason": failure_reason},
                ip_address=client_ip,
            )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=failure_reason,
            )

        # 4. 复用或创建 session → 拿 URL
        #    动态跟随请求的 Host，确保 redirect 指向客户端实际访问的地址
        host = request.headers.get("host") or request.headers.get("x-forwarded-host", "")
        scheme = request.headers.get("x-forwarded-proto", "http")
        dynamic_external_url = f"{scheme}://{host}/guacamole" if host else ""

        guac_username = f"portal_u{user.user_id}"
        try:
            redirect_url = await guac_service.launch_connection(
                username=guac_username,
                connections=connections,
                target_connection_name=connection_name,
                external_url=dynamic_external_url,
            )
        except Exception as exc:
            pool_service.mark_runtime_launch_failure(member_app_id, str(exc))
            if decision.get("queue_id"):
                pool_service.requeue_after_launch_failure(
                    queue_id=int(decision["queue_id"]),
                    last_error=str(exc),
                )
            logger.exception("启动 Guacamole 连接失败: app_id=%d", app_id)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="远程连接服务暂时不可用",
            )

    # 5. 审计: 启动应用
    client_ip = request.client.host if request.client else "unknown"
    log_action(
        user_id=user.user_id, username=user.username, action="launch_app",
        target_type="app",
        target_id=member_app_id,
        target_name=str(decision["requested_app_name"]),
        detail={"engine": active_engine, "tier": active_tier},
        ip_address=client_ip,
    )

    # 6. 创建活跃会话记录 (实时监控 + 资源池占用)
    try:
        inserted = db.execute_update(
            """
            INSERT INTO active_session
                (session_id, user_id, app_id, pool_id, queue_id, active_engine, active_tier, last_activity_at)
            VALUES (%(sid)s, %(uid)s, %(aid)s, %(pid)s, %(qid)s, %(engine)s, %(tier)s, NOW())
            """,
            {
                "sid": session_id,
                "uid": user.user_id,
                "aid": member_app_id,
                "pid": decision.get("session_pool_id"),
                "qid": decision.get("queue_id"),
                "engine": active_engine,
                "tier": active_tier,
            },
        )
        if inserted <= 0:
            raise RuntimeError("active_session 未写入")
    except Exception as exc:
        if active_engine == "webrtc":
            from backend.webrtc_router import signaling_hub
            signaling_hub.release_session(session_id)
        pool_service.mark_runtime_launch_failure(member_app_id, str(exc))
        logger.warning("插入 active_session 失败", exc_info=True)
        if decision.get("queue_id"):
            pool_service.requeue_after_launch_failure(
                queue_id=int(decision["queue_id"]),
                last_error=str(exc),
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="会话记录写入失败，请重试",
        )

    pool_service.mark_runtime_launch_success(member_app_id)

    if decision.get("queue_id"):
        pool_service.mark_queue_fulfilled(
            queue_id=int(decision["queue_id"]),
            assigned_app_id=member_app_id,
        )

    return LaunchOrQueueResponse(
        status="started",
        redirect_url=redirect_url,
        connection_name=connection_name,
        session_id=session_id,
        active_engine=active_engine,
        active_tier=active_tier,
        fallback_notice=fallback_notice,
        pool_id=decision.get("pool_id"),
        queue_id=int(decision.get("queue_id") or 0),
    )
