"""
FastAPI 路由 - RemoteApp 门户 API
"""

import logging
import os
import re
import uuid
from pathlib import Path
from typing import Any, List
from urllib.parse import urlsplit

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
from backend.launch_strategies import (
    AUTO_LEGACY_REMOTE_APP_DIRS,
    LaunchContext,
    launch_policy_registry,
    resolve_transfer_policy as _resolve_transfer_policy,
)
from backend.resource_pool_service import ResourcePoolService
from backend.vscode_policy_service import VscodePolicyError
from backend.auth import get_current_user
from backend.audit import log_action
from backend.request_utils import get_client_ip

logger = logging.getLogger(__name__)

_RDP_LABEL_BAD_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
_AUTO_REMOTE_APP_DIRS = set(AUTO_LEGACY_REMOTE_APP_DIRS)
_CLIENT_NAME_MAX_LENGTH = 31
_DRIVE_NAME_MAX_LENGTH = 64
_DEFAULT_CLIENT_NAME = "Workspace"
_USER_SPACE_LABEL = "UserSpace"
_LEGACY_USER_SPACE_LABEL = "用户空间"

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
    if not candidate or candidate in {_USER_SPACE_LABEL, _LEGACY_USER_SPACE_LABEL}:
        return _DEFAULT_CLIENT_NAME
    return _build_compatible_rdp_label(
        candidate,
        fallback=_DEFAULT_CLIENT_NAME,
        max_length=_CLIENT_NAME_MAX_LENGTH,
    )


def _build_rdp_drive_name(drive_label: object = _USER_SPACE_LABEL) -> str:
    """生成纯 ASCII RDPDR 共享名，避免 CAE/ANSI 软件中文路径乱码。"""
    candidate = str(drive_label or "").strip()
    if candidate == _LEGACY_USER_SPACE_LABEL:
        return _USER_SPACE_LABEL
    return _build_compatible_rdp_label(
        candidate,
        fallback=_USER_SPACE_LABEL,
        max_length=_DRIVE_NAME_MAX_LENGTH,
    )


def _resolve_userapp_rds_template() -> dict[str, Any] | None:
    """解析自研 win_exe 运行所用的 Windows RDS 宿主模板（环境变量优先，缺省回退首个启用 RDP 节点）。"""
    env_host = os.environ.get("PORTAL_USERAPP_RDS_HOST", "").strip()
    if env_host:
        return {
            "hostname": env_host,
            "port": int(os.environ.get("PORTAL_USERAPP_RDS_PORT", "3389") or 3389),
            "rdp_username": os.environ.get("PORTAL_USERAPP_RDS_USERNAME", ""),
            "rdp_password": os.environ.get("PORTAL_USERAPP_RDS_PASSWORD", ""),
            "domain": os.environ.get("PORTAL_USERAPP_RDS_DOMAIN", ""),
            "security": os.environ.get("PORTAL_USERAPP_RDS_SECURITY", "nla") or "nla",
            "ignore_cert": True,
            "disable_gfx": 1,
            "resize_method": "display-update",
            "enable_wallpaper": 0,
            "enable_font_smoothing": 1,
            "disable_copy": 0,
            "disable_paste": 0,
            "enable_audio": 1,
        }
    try:
        row = db.execute_query(
            """
            SELECT hostname, port, rdp_username, rdp_password, domain, security,
                   ignore_cert, color_depth, disable_gfx, resize_method,
                   enable_wallpaper, enable_font_smoothing,
                   disable_copy, disable_paste, enable_audio,
                   timezone, keyboard_layout
            FROM remote_app
            WHERE is_active = 1 AND (protocol IS NULL OR LOWER(protocol) = 'rdp')
            ORDER BY id ASC
            LIMIT 1
            """,
            fetch_one=True,
        )
        return row if isinstance(row, dict) and row.get("hostname") else None
    except Exception:
        return None


