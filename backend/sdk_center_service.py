"""
SDK 中心服务：包 -> 版本 -> 资产，以及平台版本演进时间线与仿真 App SDK 规范源。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit


SdkPackageKind = Literal["cloud_platform", "simulation_app"]

APP_SDK_SPEC: dict[str, Any] = {
    "spec_version": "1.0.0",
    "updated_at": "2027-01-01",
    "runtime_matrix": [
        {
            "runtime_kind": "static_h5",
            "title": "纯前端静态包（H5 / JS / CSS / WASM）",
            "upload_formats": [".zip"],
            "l1_summary": "审核后发布至 Nginx 跨源沙箱端口，支持工作区内嵌 iframe 或新标签全屏打开。",
            "l2_summary": "引入 /sdk/nercar-app-sdk.js，通过 window.postMessage 与门户宿主桥接读写 UserSpace、上报进度与接收取消。",
            "security_note": "严禁与门户主站同源托管，阻断恶意脚本窃取门户 JWT 与 GUAC_AUTH。",
        },
        {
            "runtime_kind": "external_web",
            "title": "第三方独立 B/S 系统",
            "upload_formats": ["http/https URL"],
            "l1_summary": "登记入口 URL，支持门户 iframe 嵌入或新标签页直跳，零代码改造。",
            "l2_summary": "通过一次性 60 秒 launch_code 换取 AppSessionToken，支持第三方主动回调 /api/app-sdk/v1/tasks/* 或配置 Webhook。",
            "security_note": "服务端拒绝回环地址、链路本地与内部容器网段，防止 SSRF。",
        },
        {
            "runtime_kind": "win_exe",
            "title": "Windows 可执行程序",
            "upload_formats": [".exe", ".zip（便携目录包）"],
            "l1_summary": "分发至节点本地只读目录，由预注册通用宿主 ||portal-userapp-runner 经 Guacamole RemoteApp 打开。",
            "l2_summary": "宿主注入 NERCAR_* 环境变量并挂载 Win32 Job Object，支持输出目录自动归档或本地 HTTP SDK 上报进度与 CTRL_BREAK_EVENT 取消。",
            "security_note": "不关闭 RDS TSAppAllowList 白名单，不从 \\\\tsclient 网络盘直接执行二进制。",
        },
        {
            "runtime_kind": "linux_bin",
            "title": "Linux 可执行程序",
            "upload_formats": [".AppImage", ".tar.gz（自包含包）", "ELF 64-bit"],
            "l1_summary": "按会话拉起一次性隔离容器，GUI 经内部固定 VNC 代理接入 Guacamole，终端经 SSH 接入。",
            "l2_summary": "自动挂载 /workspace 与 /output 并注入 NERCAR_* 环境变量，支持无界面批处理、SIGTERM 优雅取消与自动归档。",
            "security_note": "上传阶段校验 ELF 头并解析动态库依赖；AppImage 解包运行，免 FUSE 特权。",
        },
    ],
    "lifecycle_endpoints": [
        {
            "method": "POST",
            "path": "/api/app-sdk/v1/auth/exchange",
            "purpose": "使用一次性 launch_code 与 HMAC 签名换取短期 AppSessionToken。",
            "request_example": '{"client_id":"app_xxx","timestamp":1767225600,"signature":"<hmac-sha256>","launch_code":"lc_xxx"}',
            "response_example": '{"app_session_token":"ast_xxx","expires_in":3600,"user":{"user_id":2,"username":"eng1","department":"结构室"}}',
        },
        {
            "method": "POST",
            "path": "/api/app-sdk/v1/tasks",
            "purpose": "在平台侧创建一条受控 L2 任务记录，纳入统一状态机与监控统计。",
            "request_example": '{"external_task_id":"job-42","title":"板坯冷却求解","entry_path":"case1/input.inp"}',
            "response_example": '{"task_id":"sdk_task_xxx","status":"submitted","progress_percent":0}',
        },
        {
            "method": "POST",
            "path": "/api/app-sdk/v1/tasks/{task_id}/progress",
            "purpose": "上报任务阶段与 0-100 百分比进度，响应同时返回 cancel_requested 标志。",
            "request_example": '{"status":"running","progress_percent":45,"stage_label":"网格剖分与矩阵装配"}',
            "response_example": '{"ok":true,"cancel_requested":false}',
        },
        {
            "method": "POST",
            "path": "/api/app-sdk/v1/tasks/{task_id}/logs",
            "purpose": "按 seq_no 幂等批量追加流式计算日志。",
            "request_example": '{"items":[{"seq_no":1,"level":"info","message":"Iteration 100 residual=1.2e-4"}]}',
            "response_example": '{"ok":true,"accepted":1}',
        },
        {
            "method": "POST",
            "path": "/api/app-sdk/v1/tasks/{task_id}/artifacts",
            "purpose": "登记或归档输出产物至 UserSpace/Output/{task_id}/；.vtk/.vtp 自动激活 3D 预览。",
            "request_example": '{"artifact_kind":"workspace_output","display_name":"result.vtp","relative_path":"Output/sdk_task_xxx/result.vtp"}',
            "response_example": '{"ok":true,"artifact_id":88}',
        },
        {
            "method": "POST",
            "path": "/api/app-sdk/v1/tasks/{task_id}/complete",
            "purpose": "结束任务并标记成功，可附带摘要指标 JSON。",
            "request_example": '{"result_summary":{"max_temp_c":1142.5,"elapsed_sec":18.4}}',
            "response_example": '{"task_id":"sdk_task_xxx","status":"succeeded","progress_percent":100}',
        },
        {
            "method": "POST",
            "path": "/api/app-sdk/v1/tasks/{task_id}/fail",
            "purpose": "结束任务并记录失败原因。",
            "request_example": '{"error_message":"solver diverged at step 32"}',
            "response_example": '{"task_id":"sdk_task_xxx","status":"failed"}',
        },
    ],
    "local_env_vars": [
        {"name": "NERCAR_TASK_ID", "description": "平台分配的本次运行唯一任务 ID。"},
        {"name": "NERCAR_SDK_ENDPOINT", "description": "本地 Sidecar 或平台网关基础 URL。"},
        {"name": "NERCAR_APP_TOKEN", "description": "短时效任务级鉴权令牌（仅本次运行有效）。"},
        {"name": "NERCAR_WORKSPACE_DIR", "description": "当前用户的个人空间工作目录路径。"},
        {"name": "NERCAR_OUTPUT_DIR", "description": "本次任务专属输出目录；任务退出后自动归档至 UserSpace/Output/{task_id}/。"},
        {"name": "NERCAR_STATUS_FILE", "description": "可选极简状态文件路径（写入 progress、stage、status JSON）。"},
        {"name": "NERCAR_SDK_V1_MARKER", "description": "官方 SDK 固定标识串（打包时包含该常量或在包根目录放置空文件 .nercar-sdk，上传探包即自动识别为 L2）。"},
    ],
    "error_codes": [
        {"code": "invalid_launch_code", "http": 401, "meaning": "launch_code 不存在、已过期或已被消费重放。"},
        {"code": "invalid_signature", "http": 401, "meaning": "HMAC-SHA256 签名不匹配或时间戳偏差超过 300 秒。"},
        {"code": "forbidden_app_scope", "http": 403, "meaning": "令牌无权操作该应用或该任务记录。"},
        {"code": "invalid_path", "http": 400, "meaning": "产物相对路径越出当前用户目录或包含非法字符。"},
        {"code": "task_not_found", "http": 404, "meaning": "目标任务 ID 不存在。"},
    ],
}


def _parse_change_tags(raw: Any) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item).strip()]
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return [part.strip() for part in raw.split(",") if part.strip()]
        if isinstance(parsed, list):
            return [str(item).strip() for item in parsed if str(item).strip()]
    return []


def _format_dt(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


class SdkCenterServiceError(RuntimeError):
    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


@dataclass
class SdkCenterService:
    db: Any

    @staticmethod
    def _has_safe_download_url(value: str | None) -> bool:
        normalized = str(value or "").strip()
        if not normalized:
            return False
        if normalized.startswith("/sdk/") and ".." not in normalized:
            return True
        parsed = urlsplit(normalized)
        return parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc)

    @classmethod
    def _safe_url_or_empty(cls, value: str | None) -> str:
        normalized = str(value or "").strip()
        return normalized if cls._has_safe_download_url(normalized) else ""

    @classmethod
    def _sanitize_asset(cls, asset: dict) -> dict:
        safe_download_url = cls._safe_url_or_empty(asset.get("download_url"))
        if not safe_download_url:
            return {}
        return {
            **asset,
            "download_url": safe_download_url,
        }

    @classmethod
    def _sanitize_package(cls, package: dict) -> dict:
        return {
            **package,
            "homepage_url": cls._safe_url_or_empty(package.get("homepage_url")),
        }

    @staticmethod
    def _normalize_version_row(version: dict[str, Any], assets: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "id": int(version["id"]),
            "package_id": int(version["package_id"]),
            "version": str(version["version"]),
            "release_notes": str(version.get("release_notes") or ""),
            "change_tags": _parse_change_tags(version.get("change_tags_json")),
            "is_current_platform": bool(version.get("is_current_platform", 0)),
            "released_at": _format_dt(version.get("released_at")),
            "assets": assets,
        }

    def list_packages(self, package_kind: SdkPackageKind) -> list[dict]:
        rows = self.db.execute_query(
            """
            SELECT id, package_kind, name, summary, homepage_url
            FROM sdk_package
            WHERE package_kind = %(package_kind)s AND is_active = 1
            ORDER BY sort_order ASC, id ASC
            """,
            {"package_kind": package_kind},
        )
        return [self._sanitize_package(row) for row in rows]

    def get_package_detail(self, package_id: int) -> dict:
        package = self.db.execute_query(
            """
            SELECT id, package_kind, name, summary, homepage_url
            FROM sdk_package
            WHERE id = %(package_id)s AND is_active = 1
            LIMIT 1
            """,
            {"package_id": package_id},
            fetch_one=True,
        )
        if not package:
            raise SdkCenterServiceError(404, "sdk_package_not_found", "SDK package not found")
        package = self._sanitize_package(package)

        versions = self.db.execute_query(
            """
            SELECT id, package_id, version, release_notes, change_tags_json, is_current_platform, released_at
            FROM sdk_version
            WHERE package_id = %(package_id)s AND is_active = 1
            ORDER BY is_current_platform DESC, released_at DESC, sort_order DESC, id DESC
            """,
            {"package_id": package_id},
        )
        detail_versions = []
        for version in versions:
            version_id = int(version["id"])
            assets = self.db.execute_query(
                """
                SELECT id, version_id, asset_kind, display_name, download_url, size_bytes, sort_order
                FROM sdk_asset
                WHERE version_id = %(version_id)s AND is_active = 1
                ORDER BY sort_order ASC, id ASC
                """,
                {"version_id": version_id},
            )
            safe_assets = [safe_asset for asset in assets if (safe_asset := self._sanitize_asset(asset))]
            detail_versions.append(self._normalize_version_row(version, safe_assets))

        return {**package, "versions": detail_versions}

    def get_download_asset(self, asset_id: int) -> dict:
        asset = self.db.execute_query(
            """
            SELECT a.id, a.version_id, a.asset_kind, a.display_name, a.download_url, a.size_bytes, a.sort_order
            FROM sdk_asset a
            JOIN sdk_version v ON v.id = a.version_id
            JOIN sdk_package p ON p.id = v.package_id
            WHERE a.id = %(asset_id)s
              AND a.is_active = 1
              AND v.is_active = 1
              AND p.is_active = 1
            LIMIT 1
            """,
            {"asset_id": asset_id},
            fetch_one=True,
        )
        if not asset:
            raise SdkCenterServiceError(404, "sdk_asset_not_found", "SDK asset not found")
        safe_asset = self._sanitize_asset(asset)
        if not safe_asset:
            raise SdkCenterServiceError(404, "sdk_asset_not_found", "SDK asset not found")
        return safe_asset

    def get_app_sdk_spec(self) -> dict[str, Any]:
        return APP_SDK_SPEC

    def _ensure_platform_package_id(self) -> int:
        pkg = self.db.execute_query(
            """
            SELECT id
            FROM sdk_package
            WHERE package_kind = 'cloud_platform' AND is_active = 1
            ORDER BY sort_order ASC, id ASC
            LIMIT 1
            """,
            fetch_one=True,
        )
        if pkg:
            return int(pkg["id"])
        self.db.execute_update(
            """
            INSERT INTO sdk_package (package_kind, name, summary, homepage_url, is_active, sort_order)
            VALUES ('cloud_platform', '仿真云平台迭代日志与 SDK', '记录平台每次版本升级的能力演进与客户端配套资产。', '', 1, 10)
            """
        )
        created = self.db.execute_query(
            """
            SELECT id
            FROM sdk_package
            WHERE package_kind = 'cloud_platform' AND is_active = 1
            ORDER BY id DESC
            LIMIT 1
            """,
            fetch_one=True,
        )
        return int(created["id"])

    def list_platform_timeline(self, *, include_inactive: bool = False) -> dict[str, Any]:
        pkg = self.db.execute_query(
            """
            SELECT id, name, summary
            FROM sdk_package
            WHERE package_kind = 'cloud_platform' AND is_active = 1
            ORDER BY sort_order ASC, id ASC
            LIMIT 1
            """,
            fetch_one=True,
        )
        if not pkg:
            return {"package_id": None, "package_name": "平台 SDK", "current_version": "", "items": []}

        package_id = int(pkg["id"])
        where_active = "" if include_inactive else "AND is_active = 1"
        versions = self.db.execute_query(
            f"""
            SELECT id, package_id, version, release_notes, change_tags_json, is_current_platform, released_at, is_active
            FROM sdk_version
            WHERE package_id = %(package_id)s {where_active}
            ORDER BY is_current_platform DESC, released_at DESC, sort_order DESC, id DESC
            """,
            {"package_id": package_id},
        )
        items = []
        current_version = ""
        for version in versions:
            version_id = int(version["id"])
            assets = self.db.execute_query(
                """
                SELECT id, version_id, asset_kind, display_name, download_url, size_bytes, sort_order
                FROM sdk_asset
                WHERE version_id = %(version_id)s AND is_active = 1
                ORDER BY sort_order ASC, id ASC
                """,
                {"version_id": version_id},
            )
            safe_assets = [safe_asset for asset in assets if (safe_asset := self._sanitize_asset(asset))]
            normalized = self._normalize_version_row(version, safe_assets)
            normalized["is_active"] = bool(version.get("is_active", 1))
            if normalized["is_current_platform"] and not current_version:
                current_version = normalized["version"]
            items.append(normalized)

        if not current_version and items:
            current_version = items[0]["version"]

        return {
            "package_id": package_id,
            "package_name": str(pkg.get("name") or "平台 SDK"),
            "current_version": current_version,
            "items": items,
        }

    def create_platform_version(
        self,
        *,
        version: str,
        release_notes: str,
        change_tags: list[str],
        is_current_platform: bool,
        released_at: str | None = None,
    ) -> dict[str, Any]:
        clean_version = version.strip()
        if not clean_version:
            raise SdkCenterServiceError(400, "invalid_version", "版本号不能为空")
        package_id = self._ensure_platform_package_id()
        existing = self.db.execute_query(
            """
            SELECT id FROM sdk_version
            WHERE package_id = %(package_id)s AND version = %(version)s
            LIMIT 1
            """,
            {"package_id": package_id, "version": clean_version},
            fetch_one=True,
        )
        if existing:
            raise SdkCenterServiceError(409, "version_exists", f"版本 {clean_version} 已存在")

        if is_current_platform:
            self.db.execute_update(
                "UPDATE sdk_version SET is_current_platform = 0 WHERE package_id = %(package_id)s",
                {"package_id": package_id},
            )
        normalized_tags = [str(tag).strip() for tag in change_tags if str(tag).strip()][:8]
        released_dt = released_at.strip() if released_at and released_at.strip() else datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.db.execute_update(
            """
            INSERT INTO sdk_version (
                package_id, version, release_notes, change_tags_json,
                is_current_platform, released_at, is_active, sort_order
            )
            VALUES (
                %(package_id)s, %(version)s, %(release_notes)s, %(change_tags_json)s,
                %(is_current_platform)s, %(released_at)s, 1, 100
            )
            """,
            {
                "package_id": package_id,
                "version": clean_version,
                "release_notes": release_notes.strip(),
                "change_tags_json": json.dumps(normalized_tags, ensure_ascii=False),
                "is_current_platform": 1 if is_current_platform else 0,
                "released_at": released_dt,
            },
        )
        created = self.db.execute_query(
            """
            SELECT id, package_id, version, release_notes, change_tags_json, is_current_platform, released_at
            FROM sdk_version
            WHERE package_id = %(package_id)s AND version = %(version)s
            LIMIT 1
            """,
            {"package_id": package_id, "version": clean_version},
            fetch_one=True,
        )
        return self._normalize_version_row(created, [])

    def update_platform_version(
        self,
        version_id: int,
        *,
        release_notes: str | None = None,
        change_tags: list[str] | None = None,
        is_current_platform: bool | None = None,
        released_at: str | None = None,
        is_active: bool | None = None,
    ) -> dict[str, Any]:
        current = self.db.execute_query(
            "SELECT * FROM sdk_version WHERE id = %(id)s LIMIT 1",
            {"id": version_id},
            fetch_one=True,
        )
        if not current:
            raise SdkCenterServiceError(404, "sdk_version_not_found", "平台版本不存在")

        if is_current_platform is True:
            self.db.execute_update(
                "UPDATE sdk_version SET is_current_platform = 0 WHERE package_id = %(package_id)s",
                {"package_id": current["package_id"]},
            )
        next_notes = current.get("release_notes") if release_notes is None else release_notes.strip()
        next_tags_json = (
            current.get("change_tags_json")
            if change_tags is None
            else json.dumps([str(t).strip() for t in change_tags if str(t).strip()][:8], ensure_ascii=False)
        )
        next_is_current = int(current.get("is_current_platform") or 0) if is_current_platform is None else (1 if is_current_platform else 0)
        next_released_at = current.get("released_at") if released_at is None else released_at.strip() or None
        next_active = int(current.get("is_active") or 1) if is_active is None else (1 if is_active else 0)
        self.db.execute_update(
            """
            UPDATE sdk_version
            SET release_notes = %(release_notes)s,
                change_tags_json = %(change_tags_json)s,
                is_current_platform = %(is_current_platform)s,
                released_at = %(released_at)s,
                is_active = %(is_active)s
            WHERE id = %(id)s
            """,
            {
                "id": version_id,
                "release_notes": next_notes,
                "change_tags_json": next_tags_json,
                "is_current_platform": next_is_current,
                "released_at": next_released_at,
                "is_active": next_active,
            },
        )
        updated = self.db.execute_query(
            "SELECT * FROM sdk_version WHERE id = %(id)s LIMIT 1",
            {"id": version_id},
            fetch_one=True,
        )
        return self._normalize_version_row(updated, [])

    def add_version_asset(
        self,
        version_id: int,
        *,
        asset_kind: str,
        display_name: str,
        download_url: str,
        size_bytes: int | None = None,
    ) -> dict[str, Any]:
        version = self.db.execute_query(
            "SELECT id FROM sdk_version WHERE id = %(id)s LIMIT 1",
            {"id": version_id},
            fetch_one=True,
        )
        if not version:
            raise SdkCenterServiceError(404, "sdk_version_not_found", "平台版本不存在")
        if not self._has_safe_download_url(download_url):
            raise SdkCenterServiceError(400, "invalid_download_url", "下载地址仅允许 http/https 或站内 /sdk/ 路径")
        self.db.execute_update(
            """
            INSERT INTO sdk_asset (version_id, asset_kind, display_name, download_url, size_bytes, is_active, sort_order)
            VALUES (%(version_id)s, %(asset_kind)s, %(display_name)s, %(download_url)s, %(size_bytes)s, 1, 10)
            """,
            {
                "version_id": version_id,
                "asset_kind": asset_kind.strip(),
                "display_name": display_name.strip(),
                "download_url": download_url.strip(),
                "size_bytes": size_bytes,
            },
        )
        created = self.db.execute_query(
            """
            SELECT id, version_id, asset_kind, display_name, download_url, size_bytes, sort_order
            FROM sdk_asset
            WHERE version_id = %(version_id)s
            ORDER BY id DESC
            LIMIT 1
            """,
            {"version_id": version_id},
            fetch_one=True,
        )
        return self._sanitize_asset(created)
