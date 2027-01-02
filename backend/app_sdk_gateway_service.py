"""L2 仿真 App SDK 开放网关服务：launch_code 单次消费、HMAC 验签与统一任务生命周期。"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import jwt

from backend.auth import JWT_ALGORITHM, JWT_SECRET
from backend.domain_events import DomainError
from backend.package_inspector import PackageInspectionError, validate_external_url

LAUNCH_CODE_TTL_SECONDS = 60
APP_SESSION_TTL_SECONDS = 3600
MAX_TIMESTAMP_SKEW_SECONDS = 300
VALID_PROGRESS_STATUSES = frozenset({"submitted", "queued", "preparing", "running", "uploading"})


def hash_secret(value: str) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def sign_hmac_payload(secret: str, *, client_id: str, timestamp: int, launch_code: str = "") -> str:
    message = f"{client_id}:{timestamp}:{launch_code}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


class AppSdkGatewayService:
    """实现 /api/app-sdk/v1/* 的鉴权交换与平台任务全生命周期操作。"""

    def __init__(self, db: Any, app_repo: Any, *, drive_root: Path | None = None):
        self._db = db
        self._app_repo = app_repo
        self._drive_root = Path(drive_root or os.environ.get("GUACAMOLE_DRIVE_BASE_PATH", "/drive")).resolve()

    def _sandbox_base_url(self, portal_host: str, scheme: str) -> str:
        sandbox_port = os.environ.get("PORTAL_APP_SANDBOX_PORT", "8881").strip() or "8881"
        host_only = portal_host.split(":")[0] if portal_host else "localhost"
        return f"{scheme}://{host_only}:{sandbox_port}"

    def issue_credentials(self, app_id: int) -> dict[str, str]:
        client_id = f"app_{secrets.token_hex(8)}"
        raw_secret = secrets.token_urlsafe(32)
        self._db.execute_update(
            """
            INSERT INTO app_sdk_credential (app_id, client_id, secret_hash, signing_secret_enc, status)
            VALUES (%(app_id)s, %(client_id)s, %(secret_hash)s, %(signing_secret_enc)s, 'active')
            """,
            {
                "app_id": app_id,
                "client_id": client_id,
                "secret_hash": hash_secret(raw_secret),
                "signing_secret_enc": raw_secret,
            },
        )
        return {"client_id": client_id, "client_secret": raw_secret}

    def ensure_credentials(self, app_id: int) -> dict[str, str] | None:
        """若应用尚无活跃 SDK 凭证则幂等签发一套；已存在时返回 None，避免覆盖线上密钥。"""
        existing = self._db.execute_query(
            """
            SELECT client_id FROM app_sdk_credential
            WHERE app_id = %(app_id)s AND status = 'active'
            LIMIT 1
            """,
            {"app_id": app_id},
            fetch_one=True,
        )
        if existing:
            return None
        return self.issue_credentials(app_id)

    def has_active_credentials(self, app_id: int) -> bool:
        return bool(self.get_credential_status(app_id).get("has_credentials"))

    def mark_sdk_verified(self, app_id: int, *, source: str = "runtime") -> dict[str, Any]:
        """当平台真实观测到 SDK 握手、换票或任务创建时，原子将应用升级为 l2_verified。"""
        app_row = self._app_repo.get_app(int(app_id))
        if not app_row:
            return {"upgraded": False, "reason": "app_not_found"}
        if str(app_row.get("business_category") or "") == "compute_tool":
            return {"upgraded": False, "reason": "compute_tool_l1_only"}
        if str(app_row.get("sdk_mode") or "auto") == "disabled":
            return {"upgraded": False, "reason": "sdk_disabled"}
        self._db.execute_update(
            """
            UPDATE catalog_app
            SET integration_tier = 'tier2_sdk',
                sdk_status = 'l2_verified',
                sdk_detection_source = %(src)s
            WHERE id = %(aid)s
              AND business_category <> 'compute_tool'
              AND sdk_mode <> 'disabled'
            """,
            {"aid": int(app_id), "src": str(source or "runtime")[:32]},
        )
        return {
            "upgraded": True,
            "app_id": int(app_id),
            "integration_tier": "tier2_sdk",
            "sdk_status": "l2_verified",
            "sdk_detection_source": str(source or "runtime")[:32],
        }

    def get_credential_status(self, app_id: int) -> dict[str, Any]:
        row = self._db.execute_query(
            """
            SELECT client_id, status, last_used_at, created_at
            FROM app_sdk_credential
            WHERE app_id = %(app_id)s AND status = 'active'
            ORDER BY id DESC
            LIMIT 1
            """,
            {"app_id": app_id},
            fetch_one=True,
        )
        if not row:
            return {"has_credentials": False, "client_id": None, "status": "unissued", "last_used_at": None}
        last_used = row.get("last_used_at")
        return {
            "has_credentials": True,
            "client_id": str(row["client_id"]),
            "status": str(row["status"]),
            "last_used_at": last_used.strftime("%Y-%m-%d %H:%M:%S") if hasattr(last_used, "strftime") else last_used,
        }

    def rotate_credentials(self, app_id: int) -> dict[str, str]:
        self._db.execute_update(
            "UPDATE app_sdk_credential SET status = 'revoked' WHERE app_id = %(app_id)s AND status = 'active'",
            {"app_id": app_id},
        )
        return self.issue_credentials(app_id)

    def mint_app_session_token(
        self,
        *,
        app_id: int,
        user_id: int,
        username: str,
        department: str = "",
    ) -> str:
        token_payload = {
            "type": "app_sdk_session",
            "app_id": int(app_id),
            "user_id": int(user_id),
            "username": str(username),
            "department": str(department or ""),
            "exp": datetime.now(timezone.utc) + timedelta(seconds=APP_SESSION_TTL_SECONDS),
        }
        return jwt.encode(token_payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

    def issue_launch_context(
        self,
        *,
        app_id: int,
        user_id: int,
        username: str,
        is_admin: bool,
        portal_host: str,
        scheme: str = "http",
    ) -> dict[str, Any]:
        app_row = self._app_repo.get_app(app_id)
        if not app_row or not app_row.get("is_active", 1):
            raise DomainError(404, "app_not_found", "应用不存在或已停用")
        if app_row.get("review_status") != "published" and not (is_admin or int(app_row.get("owner_user_id") or 0) == user_id):
            raise DomainError(403, "app_not_published", "应用尚未上架")

        pub_ver_id = app_row.get("published_version_id") or app_row.get("editing_version_id")
        ver = self._app_repo.get_version(int(pub_ver_id)) if pub_ver_id else None
        if not ver:
            raise DomainError(404, "version_not_found", "应用版本不存在")

        runtime_kind = str(app_row.get("runtime_kind") or "")
        business_category = str(app_row.get("business_category") or "simulation_app")
        sdk_mode = str(app_row.get("sdk_mode") or "auto")
        sdk_status = str(app_row.get("sdk_status") or "l1_only")
        integration_tier = str(app_row.get("integration_tier") or "tier1_launch")
        needs_launch_code = (
            runtime_kind == "external_web"
            and business_category != "compute_tool"
            and sdk_mode != "disabled"
            and (integration_tier == "tier2_sdk" or self.has_active_credentials(app_id))
        )

        raw_code = ""
        if needs_launch_code:
            department = self._app_repo.get_user_department(user_id)
            raw_code = f"lc_{secrets.token_urlsafe(24)}"
            expires_at = (datetime.now() + timedelta(seconds=LAUNCH_CODE_TTL_SECONDS)).strftime("%Y-%m-%d %H:%M:%S")
            self._db.execute_update(
                """
                INSERT INTO app_launch_code (code_hash, app_id, user_id, username, department, expires_at)
                VALUES (%(code_hash)s, %(app_id)s, %(user_id)s, %(username)s, %(department)s, %(expires_at)s)
                """,
                {
                    "code_hash": hash_secret(raw_code),
                    "app_id": app_id,
                    "user_id": user_id,
                    "username": username,
                    "department": department,
                    "expires_at": expires_at,
                },
            )

        launch_url = ""
        target_origin = ""
        if runtime_kind == "static_h5":
            from urllib.parse import quote

            rel = str(ver.get("package_rel_path") or "").strip("/")
            entry = str(ver.get("entry_file") or "index.html").lstrip("/")
            base = self._sandbox_base_url(portal_host, scheme)
            encoded_path = "/".join(quote(seg, safe="") for seg in f"{rel}/{entry}".split("/") if seg)
            launch_url = f"{base}/{encoded_path}" if rel else ""
            target_origin = base
        elif runtime_kind == "external_web":
            raw_url = str(ver.get("normalized_entry_url") or "")
            if raw_url and raw_code:
                sep = "&" if "?" in raw_url else "?"
                launch_url = f"{raw_url}{sep}launch_code={raw_code}&app_id={app_id}"
            else:
                launch_url = raw_url
            from urllib.parse import urlsplit
            parts = urlsplit(raw_url)
            target_origin = f"{parts.scheme}://{parts.netloc}" if parts.netloc else ""

        return {
            "app_id": app_id,
            "app_name": app_row.get("name"),
            "business_category": business_category,
            "runtime_kind": runtime_kind,
            "integration_tier": integration_tier,
            "sdk_mode": sdk_mode,
            "sdk_status": sdk_status,
            "open_mode": (ver.get("form_config_json") or {}).get("open_mode", "embedded"),
            "launch_code": raw_code,
            "expires_in": LAUNCH_CODE_TTL_SECONDS if raw_code else 0,
            "launch_url": launch_url,
            "target_origin": target_origin,
        }

    def exchange_launch_code(
        self,
        *,
        client_id: str,
        timestamp: int,
        signature: str,
        launch_code: str,
    ) -> dict[str, Any]:
        now_ts = int(time.time())
        if abs(now_ts - int(timestamp)) > MAX_TIMESTAMP_SKEW_SECONDS:
            raise DomainError(401, "invalid_signature", "请求时间戳偏差超过 300 秒")

        cred = self._db.execute_query(
            """
            SELECT * FROM app_sdk_credential
            WHERE client_id = %(client_id)s AND status = 'active'
            LIMIT 1
            """,
            {"client_id": client_id},
            fetch_one=True,
        )
        if not cred:
            raise DomainError(401, "invalid_signature", "无效的 client_id 或凭证已停用")

        raw_secret = str(cred.get("signing_secret_enc") or "")
        expected = sign_hmac_payload(raw_secret, client_id=client_id, timestamp=timestamp, launch_code=launch_code)
        if not hmac.compare_digest(expected, str(signature or "").strip().lower()):
            raise DomainError(401, "invalid_signature", "HMAC-SHA256 签名校验失败")

        code_hash = hash_secret(launch_code)
        row = self._db.execute_query(
            "SELECT * FROM app_launch_code WHERE code_hash = %(code_hash)s LIMIT 1",
            {"code_hash": code_hash},
            fetch_one=True,
        )
        if not row:
            raise DomainError(401, "invalid_launch_code", "launch_code 不存在")
        if row.get("consumed_at") is not None:
            raise DomainError(401, "invalid_launch_code", "launch_code 已被使用（禁止重放）")
        if int(row.get("app_id") or 0) != int(cred.get("app_id") or 0):
            raise DomainError(403, "forbidden_app_scope", "launch_code 与 client_id 不匹配")

        expires_at = row.get("expires_at")
        if isinstance(expires_at, str):
            expires_dt = datetime.strptime(expires_at, "%Y-%m-%d %H:%M:%S")
        else:
            expires_dt = expires_at
        if expires_dt and expires_dt < datetime.now():
            raise DomainError(401, "invalid_launch_code", "launch_code 已过期")

        consumed = self._db.execute_update(
            """
            UPDATE app_launch_code
            SET consumed_at = NOW()
            WHERE code_hash = %(code_hash)s AND consumed_at IS NULL
            """,
            {"code_hash": code_hash},
        )
        if consumed <= 0:
            raise DomainError(401, "invalid_launch_code", "launch_code 已被并发消费")

        self._db.execute_update(
            "UPDATE app_sdk_credential SET last_used_at = NOW() WHERE id = %(id)s",
            {"id": cred["id"]},
        )
        self.mark_sdk_verified(int(row["app_id"]), source="runtime")

        token_payload = {
            "type": "app_sdk_session",
            "app_id": int(row["app_id"]),
            "user_id": int(row["user_id"]),
            "username": str(row["username"]),
            "department": str(row.get("department") or ""),
            "exp": datetime.now(timezone.utc) + timedelta(seconds=APP_SESSION_TTL_SECONDS),
        }
        session_token = jwt.encode(token_payload, JWT_SECRET, algorithm=JWT_ALGORITHM)
        return {
            "app_session_token": session_token,
            "expires_in": APP_SESSION_TTL_SECONDS,
            "user": {
                "user_id": int(row["user_id"]),
                "username": str(row["username"]),
                "department": str(row.get("department") or ""),
            },
        }

    def verify_app_session_token(self, token: str) -> dict[str, Any]:
        try:
            payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        except jwt.InvalidTokenError as exc:
            raise DomainError(401, "invalid_app_token", "App 会话令牌无效或已过期") from exc
        if payload.get("type") != "app_sdk_session":
            raise DomainError(401, "invalid_app_token", "令牌类型错误")
        return payload

    def create_task(
        self,
        *,
        app_id: int,
        user_id: int,
        title: str = "",
        external_task_id: str | None = None,
        entry_path: str = "",
        params: dict[str, Any] | None = None,
        task_kind: str = "external_app_task",
    ) -> dict[str, Any]:
        task_id = f"sdk_{secrets.token_urlsafe(10)}"
        merged_params = dict(params or {})
        if title:
            merged_params["title"] = title.strip()[:200]
        self._db.execute_update(
            """
            INSERT INTO platform_task (
                task_id, user_id, app_id, task_kind, entry_path,
                status, external_task_id, cancel_requested, progress_percent, stage_label, params_json
            )
            VALUES (
                %(task_id)s, %(user_id)s, %(app_id)s, %(task_kind)s, %(entry_path)s,
                'submitted', %(external_task_id)s, 0, 0, '已提交', %(params_json)s
            )
            """,
            {
                "task_id": task_id,
                "user_id": user_id,
                "app_id": app_id,
                "task_kind": task_kind,
                "entry_path": entry_path[:1000] if entry_path else None,
                "external_task_id": external_task_id[:200] if external_task_id else None,
                "params_json": json.dumps(merged_params, ensure_ascii=False),
            },
        )
        return self._get_task_by_public_id(task_id)

    def _get_task_by_public_id(self, task_id: str) -> dict[str, Any]:
        row = self._db.execute_query(
            "SELECT * FROM platform_task WHERE task_id = %(tid)s LIMIT 1",
            {"tid": task_id},
            fetch_one=True,
        )
        if not row:
            raise DomainError(404, "task_not_found", "任务不存在")
        return row

    def _assert_task_scope(self, task: dict[str, Any], *, app_id: int | None = None, user_id: int | None = None) -> None:
        if app_id is not None and int(task.get("app_id") or 0) != int(app_id):
            raise DomainError(403, "forbidden_app_scope", "无权操作其他应用的任务")
        if user_id is not None and int(task.get("user_id") or 0) != int(user_id):
            raise DomainError(403, "forbidden_app_scope", "无权操作其他用户的任务")

    def report_progress(
        self,
        task_id: str,
        *,
        app_id: int | None = None,
        user_id: int | None = None,
        status: str,
        progress_percent: int,
        stage_label: str = "",
    ) -> dict[str, Any]:
        task = self._get_task_by_public_id(task_id)
        self._assert_task_scope(task, app_id=app_id, user_id=user_id)
        if status not in VALID_PROGRESS_STATUSES:
            raise DomainError(400, "invalid_status", f"非法运行状态: {status}")
        pct = max(0, min(100, int(progress_percent)))
        self._db.execute_update(
            """
            UPDATE platform_task
            SET status = %(status)s,
                progress_percent = %(pct)s,
                stage_label = %(stage)s,
                started_at = COALESCE(started_at, NOW())
            WHERE task_id = %(tid)s
            """,
            {"status": status, "pct": pct, "stage": stage_label[:200], "tid": task_id},
        )
        return {"ok": True, "cancel_requested": bool(task.get("cancel_requested", 0))}

    def append_logs(
        self,
        task_id: str,
        *,
        app_id: int | None = None,
        user_id: int | None = None,
        items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        task = self._get_task_by_public_id(task_id)
        self._assert_task_scope(task, app_id=app_id, user_id=user_id)
        accepted = 0
        for item in items[:200]:
            seq_no = int(item.get("seq_no") or 0)
            level = str(item.get("level") or "info")[:20]
            message = str(item.get("message") or "")[:4000]
            if seq_no <= 0 or not message:
                continue
            self._db.execute_update(
                """
                INSERT IGNORE INTO platform_task_log (task_id, seq_no, level, message)
                VALUES (%(task_pk)s, %(seq_no)s, %(level)s, %(message)s)
                """,
                {"task_pk": int(task["id"]), "seq_no": seq_no, "level": level, "message": message},
            )
            accepted += 1
        return {"ok": True, "accepted": accepted}

    def register_artifact(
        self,
        task_id: str,
        *,
        app_id: int | None = None,
        user_id: int | None = None,
        artifact_kind: str,
        display_name: str,
        relative_path: str | None = None,
        external_url: str | None = None,
        size_bytes: int | None = None,
    ) -> dict[str, Any]:
        task = self._get_task_by_public_id(task_id)
        self._assert_task_scope(task, app_id=app_id, user_id=user_id)

        if artifact_kind not in {"workspace_output", "external_link", "minio_archive"}:
            raise DomainError(400, "invalid_artifact_kind", "不支持的产物类型")

        clean_rel = None
        if relative_path:
            normalized = relative_path.replace("\\", "/").lstrip("/")
            if ".." in normalized.split("/"):
                raise DomainError(400, "invalid_path", "产物路径禁止包含 ..")
            clean_rel = normalized[:1000]

        clean_ext = None
        if external_url:
            try:
                clean_ext = validate_external_url(external_url, resolve_dns=False)
            except PackageInspectionError as exc:
                raise DomainError(400, "invalid_path", str(exc)) from exc

        self._db.execute_update(
            """
            INSERT INTO platform_task_artifact (
                task_id, artifact_kind, display_name, relative_path, external_url, size_bytes
            )
            VALUES (
                %(task_pk)s, %(kind)s, %(name)s, %(rel)s, %(ext)s, %(size)s
            )
            """,
            {
                "task_pk": int(task["id"]),
                "kind": artifact_kind,
                "name": display_name.strip()[:255],
                "rel": clean_rel,
                "ext": clean_ext,
                "size": size_bytes,
            },
        )
        return {"ok": True, "display_name": display_name.strip(), "relative_path": clean_rel}

    def complete_task(
        self,
        task_id: str,
        *,
        app_id: int | None = None,
        user_id: int | None = None,
        result_summary: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        task = self._get_task_by_public_id(task_id)
        self._assert_task_scope(task, app_id=app_id, user_id=user_id)
        self._db.execute_update(
            """
            UPDATE platform_task
            SET status = 'succeeded',
                progress_percent = 100,
                stage_label = '已完成',
                result_summary_json = %(summary)s,
                ended_at = NOW()
            WHERE task_id = %(tid)s
            """,
            {"summary": json.dumps(result_summary or {}, ensure_ascii=False), "tid": task_id},
        )
        try:
            from backend.admin_execution_node_router import execution_node_service

            execution_node_service.release_lease_by_task(task_id, status="released")
        except Exception:
            pass
        return {"task_id": task_id, "status": "succeeded", "progress_percent": 100}

    def fail_task(
        self,
        task_id: str,
        *,
        app_id: int | None = None,
        user_id: int | None = None,
        error_message: str,
    ) -> dict[str, Any]:
        task = self._get_task_by_public_id(task_id)
        self._assert_task_scope(task, app_id=app_id, user_id=user_id)
        self._db.execute_update(
            """
            UPDATE platform_task
            SET status = 'failed',
                stage_label = %(stage)s,
                result_summary_json = %(summary)s,
                ended_at = NOW()
            WHERE task_id = %(tid)s
            """,
            {
                "stage": error_message.strip()[:200],
                "summary": json.dumps({"error_message": error_message.strip()[:1000]}, ensure_ascii=False),
                "tid": task_id,
            },
        )
        try:
            from backend.admin_execution_node_router import execution_node_service

            execution_node_service.release_lease_by_task(task_id, status="failed")
        except Exception:
            pass
        return {"task_id": task_id, "status": "failed"}

    def request_cancel_by_user(self, task_id: str, *, user_id: int, is_admin: bool = False) -> dict[str, Any]:
        task = self._get_task_by_public_id(task_id)
        if not is_admin:
            self._assert_task_scope(task, user_id=user_id)
        self._db.execute_update(
            """
            UPDATE platform_task
            SET cancel_requested = 1,
                stage_label = '正在取消'
            WHERE task_id = %(tid)s
            """,
            {"tid": task_id},
        )

        # 若存在关联的 Linux 容器执行租约，立即终止并回收容器与租约
        container_killed = False
        try:
            from backend.admin_execution_node_router import execution_node_service
            from backend.linux_container_runner import linux_container_runner

            lease = execution_node_service.get_running_lease_by_task(task_id)
            if lease and lease.get("container_name"):
                self._db.execute_update(
                    "UPDATE platform_task SET status = 'cancelled', stage_label = '已取消', ended_at = NOW() WHERE task_id = %(tid)s",
                    {"tid": task_id},
                )
                linux_container_runner.stop_and_remove_container(str(lease["container_name"]))
                execution_node_service.release_lease(int(lease["id"]), status="released")
                container_killed = True
        except Exception:
            container_killed = False

        # 若第三方配置了 cancel_webhook_url，带 HMAC 推送取消通知
        webhook_sent = False
        app_row = self._app_repo.get_app(int(task["app_id"])) if task.get("app_id") else None
        if app_row and app_row.get("published_version_id"):
            ver = self._app_repo.get_version(int(app_row["published_version_id"]))
            cancel_url = str(((ver or {}).get("form_config_json") or {}).get("cancel_webhook_url") or "").strip()
            if cancel_url:
                try:
                    safe_url = validate_external_url(cancel_url, resolve_dns=False)
                    cred = self._db.execute_query(
                        "SELECT client_id, signing_secret_enc FROM app_sdk_credential WHERE app_id = %(aid)s AND status = 'active' LIMIT 1",
                        {"aid": int(app_row["id"])},
                        fetch_one=True,
                    )
                    if cred:
                        ts = int(time.time())
                        sig = sign_hmac_payload(str(cred["signing_secret_enc"]), client_id=str(cred["client_id"]), timestamp=ts)
                        with httpx.Client(timeout=5.0) as client:
                            client.post(
                                safe_url,
                                json={"task_id": task_id, "external_task_id": task.get("external_task_id")},
                                headers={
                                    "X-Nercar-Client-Id": str(cred["client_id"]),
                                    "X-Nercar-Timestamp": str(ts),
                                    "X-Nercar-Signature": sig,
                                },
                            )
                        webhook_sent = True
                except Exception:
                    webhook_sent = False

        return {"task_id": task_id, "cancel_requested": True, "webhook_sent": webhook_sent, "container_killed": container_killed}

    def list_user_app_tasks(self, *, user_id: int, app_id: int | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"uid": user_id}
        app_clause = ""
        if app_id is not None:
            app_clause = "AND app_id = %(app_id)s"
            params["app_id"] = app_id
        return self._db.execute_query(
            f"""
            SELECT id, task_id, app_id, task_kind, status, progress_percent, stage_label,
                   cancel_requested, external_task_id, params_json, result_summary_json,
                   created_at, started_at, ended_at
            FROM platform_task
            WHERE user_id = %(uid)s {app_clause}
            ORDER BY id DESC
            LIMIT 50
            """,
            params,
        ) or []

    def get_task_detail_for_user(self, task_id: str, *, user_id: int, is_admin: bool = False) -> dict[str, Any]:
        task = self._get_task_by_public_id(task_id)
        if not is_admin:
            self._assert_task_scope(task, user_id=user_id)
        logs = self._db.execute_query(
            """
            SELECT seq_no, level, message, created_at
            FROM platform_task_log
            WHERE task_id = %(task_pk)s
            ORDER BY seq_no ASC
            LIMIT 500
            """,
            {"task_pk": int(task["id"])},
        ) or []
        artifacts = self._db.execute_query(
            """
            SELECT id, artifact_kind, display_name, relative_path, external_url, size_bytes, created_at
            FROM platform_task_artifact
            WHERE task_id = %(task_pk)s
            ORDER BY id ASC
            """,
            {"task_pk": int(task["id"])},
        ) or []
        return {**task, "logs": logs, "artifacts": artifacts}

    def list_workspace_files_for_user(self, user_id: int, relative_dir: str = "") -> list[dict[str, Any]]:
        base = (self._drive_root / f"portal_u{user_id}").resolve()
        cleaned = str(relative_dir or "").replace("\\", "/").lstrip("/")
        if ".." in cleaned.split("/"):
            raise DomainError(400, "invalid_path", "路径禁止穿越")
        target = (base / cleaned).resolve()
        if target != base and not str(target).startswith(str(base) + os.sep):
            raise DomainError(400, "invalid_path", "路径越界")
        if not target.exists() or not target.is_dir():
            return []
        items = []
        for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if entry.name.startswith("."):
                continue
            items.append({
                "name": entry.name,
                "is_dir": entry.is_dir(),
                "relative_path": entry.relative_to(base).as_posix(),
                "size": entry.stat().st_size if entry.is_file() else 0,
            })
        return items