def resolve_remote_session_external_url(scheme: str, host: str) -> str:
    """按当前请求域名动态拼装远程会话入口 URL，路径跟随外部配置（默认 /remote-session）。"""
    clean_host = (host or "").strip()
    if not clean_host or any(ch in clean_host for ch in ("\r", "\n", "/", "\\", " ")):
        return ""
    raw_scheme = (scheme or "http").strip().lower()
    clean_scheme = raw_scheme if raw_scheme in {"http", "https"} else "http"
    configured_path = urlsplit(str(CONFIG.get("guacamole", {}).get("external_url") or "")).path.rstrip("/")
    if (
        any(ch in configured_path for ch in ("\r", "\n", "\\"))
        or ".." in configured_path.split("/")
        or configured_path.startswith("//")
    ):
        configured_path = ""
    session_path = configured_path or "/remote-session"
    if not session_path.startswith("/"):
        session_path = f"/{session_path}"
    return f"{clean_scheme}://{clean_host}{session_path}"


def resolve_portal_package_base_url(
    *,
    request_scheme: str | None = None,
    request_host: str | None = None,
) -> str:
    """解析 Windows RDS 宿主回连门户拉取应用包的基准 URL。"""
    env_base = os.environ.get("PORTAL_INTERNAL_BASE_URL", "").strip().rstrip("/")
    if env_base:
        return env_base
    if request_host:
        scheme = (request_scheme or "http").strip() or "http"
        return f"{scheme}://{request_host.strip()}"
    ext_url = str(CONFIG.get("guacamole", {}).get("external_url") or "").strip()
    if ext_url:
        parsed = urlsplit(ext_url)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    return ""


def _build_win_exe_runner_args(
    *,
    app_code: str,
    version: str,
    entry_file: str,
    sha256: str | None = None,
    package_url: str | None = None,
    package_format: str = "exe",
    safe_args: str = "",
    task_id: str | None = None,
    sdk_endpoint: str | None = None,
    app_token: str | None = None,
) -> str:
    parts = [
        f"--app-code {app_code}",
        f"--version {version}",
        f'--entry "{entry_file}"',
    ]
    if sha256:
        parts.append(f"--sha256 {sha256}")
    if package_url:
        parts.append(f"--package-url {package_url}")
        if package_format in {"exe", "zip"}:
            parts.append(f"--package-format {package_format}")
    if safe_args:
        parts.append(f'--args "{safe_args}"')
    if task_id:
        parts.append(f"--task-id {task_id}")
    if sdk_endpoint:
        parts.append(f"--sdk-endpoint {sdk_endpoint}")
    if app_token:
        parts.append(f"--app-token {app_token}")
    return " ".join(parts)


