from __future__ import annotations

from typing import Any

import jwt
from fastapi import Request

from backend.auth import JWT_ALGORITHM, JWT_SECRET
from backend.database import CONFIG, db

BASE_MENU_TREE = [
    {
        "key": "workbench",
        "title": "工作台",
        "children": [
            {"key": "compute-hub", "title": "仿真资源", "path": "/compute"},
            {"key": "simulation-apps", "title": "仿真 App", "path": "/apps"},
            {"key": "my-workspace", "title": "用户空间", "path": "/my/workspace"},
            {"key": "my-bookings", "title": "资源预约", "path": "/my/bookings"},
            {"key": "cases", "title": "算例库", "path": "/cases"},
        ],
    },
    {
        "key": "sdk",
        "title": "仿真 SDK",
        "children": [
            {"key": "sdk-platform", "title": "平台 SDK", "path": "/sdk/platform"},
            {"key": "sdk-simulation-app", "title": "仿真 App SDK", "path": "/sdk/simulation-app"},
        ],
    },
]

ADMIN_MENU_ITEMS = [
    {"key": "admin-resources", "title": "应用与资源池", "path": "/admin/resources"},
    {"key": "admin-operations", "title": "会话与调度", "path": "/admin/operations"},
    {"key": "admin-access", "title": "用户与授权", "path": "/admin/access"},
    {"key": "admin-insights", "title": "统计与审计", "path": "/admin/insights"},
]

ADMIN_MENU_GROUP = {
    "key": "admin",
    "title": "系统管理",
    "children": ADMIN_MENU_ITEMS,
}

BASE_CAPABILITIES = ["compute.view"]


def _get_auth_mode() -> str:
    return str(CONFIG.get("auth", {}).get("mode", "local")).strip().lower() or "local"


def _build_menu_tree(is_admin: bool) -> list[dict[str, Any]]:
    menu_tree = [*BASE_MENU_TREE]
    if is_admin:
        menu_tree.append(ADMIN_MENU_GROUP)
    return menu_tree


def _build_anonymous_context() -> dict[str, Any]:
    return {
        "authenticated": False,
        "user": None,
        "auth_source": "anonymous",
        "capabilities": [],
        "menu_tree": [],
        "org_context": {},
    }


def _decode_local_token(token: str) -> dict[str, Any] | None:
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        user_id = int(payload["user_id"])
        str(payload["username"])
        bool(payload.get("is_admin", False))
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
        return None

    user = db.execute_query(
        """
        /* identity:get_current_user */
        SELECT id, username, display_name, is_admin, is_active, auth_version
        FROM portal_user
        WHERE id = %(user_id)s
        LIMIT 1
        """,
        {"user_id": user_id},
        fetch_one=True,
    )
    if not user or int(user.get("is_active") or 0) != 1:
        return None
    if int(payload.get("auth_version", 0)) != int(user.get("auth_version", 0)):
        return None

    username = str(user["username"])
    display_name = str(user.get("display_name") or username)
    is_admin = bool(user.get("is_admin", False))
    return {
        "authenticated": True,
        "user": {
            "user_id": user_id,
            "username": username,
            "display_name": display_name,
            "is_admin": is_admin,
        },
        "auth_source": "local",
        "capabilities": BASE_CAPABILITIES.copy(),
        "menu_tree": _build_menu_tree(is_admin),
        "org_context": {},
    }


def resolve_session_context(request: Request) -> dict[str, Any]:
    authorization = request.headers.get("authorization", "").strip()
    if not authorization.lower().startswith("bearer "):
        return _build_anonymous_context()

    token = authorization[7:].strip()
    if not token:
        return _build_anonymous_context()

    if _get_auth_mode() in {"local", "hybrid"}:
        context = _decode_local_token(token)
        if context:
            return context

    return _build_anonymous_context()