def build_user_win_exe_connection(
    *,
    user_id: int,
    app_id: int,
    app_code: str,
    version: str,
    entry_file: str,
    sha256: str | None = None,
    package_url: str | None = None,
    package_format: str = "exe",
    safe_args: str = "",
    task_id: str | None = None,
    sdk_endpoint: str | None = None,
    app_token: str | None = None,
    rds_template: dict[str, Any] | None = None,
    node_id: int | None = None,
    connection_name_override: str | None = None,
) -> tuple[str, dict[str, Any], str]:
    """按 P4/P6/P7 规则将自研 win_exe 装配为 ||portal-userapp-runner Guacamole 连接。"""
    template = rds_template or _resolve_userapp_rds_template()
    if not template or not template.get("hostname"):
        raise ValueError("尚未配置 Windows RemoteApp 运行节点，无法启动 .exe 应用")

    guacamole_cfg = CONFIG.get("guacamole", {})
    drive_cfg = guacamole_cfg.get("drive", {})
    client_name = _build_rdp_client_name(guacamole_cfg.get("client_name", _DEFAULT_CLIENT_NAME))
    drive_enabled = drive_cfg.get("enabled", False)
    drive_name = _build_rdp_drive_name(drive_cfg.get("name", _USER_SPACE_LABEL))
    drive_base = drive_cfg.get("base_path", "/drive")
    drive_create = drive_cfg.get("create_path", True)
    drive_disable_download = bool(drive_cfg.get("disable_download", False))
    drive_disable_upload = bool(drive_cfg.get("disable_upload", False))
    user_drive_path = f"{drive_base}/portal_u{user_id}" if drive_enabled else ""

    runner_args = _build_win_exe_runner_args(
        app_code=app_code,
        version=version,
        entry_file=entry_file,
        sha256=sha256,
        package_url=package_url,
        package_format=package_format,
        safe_args=safe_args,
        task_id=task_id,
        sdk_endpoint=sdk_endpoint,
        app_token=app_token,
    )
    pseudo_app = {
        **template,
        "remote_app": "||portal-userapp-runner",
        "remote_app_dir": r"C:\Users\Public\Documents",
        "remote_app_args": runner_args,
        "security_mode": "user_app_remoteapp",
    }
    strategy = launch_policy_registry.get("user_app_remoteapp")
    resolved = strategy.resolve_launch(
        pseudo_app,
        LaunchContext(
            user_id=user_id,
            drive_name=drive_name,
            drive_enabled=drive_enabled,
            user_drive_path=user_drive_path,
            global_disable_download=drive_disable_download,
            global_disable_upload=drive_disable_upload,
        ),
    )
    connection_name = connection_name_override or (f"userapp_{app_id}_n{int(node_id)}" if node_id else f"userapp_{app_id}")
    conn = GuacamoleCrypto.build_rdp_connection(
        name=connection_name,
        hostname=template["hostname"],
        port=int(template.get("port") or 3389),
        username=template.get("rdp_username") or "",
        password=template.get("rdp_password") or "",
        domain=template.get("domain") or "",
        security=template.get("security") or "nla",
        ignore_cert=bool(template.get("ignore_cert", True)),
        client_name=client_name,
        remote_app=resolved.remote_app,
        remote_app_dir=resolved.remote_app_dir,
        remote_app_args=resolved.remote_app_args,
        enable_drive=drive_enabled,
        drive_name=drive_name,
        drive_path=user_drive_path,
        create_drive_path=drive_create,
        disable_download=resolved.disable_download,
        disable_upload=resolved.disable_upload,
        color_depth=template.get("color_depth"),
        disable_gfx=bool(template.get("disable_gfx", 1)),
        resize_method=template.get("resize_method") or "display-update",
        enable_wallpaper=bool(template.get("enable_wallpaper", 0)),
        enable_font_smoothing=bool(template.get("enable_font_smoothing", 1)),
        disable_copy=resolved.disable_copy,
        disable_paste=resolved.disable_paste,
        enable_audio=resolved.enable_audio,
        enable_audio_input=resolved.enable_audio_input,
        enable_printing=resolved.enable_printing,
        timezone=template.get("timezone") or None,
        keyboard_layout=template.get("keyboard_layout") or None,
    )
    return connection_name, conn, str(template["hostname"])


def _append_published_win_exe_connections(user_id: int, connections: dict[str, Any]) -> None:
    """将用户可见的已上架 win_exe 应用并入同一 Guacamole token，保证与商业软件双标签共存（P4）。"""
    try:
        rows = db.execute_query(
            """
            SELECT a.id, a.app_code, a.visibility, a.owner_user_id,
                   u_owner.department AS owner_department,
                   pv.version, pv.entry_file, pv.package_sha256, pv.package_rel_path, pv.form_config_json
            FROM catalog_app a
            JOIN catalog_app_version pv ON pv.id = a.published_version_id
            LEFT JOIN portal_user u_owner ON u_owner.id = a.owner_user_id
            WHERE a.runtime_kind = 'win_exe'
              AND a.review_status = 'published'
              AND a.is_active = 1
              AND pv.entry_file IS NOT NULL
            """,
        ) or []
        if not rows:
            return
        user_row = db.execute_query(
            "SELECT is_admin, department FROM portal_user WHERE id = %(uid)s LIMIT 1",
            {"uid": user_id},
            fetch_one=True,
        ) or {}
        is_admin = bool(user_row.get("is_admin"))
        user_dept = str(user_row.get("department") or "").strip()
        from backend.admin_execution_node_router import execution_node_service
        from backend.user_app_router import create_runtime_package_token
        from backend.user_app_service import get_app_packages_root

        ready_win_nodes: list[tuple[int | None, dict[str, Any]]] = []
        try:
            for node in execution_node_service.list_nodes(os_type="windows"):
                if node.get("status") != "active" or not node.get("runner_ready"):
                    continue
                tpl = execution_node_service.get_rdp_template(int(node["id"]))
                if tpl and tpl.get("hostname"):
                    ready_win_nodes.append((int(node["id"]), tpl))
        except Exception:
            ready_win_nodes = []

        if not ready_win_nodes:
            fallback_tpl = _resolve_userapp_rds_template()
            if not fallback_tpl:
                return
            ready_win_nodes = [(None, fallback_tpl)]

        portal_pkg_base = resolve_portal_package_base_url()
        packages_root = get_app_packages_root()
        for row in rows:
            vis = str(row.get("visibility") or "public")
            owner_id = int(row.get("owner_user_id") or 0)
            if not is_admin and owner_id != user_id:
                if vis == "private":
                    continue
                if vis == "department" and (not user_dept or user_dept != str(row.get("owner_department") or "").strip()):
                    continue
            import json
            raw_cfg = row.get("form_config_json")
            cfg = json.loads(raw_cfg) if isinstance(raw_cfg, str) and raw_cfg else (raw_cfg if isinstance(raw_cfg, dict) else {})
            pkg_sha = str(row.get("package_sha256") or "").strip().lower() or None
            pkg_rel = str(row.get("package_rel_path") or "").strip()
            pkg_format = "zip" if (pkg_rel and (packages_root / pkg_rel / ".portal_bundle.zip").is_file()) else "exe"
            pkg_url = None
            if portal_pkg_base and pkg_sha:
                pkg_tok = create_runtime_package_token(str(row["app_code"]), str(row["version"]), pkg_sha)
                pkg_url = f"{portal_pkg_base}/api/user-apps/runtime-packages/{pkg_tok}/{row['app_code']}/{row['version']}"
            for idx, (nid, tpl) in enumerate(ready_win_nodes):
                try:
                    _, conn, _ = build_user_win_exe_connection(
                        user_id=user_id,
                        app_id=int(row["id"]),
                        app_code=str(row["app_code"]),
                        version=str(row["version"]),
                        entry_file=str(row["entry_file"]),
                        sha256=pkg_sha,
                        package_url=pkg_url,
                        package_format=pkg_format,
                        safe_args=str(cfg.get("safe_args_template") or ""),
                        rds_template=tpl,
                        node_id=nid,
                    )
                    connections.update(conn)
                    if idx == 0 and nid is not None:
                        _, alias_conn, _ = build_user_win_exe_connection(
                            user_id=user_id,
                            app_id=int(row["id"]),
                            app_code=str(row["app_code"]),
                            version=str(row["version"]),
                            entry_file=str(row["entry_file"]),
                            sha256=pkg_sha,
                            package_url=pkg_url,
                            package_format=pkg_format,
                            safe_args=str(cfg.get("safe_args_template") or ""),
                            rds_template=tpl,
                            connection_name_override=f"userapp_{int(row['id'])}",
                        )
                        connections.update(alias_conn)
                except Exception as exc:
                    logger.warning("跳过无效自研 win_exe 连接: app_id=%s node=%s reason=%s", row.get("id"), nid, exc)
    except Exception:
        return


def build_user_linux_bin_connection(
    *,
    user_id: int,
    app_id: int,
    ui_mode: str,
    proxy_host: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """为自研 linux_bin 交互式应用（gui_vnc / tui_ssh）装配固定槽位 Guacamole 连接（遵循 P4）。"""
    from backend.auth import JWT_SECRET
    from backend.vnc_proxy_router import derive_linux_session_password, fixed_proxy_port

    host = (proxy_host or os.environ.get("PORTAL_LINUX_PROXY_HOST", "portal-backend")).strip() or "portal-backend"
    connection_name = f"linuxapp_{int(app_id)}"
    password = derive_linux_session_password(str(JWT_SECRET), user_id, app_id)
    if ui_mode == "tui_ssh":
        port = fixed_proxy_port("ssh", user_id, app_id)
        conn = GuacamoleCrypto.build_ssh_connection(
            name=connection_name,
            hostname=host,
            port=port,
            username="simuser",
            password=password,
        )
    else:
        port = fixed_proxy_port("vnc", user_id, app_id)
        conn = GuacamoleCrypto.build_vnc_connection(
            name=connection_name,
            hostname=host,
            port=port,
            password=password,
        )
    return connection_name, conn


def _append_published_linux_bin_connections(user_id: int, connections: dict[str, Any]) -> None:
    """将用户可见的已上架交互式 linux_bin 应用并入同一 Guacamole token（遵循 P4）。"""
    try:
        rows = db.execute_query(
            """
            SELECT a.id, a.visibility, a.owner_user_id,
                   u_owner.department AS owner_department,
                   pv.form_config_json
            FROM catalog_app a
            JOIN catalog_app_version pv ON pv.id = a.published_version_id
            LEFT JOIN portal_user u_owner ON u_owner.id = a.owner_user_id
            WHERE a.runtime_kind = 'linux_bin'
              AND a.review_status = 'published'
              AND a.is_active = 1
              AND pv.entry_file IS NOT NULL
            """
        ) or []
        if not rows:
            return
        user_row = db.execute_query(
            "SELECT is_admin, department FROM portal_user WHERE id = %(uid)s LIMIT 1",
            {"uid": user_id},
            fetch_one=True,
        ) or {}
        is_admin = bool(user_row.get("is_admin"))
        user_dept = str(user_row.get("department") or "").strip()
        import json
        for row in rows:
            vis = str(row.get("visibility") or "public")
            owner_id = int(row.get("owner_user_id") or 0)
            if not is_admin and owner_id != user_id:
                if vis == "private":
                    continue
                if vis == "department" and (not user_dept or user_dept != str(row.get("owner_department") or "").strip()):
                    continue
            raw_cfg = row.get("form_config_json")
            cfg = json.loads(raw_cfg) if isinstance(raw_cfg, str) and raw_cfg else (raw_cfg if isinstance(raw_cfg, dict) else {})
            ui_mode = str(cfg.get("ui_mode") or "gui_vnc")
            if ui_mode not in {"gui_vnc", "tui_ssh"}:
                continue
            _, conn = build_user_linux_bin_connection(
                user_id=user_id,
                app_id=int(row["id"]),
                ui_mode=ui_mode,
            )
            connections.update(conn)
    except Exception:
        return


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
    for app in apps:
        connection_name = f"app_{app['id']}"
        # Per-user 隔离: /drive/portal_u{user_id}
        user_drive_path = f"{drive_base}/portal_u{user_id}" if drive_enabled else ""
        try:
            security_mode = str(app.get("security_mode") or "restricted_remoteapp")
            strategy = launch_policy_registry.get(security_mode)
            resolved = strategy.resolve_launch(
                app,
                LaunchContext(
                    user_id=user_id,
                    drive_name=drive_name,
                    drive_enabled=drive_enabled,
                    user_drive_path=user_drive_path,
                    global_disable_download=drive_disable_download,
                    global_disable_upload=drive_disable_upload,
                ),
            )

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
                remote_app=resolved.remote_app,
                remote_app_dir=resolved.remote_app_dir,
                remote_app_args=resolved.remote_app_args,
                enable_drive=drive_enabled,
                drive_name=drive_name,
                drive_path=user_drive_path,
                create_drive_path=drive_create,
                disable_download=resolved.disable_download,
                disable_upload=resolved.disable_upload,
                color_depth=app.get("color_depth"),
                disable_gfx=bool(app.get("disable_gfx", 1)),
                resize_method=app.get("resize_method") or "display-update",
                enable_wallpaper=bool(app.get("enable_wallpaper", 0)),
                enable_font_smoothing=bool(app.get("enable_font_smoothing", 1)),
                disable_copy=resolved.disable_copy,
                disable_paste=resolved.disable_paste,
                enable_audio=resolved.enable_audio,
                enable_audio_input=resolved.enable_audio_input,
                enable_printing=resolved.enable_printing,
                timezone=app.get("timezone") or None,
                keyboard_layout=app.get("keyboard_layout") or None,
            )
            connections.update(conn)
        except (VscodePolicyError, ValueError, TypeError, KeyError, UnicodeError) as exc:
            errors[connection_name] = str(exc)
            logger.warning("跳过无效受限连接: app_id=%s reason=%s", app.get("id"), exc)
    _append_published_win_exe_connections(user_id, connections)
    _append_published_linux_bin_connections(user_id, connections)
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

    # 构建该用户所有可用成员的连接参数；token 继续按用户复用
    connection_name = str(decision["connection_name"])
    connections, connection_errors = _build_all_connections_with_errors(user.user_id)
    if connection_name not in connections:
        failure_reason = connection_errors.get(connection_name, "连接构建异常")
        pool_service.mark_runtime_launch_failure(int(decision["member_app_id"]), failure_reason)
        if decision.get("queue_id"):
            pool_service.requeue_after_launch_failure(
                queue_id=int(decision["queue_id"]),
                last_error=failure_reason,
            )
        client_ip = get_client_ip(request)
        log_action(
            user_id=user.user_id,
            username=user.username,
            action="launch_blocked_by_security_policy",
            target_type="app",
            target_id=int(decision["member_app_id"]),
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
    host = (
        request.headers.get("host")
        or request.headers.get("x-forwarded-host", "").split(",")[0].strip()
    )
    scheme = (request.headers.get("x-forwarded-proto", "http").split(",")[0].strip() or "http")
    dynamic_external_url = resolve_remote_session_external_url(scheme, host)

    guac_username = f"portal_u{user.user_id}"
    try:
        redirect_url = await guac_service.launch_connection(
            username=guac_username,
            connections=connections,
            target_connection_name=connection_name,
            external_url=dynamic_external_url,
        )
    except Exception as exc:
        pool_service.mark_runtime_launch_failure(int(decision["member_app_id"]), str(exc))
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
    client_ip = get_client_ip(request)
    log_action(
        user_id=user.user_id, username=user.username, action="launch_app",
        target_type="app",
        target_id=int(decision["member_app_id"]),
        target_name=str(decision["requested_app_name"]),
        ip_address=client_ip,
    )

    # 6. 创建活跃会话记录 (实时监控 + 资源池占用)
    session_id = str(uuid.uuid4())
    try:
        inserted = db.execute_update(
            """
            INSERT INTO active_session (session_id, user_id, app_id, pool_id, queue_id, last_activity_at)
            VALUES (%(sid)s, %(uid)s, %(aid)s, %(pid)s, %(qid)s, NOW())
            """,
            {
                "sid": session_id,
                "uid": user.user_id,
                "aid": int(decision["member_app_id"]),
                "pid": decision.get("session_pool_id"),
                "qid": decision.get("queue_id"),
            },
        )
        if inserted <= 0:
            raise RuntimeError("active_session 未写入")
    except Exception as exc:
        pool_service.mark_runtime_launch_failure(int(decision["member_app_id"]), str(exc))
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

    pool_service.mark_runtime_launch_success(int(decision["member_app_id"]))

    if decision.get("queue_id"):
        pool_service.mark_queue_fulfilled(
            queue_id=int(decision["queue_id"]),
            assigned_app_id=int(decision["member_app_id"]),
        )

    return LaunchOrQueueResponse(
        status="started",
        redirect_url=redirect_url,
        connection_name=connection_name,
        session_id=session_id,
        pool_id=decision.get("pool_id"),
        queue_id=int(decision.get("queue_id") or 0),
    )
