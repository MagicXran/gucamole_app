"""仿真 App 自定义上传、防重管控、七态审核状态机与运行描述自动生成服务。"""

from __future__ import annotations

import os
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from backend.domain_events import DomainError
from backend.package_inspector import (
    AUTO_HUB_FILENAME,
    AUTO_HUB_SENTINEL,
    PackageInspectionError,
    compute_file_sha256,
    detect_sdk_in_package,
    generate_multi_tool_hub_html,
    inspect_elf_bytes,
    inspect_pe_file,
    inspect_tar_gz_archive,
    inspect_zip_archive,
    normalize_app_name,
    parse_elf64_needed_libraries,
    safe_extract_tar_gz,
    safe_extract_zip,
    sanitize_svg_icon,
    slugify_app_code,
    validate_app_code,
    validate_external_url,
    validate_safe_args_template,
    validate_semver,
)
from backend.user_app_policy_service import UserAppPolicyService

ALLOWED_RUNTIME_BY_CATEGORY: dict[str, frozenset[str]] = {
    "simulation_resource": frozenset({"remote_instance", "external_web"}),
    "simulation_app": frozenset({"static_h5", "external_web", "win_exe", "linux_bin"}),
    "compute_tool": frozenset({"static_h5", "external_web", "win_exe", "linux_bin"}),
}

LEGACY_APP_KIND_MAP: dict[str, str] = {
    "static_h5": "web_app",
    "external_web": "web_app",
    "win_exe": "remoteapp_exe",
    "linux_bin": "remoteapp_exe",
    "remote_instance": "simulation_runtime",
}


def get_app_packages_root() -> Path:
    return Path(os.environ.get("PORTAL_APP_PACKAGES_ROOT", "/app_packages")).resolve()


def build_generated_runtime_descriptor(app: dict[str, Any], version: dict[str, Any]) -> dict[str, Any]:
    """根据动态表单自动生成底层运行描述，客户无需手写 manifest.json。"""
    form_cfg = version.get("form_config_json") or {}
    return {
        "schema_version": "1.0",
        "app_code": app.get("app_code"),
        "business_category": app.get("business_category"),
        "runtime_kind": app.get("runtime_kind"),
        "integration_tier": app.get("integration_tier"),
        "sdk_mode": app.get("sdk_mode", "auto"),
        "sdk_status": app.get("sdk_status", "l1_only"),
        "sdk_detection_source": app.get("sdk_detection_source", "none"),
        "version": version.get("version"),
        "entry_file": version.get("entry_file") or "",
        "entry_url": version.get("normalized_entry_url") or "",
        "package_rel_path": version.get("package_rel_path") or "",
        "package_sha256": version.get("package_sha256") or "",
        "options": form_cfg,
    }


def _validate_runtime_combination(business_category: str, runtime_kind: str) -> None:
    allowed = ALLOWED_RUNTIME_BY_CATEGORY.get(business_category)
    if allowed is None:
        raise DomainError(400, "invalid_category", f"不支持的业务分类: {business_category}")
    if runtime_kind not in allowed:
        raise DomainError(
            400,
            "invalid_runtime_for_category",
            f"分类 {business_category} 不支持运行形态 {runtime_kind}",
        )


def resolve_sdk_state(
    *,
    business_category: str,
    sdk_mode: str | None,
    legacy_integration_tier: str | None,
    detection: dict[str, Any] | None = None,
    existing_sdk_status: str = "l1_only",
    existing_detection_source: str = "none",
) -> tuple[str, str, str, str]:
    """统一收敛 SDK 配置意图与观测状态，返回 (sdk_mode, integration_tier, sdk_status, sdk_detection_source)。"""
    raw_mode = str(sdk_mode).strip() if sdk_mode is not None and str(sdk_mode).strip() else None
    raw_tier = str(legacy_integration_tier).strip() if legacy_integration_tier is not None and str(legacy_integration_tier).strip() else None

    if raw_tier is not None and raw_tier not in {"tier1_launch", "tier2_sdk"}:
        raise DomainError(400, "invalid_integration_tier", "接入层级必须是 tier1_launch 或 tier2_sdk")
    if raw_mode is not None and raw_mode not in {"auto", "disabled", "enabled"}:
        raise DomainError(400, "invalid_sdk_mode", "SDK 接入策略必须是 auto、disabled 或 enabled")

    if business_category == "compute_tool":
        if raw_mode == "enabled" or raw_tier == "tier2_sdk":
            raise DomainError(400, "compute_tool_l1_only", "仿真计算工具仅支持 L1 轻量打开，不涉及 L2 SDK 深度接入")
        return "disabled", "tier1_launch", "l1_only", "none"

    if raw_mode is None:
        raw_mode = "enabled" if raw_tier == "tier2_sdk" else "auto"

    if raw_mode == "disabled":
        return "disabled", "tier1_launch", "l1_only", "none"

    if raw_mode == "enabled":
        if existing_sdk_status == "l2_verified":
            return "enabled", "tier2_sdk", "l2_verified", existing_detection_source or "runtime"
        src = existing_detection_source if existing_detection_source in {"credentials", "auto_inspect"} else "manual"
        return "enabled", "tier2_sdk", "l2_detected", src

    # raw_mode == "auto"
    if detection and detection.get("detected"):
        if existing_sdk_status == "l2_verified":
            return "auto", "tier2_sdk", "l2_verified", existing_detection_source or "runtime"
        return "auto", "tier2_sdk", "l2_detected", "auto_inspect"
    if existing_sdk_status == "l2_verified":
        return "auto", "tier2_sdk", "l2_verified", existing_detection_source or "runtime"
    if existing_detection_source == "credentials":
        return "auto", "tier2_sdk", "l2_detected", "credentials"
    if detection is None and existing_detection_source == "auto_inspect":
        return "auto", "tier2_sdk", "l2_detected", "auto_inspect"
    return "auto", "tier1_launch", "l1_only", "none"


def _validate_and_normalize_form_config(
    *,
    runtime_kind: str,
    integration_tier: str,
    entry_file: str,
    entry_url: str,
    raw_config: dict[str, Any],
) -> tuple[str, str, dict[str, Any]]:
    """边界强校验并归一化四类运行形态专属表单配置。"""
    cfg = dict(raw_config or {})
    norm_entry_file = str(entry_file or "").strip().replace("\\", "/").lstrip("/")
    norm_entry_url = ""

    if ".." in norm_entry_file.split("/"):
        raise DomainError(400, "invalid_entry_file", "入口文件相对路径禁止包含 ..")

    if runtime_kind == "static_h5":
        if not norm_entry_file:
            norm_entry_file = "index.html"
        if norm_entry_file != AUTO_HUB_SENTINEL and not norm_entry_file.lower().endswith((".html", ".htm")):
            raise DomainError(400, "invalid_entry_file", "纯前端页面包入口必须是 .html 或 .htm 文件")
        open_mode = str(cfg.get("open_mode") or "embedded")
        if open_mode not in {"embedded", "new_tab"}:
            open_mode = "embedded"
        permissions = cfg.get("sdk_permissions") or []
        if not isinstance(permissions, list):
            permissions = []
        allowed_perms = {"workspace_read", "workspace_write", "task_lifecycle"}
        normalized_cfg = {
            "open_mode": open_mode,
            "sdk_permissions": sorted({str(p) for p in permissions if str(p) in allowed_perms})
            if integration_tier == "tier2_sdk"
            else [],
        }
        return norm_entry_file, "", normalized_cfg

    if runtime_kind == "external_web":
        try:
            norm_entry_url = validate_external_url(entry_url, resolve_dns=False)
        except PackageInspectionError as exc:
            raise DomainError(400, "invalid_entry_url", str(exc)) from exc
        open_mode = str(cfg.get("open_mode") or "new_tab")
        if open_mode not in {"embedded", "new_tab"}:
            open_mode = "new_tab"
        normalized_cfg: dict[str, Any] = {"open_mode": open_mode}
        health_url = str(cfg.get("health_url") or "").strip()
        if health_url:
            try:
                normalized_cfg["health_url"] = validate_external_url(health_url, resolve_dns=False)
            except PackageInspectionError as exc:
                raise DomainError(400, "invalid_health_url", str(exc)) from exc
        if integration_tier == "tier2_sdk":
            callback_mode = str(cfg.get("callback_mode") or "push_sdk")
            if callback_mode not in {"push_sdk", "webhook"}:
                callback_mode = "push_sdk"
            normalized_cfg["callback_mode"] = callback_mode
            for url_key in ("submit_url", "status_url", "cancel_webhook_url"):
                raw_val = str(cfg.get(url_key) or "").strip()
                if raw_val:
                    try:
                        normalized_cfg[url_key] = validate_external_url(raw_val, resolve_dns=False)
                    except PackageInspectionError as exc:
                        raise DomainError(400, f"invalid_{url_key}", str(exc)) from exc
        return "", norm_entry_url, normalized_cfg

    if runtime_kind == "win_exe":
        if not norm_entry_file or not norm_entry_file.lower().endswith(".exe"):
            raise DomainError(400, "invalid_entry_file", "Windows 可执行程序入口必须是 .exe 文件")
        try:
            safe_args = validate_safe_args_template(str(cfg.get("safe_args_template") or ""))
        except PackageInspectionError as exc:
            raise DomainError(400, "invalid_args_template", str(exc)) from exc
        max_concurrent = max(1, min(64, int(cfg.get("max_concurrent") or 1)))
        sidecar_mode = str(cfg.get("sidecar_mode") or "output_dir_auto")
        if sidecar_mode not in {"output_dir_auto", "local_http_sdk"}:
            sidecar_mode = "output_dir_auto"
        normalized_cfg = {
            "safe_args_template": safe_args,
            "max_concurrent": max_concurrent,
            "auto_maximize": bool(cfg.get("auto_maximize", True)),
            "sidecar_mode": sidecar_mode if integration_tier == "tier2_sdk" else "none",
            "result_globs": str(cfg.get("result_globs") or "*.vtk,*.vtp,*.csv").strip()[:200],
        }
        return norm_entry_file, "", normalized_cfg

    if runtime_kind == "linux_bin":
        if not norm_entry_file:
            raise DomainError(400, "invalid_entry_file", "Linux 程序必须指定入口可执行文件")
        ui_mode = str(cfg.get("ui_mode") or "gui_vnc")
        if ui_mode not in {"gui_vnc", "tui_ssh", "headless_batch"}:
            raise DomainError(400, "invalid_ui_mode", "ui_mode 必须是 gui_vnc、tui_ssh 或 headless_batch")
        cpu_cores = max(1, min(8, int(cfg.get("cpu_cores") or 2)))
        memory_mb = max(512, min(16384, int(cfg.get("memory_mb") or 2048)))
        sidecar_mode = str(cfg.get("sidecar_mode") or "output_dir_auto")
        if sidecar_mode not in {"output_dir_auto", "local_http_sdk"}:
            sidecar_mode = "output_dir_auto"
        normalized_cfg = {
            "ui_mode": ui_mode,
            "cpu_cores": cpu_cores,
            "memory_mb": memory_mb,
            "sidecar_mode": sidecar_mode if integration_tier == "tier2_sdk" else "none",
            "result_globs": str(cfg.get("result_globs") or "*.vtk,*.vtp,*.csv").strip()[:200],
        }
        return norm_entry_file, "", normalized_cfg

    if runtime_kind == "remote_instance":
        hostname = str(cfg.get("hostname") or "").strip()
        if not hostname:
            raise DomainError(400, "missing_hostname", "申报远程资源必须填写目标主机地址")
        port = max(1, min(65535, int(cfg.get("port") or 3389)))
        protocol = str(cfg.get("protocol") or "rdp").lower()
        if protocol not in {"rdp", "vnc", "ssh"}:
            raise DomainError(400, "invalid_protocol", "协议必须是 rdp、vnc 或 ssh")
        normalized_cfg = {
            "hostname": hostname,
            "port": port,
            "protocol": protocol,
            "remote_app_alias": str(cfg.get("remote_app_alias") or "").strip()[:200],
            "max_concurrent": max(1, min(256, int(cfg.get("max_concurrent") or 1))),
        }
        return "", "", normalized_cfg

    raise DomainError(400, "invalid_runtime_kind", f"不支持的运行形态: {runtime_kind}")


class UserAppService:
    """管理用户自定义仿真 App 的上传探包、防重、版本共存与七态审核流转。"""

    def __init__(
        self,
        repo: Any,
        policy_service: UserAppPolicyService,
        *,
        packages_root: Path | None = None,
        on_runtime_catalog_changed: Callable[[str], None] | None = None,
    ):
        self._repo = repo
        self._policy_service = policy_service
        self._packages_root = Path(packages_root or get_app_packages_root()).resolve()
        self._on_runtime_catalog_changed = on_runtime_catalog_changed

    def _notify_cache_invalidation(self, runtime_kind: str) -> None:
        if runtime_kind in {"win_exe", "linux_bin", "remote_instance"} and self._on_runtime_catalog_changed:
            self._on_runtime_catalog_changed(runtime_kind)

    @property
    def staging_dir(self) -> Path:
        path = self._packages_root / "_staging"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def inspect_uploaded_package(
        self,
        file_path: Path,
        original_filename: str,
        runtime_kind: str,
        *,
        precomputed_sha256: str | None = None,
    ) -> dict[str, Any]:
        """对上传暂存文件执行魔数校验、ZipSlip 防护与入口文件自动探测。"""
        sha256 = precomputed_sha256 or compute_file_sha256(file_path)
        size_bytes = file_path.stat().st_size
        lower_name = original_filename.lower()
        inspection: dict[str, Any] = {
            "sha256": sha256,
            "size_bytes": size_bytes,
            "original_filename": original_filename,
            "runtime_kind": runtime_kind,
            "html_candidates": [],
            "html_entries": [],
            "real_html_count": 0,
            "supports_auto_hub": False,
            "exe_candidates": [],
            "exec_candidates": [],
            "suggested_entry": "",
            "binary_info": None,
            "needed_libraries": [],
            "sdk_detection": None,
        }
        try:
            if runtime_kind == "static_h5":
                if not lower_name.endswith(".zip"):
                    raise PackageInspectionError("纯前端 H5 应用请上传 .zip 压缩包")
                zip_info = inspect_zip_archive(file_path)
                inspection["html_candidates"] = zip_info["html_candidates"]
                inspection["html_entries"] = zip_info["html_entries"]
                inspection["real_html_count"] = zip_info["real_html_count"]
                inspection["supports_auto_hub"] = zip_info["supports_auto_hub"]
                inspection["suggested_entry"] = zip_info["suggested_html"]
                if not zip_info["html_candidates"]:
                    raise PackageInspectionError("压缩包内未检测到任何 .html 入口文件")
            elif runtime_kind == "win_exe":
                if lower_name.endswith(".exe"):
                    inspection["binary_info"] = inspect_pe_file(file_path)
                    inspection["exe_candidates"] = [original_filename]
                    inspection["suggested_entry"] = original_filename
                elif lower_name.endswith(".zip"):
                    zip_info = inspect_zip_archive(file_path)
                    inspection["exe_candidates"] = zip_info["exe_candidates"]
                    inspection["suggested_entry"] = zip_info["suggested_exe"]
                    if not zip_info["exe_candidates"]:
                        raise PackageInspectionError("压缩包内未检测到任何 .exe 入口文件")
                else:
                    raise PackageInspectionError("Windows 应用请上传 .exe 单文件或 .zip 便携目录包")
            elif runtime_kind == "linux_bin":
                if lower_name.endswith((".tar.gz", ".tgz")):
                    tar_info = inspect_tar_gz_archive(file_path)
                    inspection["exec_candidates"] = tar_info["exec_candidates"]
                    inspection["suggested_entry"] = tar_info["suggested_entry"]
                elif lower_name.endswith(".appimage"):
                    with open(file_path, "rb") as handle:
                        head = handle.read(64)
                    inspection["binary_info"] = inspect_elf_bytes(head)
                    inspection["exec_candidates"] = [original_filename]
                    inspection["suggested_entry"] = original_filename
                else:
                    with open(file_path, "rb") as handle:
                        head = handle.read(64)
                    inspection["binary_info"] = inspect_elf_bytes(head)
                    inspection["needed_libraries"] = parse_elf64_needed_libraries(file_path)
                    inspection["exec_candidates"] = [original_filename]
                    inspection["suggested_entry"] = original_filename
            else:
                raise PackageInspectionError(f"运行形态 {runtime_kind} 无需上传安装包")
        except PackageInspectionError as exc:
            raise DomainError(400, "package_inspection_failed", str(exc)) from exc

        inspection["sdk_detection"] = detect_sdk_in_package(file_path, original_filename, runtime_kind)
        return inspection

    def _check_dedup_constraints(
        self,
        *,
        name: str,
        business_category: str,
        package_sha256: str | None = None,
        normalized_entry_url: str | None = None,
        exclude_app_id: int | None = None,
        conn=None,
    ) -> None:
        policies = self._policy_service.get_policies()
        if policies["disallow_duplicate_name"]:
            scope_category = business_category if policies["duplicate_name_scope"] == "category" else None
            dup = self._repo.find_duplicate_name(
                normalize_app_name(name),
                business_category=scope_category,
                exclude_app_id=exclude_app_id,
                conn=conn,
            )
            if dup:
                raise DomainError(409, "duplicate_app_name", f"已存在同名应用「{dup['name']}」，请更换名称")

        if policies["disallow_duplicate_artifact"]:
            dup_art = self._repo.find_duplicate_artifact(
                package_sha256=package_sha256 or None,
                normalized_entry_url=normalized_entry_url or None,
                exclude_app_id=exclude_app_id,
                conn=conn,
            )
            if dup_art:
                reason = "安装包内容（SHA-256）" if dup_art.get("match_kind") == "sha256" else "外部入口 URL"
                raise DomainError(
                    409,
                    "duplicate_artifact",
                    f"{reason}与现有应用「{dup_art['name']}」重复，已按管控策略拦截",
                )

    def _validate_icon(self, icon_value: str) -> str:
        raw = str(icon_value or "desktop").strip()
        if raw.lower().startswith("<svg"):
            try:
                return sanitize_svg_icon(raw)
            except PackageInspectionError as exc:
                raise DomainError(400, "unsafe_svg_icon", str(exc)) from exc
        if len(raw) > 100:
            raise DomainError(400, "invalid_icon", "图标标识过长")
        return raw or "desktop"

    def _promote_staged_package(
        self,
        *,
        staged_token: str | None,
        app_code: str,
        app_name: str,
        version: str,
        runtime_kind: str,
        entry_file: str,
    ) -> tuple[str | None, str | None, int | None, str]:
        if not staged_token:
            return None, None, None, entry_file
        clean_token = str(staged_token).strip()
        if not clean_token.isalnum():
            raise DomainError(400, "invalid_upload_token", "上传暂存令牌非法")
        candidates = [
            p for p in self.staging_dir.glob(f"{clean_token}.*")
            if p.suffix.lower() not in {".meta", ".part"}
        ]
        if not candidates:
            raise DomainError(404, "staged_upload_not_found", "上传暂存文件已失效，请重新上传")
        staged_file = candidates[0]
        sha256 = compute_file_sha256(staged_file)
        size_bytes = staged_file.stat().st_size

        target_rel = f"{app_code}/v{version}"
        target_dir = (self._packages_root / target_rel).resolve()
        if not str(target_dir).startswith(str(self._packages_root) + os.sep):
            raise DomainError(400, "invalid_package_path", "包存放路径非法")
        if target_dir.exists():
            shutil.rmtree(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)

        resolved_entry = entry_file
        if runtime_kind == "static_h5" and staged_file.suffix.lower() == ".zip":
            zip_info = inspect_zip_archive(staged_file) if entry_file == AUTO_HUB_SENTINEL else None
            safe_extract_zip(staged_file, target_dir)
            if entry_file == AUTO_HUB_SENTINEL and zip_info is not None:
                hub_html = generate_multi_tool_hub_html(app_name, zip_info["html_entries"])
                (target_dir / AUTO_HUB_FILENAME).write_text(hub_html, encoding="utf-8")
                resolved_entry = AUTO_HUB_FILENAME
            try:
                staged_file.unlink(missing_ok=True)
            except OSError:
                pass
        elif runtime_kind == "win_exe" and staged_file.suffix.lower() == ".zip":
            safe_extract_zip(staged_file, target_dir)
            bundle_dest = target_dir / ".portal_bundle.zip"
            try:
                os.replace(staged_file, bundle_dest)
            except OSError:
                shutil.move(str(staged_file), str(bundle_dest))
        elif runtime_kind == "linux_bin" and (
            staged_file.name.lower().endswith(".tar.gz") or staged_file.suffix.lower() == ".tgz"
        ):
            safe_extract_tar_gz(staged_file, target_dir)
            if entry_file:
                entry_path = (target_dir / Path(entry_file.replace("\\", "/").lstrip("/"))).resolve()
                if entry_path.is_file() and str(entry_path).startswith(str(target_dir) + os.sep):
                    try:
                        os.chmod(entry_path, 0o755)
                    except OSError:
                        pass
            try:
                staged_file.unlink(missing_ok=True)
            except OSError:
                pass
        else:
            dest_name = Path(entry_file).name if entry_file else staged_file.name
            dest_file = target_dir / dest_name
            try:
                os.replace(staged_file, dest_file)
            except OSError:
                shutil.move(str(staged_file), str(dest_file))
            if runtime_kind == "linux_bin":
                try:
                    os.chmod(dest_file, 0o755)
                except OSError:
                    pass
        try:
            (self.staging_dir / f"{clean_token}.meta").unlink(missing_ok=True)
        except OSError:
            pass
        return target_rel, sha256, size_bytes, resolved_entry

    def check_duplicate_name(self, name: str, business_category: str, exclude_app_id: int | None = None) -> dict[str, Any]:
        policies = self._policy_service.get_policies()
        if not policies["disallow_duplicate_name"]:
            return {"duplicate": False, "existing_name": None}
        scope_category = business_category if policies["duplicate_name_scope"] == "category" else None
        dup = self._repo.find_duplicate_name(
            normalize_app_name(name),
            business_category=scope_category,
            exclude_app_id=exclude_app_id,
        )
        return {"duplicate": bool(dup), "existing_name": dup["name"] if dup else None}

    def _locate_staged_package(self, staged_token: str | None) -> Path | None:
        if not staged_token:
            return None
        clean_token = str(staged_token).strip()
        if not clean_token.isalnum():
            raise DomainError(400, "invalid_upload_token", "上传暂存令牌非法")
        candidates = [
            p for p in self.staging_dir.glob(f"{clean_token}.*")
            if p.suffix.lower() not in {".meta", ".part"}
        ]
        if not candidates:
            raise DomainError(404, "staged_upload_not_found", "上传暂存文件已失效，请重新上传")
        return candidates[0]

    def create_draft(
        self,
        *,
        owner_user_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        category = str(payload.get("business_category") or "").strip()
        runtime_kind = str(payload.get("runtime_kind") or "").strip()
        _validate_runtime_combination(category, runtime_kind)

        staged_token = payload.get("staged_upload_token")
        staged_file = self._locate_staged_package(staged_token) if staged_token else None
        raw_sdk_mode = payload.get("sdk_mode")
        raw_tier = payload.get("integration_tier")
        detection: dict[str, Any] | None = None
        if category != "compute_tool" and staged_file is not None and (raw_sdk_mode in (None, "auto")):
            detection = detect_sdk_in_package(staged_file, staged_file.name, runtime_kind)

        sdk_mode, integration_tier, sdk_status, sdk_detection_source = resolve_sdk_state(
            business_category=category,
            sdk_mode=raw_sdk_mode,
            legacy_integration_tier=raw_tier,
            detection=detection,
        )

        name = str(payload.get("name") or "").strip()
        if len(name) < 2 or len(name) > 64:
            raise DomainError(400, "invalid_name", "应用名称长度须在 2 到 64 个字符之间")

        raw_code = str(payload.get("app_code") or "").strip()
        try:
            app_code = validate_app_code(raw_code) if raw_code else slugify_app_code(name)
            version = validate_semver(str(payload.get("version") or "1.0.0"))
        except PackageInspectionError as exc:
            raise DomainError(400, "invalid_identifier", str(exc)) from exc

        visibility = str(payload.get("visibility") or "public").strip()
        if visibility not in {"private", "department", "public"}:
            raise DomainError(400, "invalid_visibility", "可见范围必须是 private、department 或 public")

        icon = self._validate_icon(str(payload.get("icon") or "desktop"))
        summary = str(payload.get("summary") or "").strip()[:500]
        manual_md = str(payload.get("manual_md") or "")[:20000]

        entry_file, norm_entry_url, norm_form_cfg = _validate_and_normalize_form_config(
            runtime_kind=runtime_kind,
            integration_tier=integration_tier,
            entry_file=str(payload.get("entry_file") or ""),
            entry_url=str(payload.get("entry_url") or ""),
            raw_config=payload.get("form_config") or {},
        )

        package_rel_path = payload.get("package_rel_path")
        package_sha256 = payload.get("package_sha256")
        package_size_bytes = payload.get("package_size_bytes")

        with self._repo.dedup_lock() as conn:
            try:
                code_taken = self._repo.find_app_by_code(app_code, include_archived=True, conn=conn)
            except TypeError:
                code_taken = self._repo.find_app_by_code(app_code, conn=conn)
            if code_taken:
                app_code = f"{app_code[:40]}-{uuid.uuid4().hex[:6]}"

            if staged_token:
                package_rel_path, package_sha256, package_size_bytes, entry_file = self._promote_staged_package(
                    staged_token=staged_token,
                    app_code=app_code,
                    app_name=name,
                    version=version,
                    runtime_kind=runtime_kind,
                    entry_file=entry_file,
                )

            self._check_dedup_constraints(
                name=name,
                business_category=category,
                package_sha256=package_sha256,
                normalized_entry_url=norm_entry_url,
                conn=conn,
            )

            app_row = self._repo.create_app(
                {
                    "app_key": f"user-app-{app_code}",
                    "app_code": app_code,
                    "name": name,
                    "normalized_name": normalize_app_name(name),
                    "app_kind": LEGACY_APP_KIND_MAP.get(runtime_kind, "web_app"),
                    "business_category": category,
                    "runtime_kind": runtime_kind,
                    "integration_tier": integration_tier,
                    "sdk_mode": sdk_mode,
                    "sdk_status": sdk_status,
                    "sdk_detection_source": sdk_detection_source,
                    "visibility": visibility,
                    "icon": icon if not icon.lower().startswith("<svg") else "custom-svg",
                    "summary": summary,
                    "description": manual_md,
                    "owner_user_id": owner_user_id,
                    "review_status": "draft",
                },
                conn=conn,
            )
            version_row = self._repo.create_version(
                {
                    "app_id": int(app_row["id"]),
                    "version": version,
                    "review_status": "draft",
                    "package_rel_path": package_rel_path,
                    "package_sha256": package_sha256,
                    "package_size_bytes": package_size_bytes,
                    "normalized_entry_url": norm_entry_url or None,
                    "entry_file": entry_file or None,
                    "form_config_json": norm_form_cfg,
                    "manual_md": manual_md,
                },
                conn=conn,
            )
            app_row = self._repo.update_app(
                int(app_row["id"]),
                {"editing_version_id": int(version_row["id"])},
                conn=conn,
            )
        return {"app": app_row, "editing_version": version_row, "runtime_descriptor": build_generated_runtime_descriptor(app_row, version_row)}

    def _require_owner_or_admin(self, app_row: dict[str, Any], *, actor_id: int, is_admin: bool) -> None:
        if is_admin:
            return
        if int(app_row.get("owner_user_id") or 0) != int(actor_id):
            raise DomainError(403, "forbidden", "无权操作他人应用")

    def update_draft(
        self,
        app_id: int,
        *,
        actor_id: int,
        is_admin: bool,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        app_row = self._repo.get_app(app_id)
        if not app_row:
            raise DomainError(404, "app_not_found", "应用不存在")
        self._require_owner_or_admin(app_row, actor_id=actor_id, is_admin=is_admin)

        editing_id = app_row.get("editing_version_id")
        if not editing_id:
            raise DomainError(409, "no_editable_revision", "当前没有可编辑草稿，请先发起版本升级或修订")
        version_row = self._repo.get_version(int(editing_id))
        if not version_row:
            raise DomainError(404, "version_not_found", "修订版本不存在")
        if version_row["review_status"] == "pending_review":
            raise DomainError(409, "review_locked", "待审核状态已锁定，请先撤回审核后再编辑")
        if version_row["review_status"] not in {"draft", "rejected"}:
            raise DomainError(409, "version_immutable", "当前版本状态不可原地修改，请新建修订版本")

        next_name = str(payload.get("name") or app_row["name"]).strip()
        next_version = str(payload.get("version") or version_row["version"]).strip()
        try:
            next_version = validate_semver(next_version)
        except PackageInspectionError as exc:
            raise DomainError(400, "invalid_version", str(exc)) from exc

        staged_token = payload.get("staged_upload_token")
        staged_file = self._locate_staged_package(staged_token) if staged_token else None
        raw_sdk_mode = payload.get("sdk_mode") if payload.get("sdk_mode") is not None else app_row.get("sdk_mode")
        raw_tier = payload.get("integration_tier")
        detection: dict[str, Any] | None = None
        if str(app_row["business_category"]) != "compute_tool" and staged_file is not None and raw_sdk_mode in (None, "auto"):
            detection = detect_sdk_in_package(staged_file, staged_file.name, str(app_row["runtime_kind"]))

        next_sdk_mode, next_tier, next_sdk_status, next_detection_source = resolve_sdk_state(
            business_category=str(app_row["business_category"]),
            sdk_mode=raw_sdk_mode,
            legacy_integration_tier=raw_tier,
            detection=detection,
            existing_sdk_status=str(app_row.get("sdk_status") or "l1_only"),
            existing_detection_source=str(app_row.get("sdk_detection_source") or "none"),
        )

        entry_file, norm_entry_url, norm_form_cfg = _validate_and_normalize_form_config(
            runtime_kind=str(app_row["runtime_kind"]),
            integration_tier=next_tier,
            entry_file=str(payload.get("entry_file") if payload.get("entry_file") is not None else (version_row.get("entry_file") or "")),
            entry_url=str(payload.get("entry_url") if payload.get("entry_url") is not None else (version_row.get("normalized_entry_url") or "")),
            raw_config=payload.get("form_config") if payload.get("form_config") is not None else (version_row.get("form_config_json") or {}),
        )
        package_rel_path = version_row.get("package_rel_path")
        package_sha256 = version_row.get("package_sha256")
        package_size_bytes = version_row.get("package_size_bytes")
        if staged_token:
            package_rel_path, package_sha256, package_size_bytes, entry_file = self._promote_staged_package(
                staged_token=staged_token,
                app_code=str(app_row["app_code"]),
                app_name=next_name,
                version=next_version,
                runtime_kind=str(app_row["runtime_kind"]),
                entry_file=entry_file,
            )

        with self._repo.dedup_lock() as conn:
            self._check_dedup_constraints(
                name=next_name,
                business_category=str(app_row["business_category"]),
                package_sha256=package_sha256,
                normalized_entry_url=norm_entry_url,
                exclude_app_id=app_id,
                conn=conn,
            )
            updated_ver = self._repo.update_version(
                int(editing_id),
                {
                    "version": next_version,
                    "review_status": "draft",
                    "package_rel_path": package_rel_path,
                    "package_sha256": package_sha256,
                    "package_size_bytes": package_size_bytes,
                    "normalized_entry_url": norm_entry_url or None,
                    "entry_file": entry_file or None,
                    "form_config_json": norm_form_cfg,
                    "manual_md": str(payload.get("manual_md") if payload.get("manual_md") is not None else (version_row.get("manual_md") or "")),
                    "reject_reason": None,
                },
                conn=conn,
            )
            app_fields: dict[str, Any] = {
                "name": next_name,
                "normalized_name": normalize_app_name(next_name),
                "integration_tier": next_tier,
                "sdk_mode": next_sdk_mode,
                "sdk_status": next_sdk_status,
                "sdk_detection_source": next_detection_source,
            }
            if payload.get("summary") is not None:
                app_fields["summary"] = str(payload["summary"]).strip()[:500]
            if payload.get("visibility") in {"private", "department", "public"}:
                app_fields["visibility"] = payload["visibility"]
            updated_app = self._repo.update_app(app_id, app_fields, conn=conn)
        return {"app": updated_app, "editing_version": updated_ver}

    def create_revision(
        self,
        app_id: int,
        *,
        actor_id: int,
        is_admin: bool,
        new_version: str,
    ) -> dict[str, Any]:
        app_row = self._repo.get_app(app_id)
        if not app_row:
            raise DomainError(404, "app_not_found", "应用不存在")
        self._require_owner_or_admin(app_row, actor_id=actor_id, is_admin=is_admin)
        if app_row.get("editing_version_id"):
            existing_edit = self._repo.get_version(int(app_row["editing_version_id"]))
            if existing_edit and existing_edit["review_status"] == "pending_review":
                raise DomainError(409, "review_in_progress", "已有待审核修订，请先撤回或等待管理员审核")
            if existing_edit and existing_edit["review_status"] in {"draft", "rejected"}:
                return {"app": app_row, "editing_version": existing_edit}

        try:
            clean_ver = validate_semver(new_version)
        except PackageInspectionError as exc:
            raise DomainError(400, "invalid_version", str(exc)) from exc

        base = self._repo.get_version(int(app_row["published_version_id"])) if app_row.get("published_version_id") else None
        policies = self._policy_service.get_policies()

        if policies["version_coexistence_mode"] == "strict_overwrite" and base:
            rev = self._repo.update_version(
                int(base["id"]),
                {"version": clean_ver, "review_status": "draft", "reject_reason": None},
            )
            app_row = self._repo.update_app(app_id, {"editing_version_id": int(rev["id"])})
            return {"app": app_row, "editing_version": rev}

        rev = self._repo.create_version(
            {
                "app_id": app_id,
                "version": clean_ver,
                "review_status": "draft",
                "package_rel_path": base.get("package_rel_path") if base else None,
                "package_sha256": base.get("package_sha256") if base else None,
                "package_size_bytes": base.get("package_size_bytes") if base else None,
                "normalized_entry_url": base.get("normalized_entry_url") if base else None,
                "entry_file": base.get("entry_file") if base else None,
                "form_config_json": base.get("form_config_json") if base else {},
                "manual_md": base.get("manual_md") if base else "",
            }
        )
        app_row = self._repo.update_app(app_id, {"editing_version_id": int(rev["id"])})
        return {"app": app_row, "editing_version": rev}

    def submit_for_review(self, app_id: int, *, actor_id: int, is_admin: bool) -> dict[str, Any]:
        app_row = self._repo.get_app(app_id)
        if not app_row:
            raise DomainError(404, "app_not_found", "应用不存在")
        self._require_owner_or_admin(app_row, actor_id=actor_id, is_admin=is_admin)
        editing_id = app_row.get("editing_version_id")
        if not editing_id:
            raise DomainError(409, "no_editable_revision", "没有可提交审核的草稿版本")
        ver = self._repo.get_version(int(editing_id))
        if not ver or ver["review_status"] not in {"draft", "rejected"}:
            raise DomainError(409, "invalid_state_transition", "当前版本状态不能提交审核")

        policies = self._policy_service.get_policies()
        auto_publish = (
            policies["private_h5_auto_publish"]
            and app_row.get("visibility") == "private"
            and app_row.get("runtime_kind") == "static_h5"
        )
        if auto_publish:
            return self.admin_approve(app_id, publish_immediately=True, admin_user_id=actor_id)

        updated_ver = self._repo.update_version(
            int(editing_id),
            {"review_status": "pending_review", "submit_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")},
        )
        app_fields: dict[str, Any] = {}
        if not app_row.get("published_version_id"):
            app_fields["review_status"] = "pending_review"
        updated_app = self._repo.update_app(app_id, app_fields) if app_fields else app_row
        return {"app": updated_app, "editing_version": updated_ver, "auto_published": False}

    def withdraw_review(self, app_id: int, *, actor_id: int, is_admin: bool) -> dict[str, Any]:
        app_row = self._repo.get_app(app_id)
        if not app_row:
            raise DomainError(404, "app_not_found", "应用不存在")
        self._require_owner_or_admin(app_row, actor_id=actor_id, is_admin=is_admin)
        editing_id = app_row.get("editing_version_id")
        ver = self._repo.get_version(int(editing_id)) if editing_id else None
        if not ver or ver["review_status"] != "pending_review":
            raise DomainError(409, "invalid_state_transition", "当前不是待审核状态，无法撤回")

        updated_ver = self._repo.update_version(int(editing_id), {"review_status": "draft"})
        app_fields = {"review_status": "draft"} if not app_row.get("published_version_id") else {}
        updated_app = self._repo.update_app(app_id, app_fields) if app_fields else app_row
        return {"app": updated_app, "editing_version": updated_ver}

    def author_unpublish(self, app_id: int, *, actor_id: int, is_admin: bool) -> dict[str, Any]:
        app_row = self._repo.get_app(app_id)
        if not app_row:
            raise DomainError(404, "app_not_found", "应用不存在")
        self._require_owner_or_admin(app_row, actor_id=actor_id, is_admin=is_admin)
        if app_row["review_status"] != "published":
            raise DomainError(409, "invalid_state_transition", "仅已上架应用支持主动下架")
        updated = self._repo.update_app(
            app_id,
            {"review_status": "unpublished", "unpublished_by": "author", "unpublished_reason": "作者主动下架"},
        )
        self._notify_cache_invalidation(str(app_row["runtime_kind"]))
        return {"app": updated}

    def author_republish(self, app_id: int, *, actor_id: int, is_admin: bool) -> dict[str, Any]:
        app_row = self._repo.get_app(app_id)
        if not app_row:
            raise DomainError(404, "app_not_found", "应用不存在")
        self._require_owner_or_admin(app_row, actor_id=actor_id, is_admin=is_admin)
        if app_row["review_status"] != "unpublished":
            raise DomainError(409, "invalid_state_transition", "仅已下架应用可重新上架")
        if str(app_row.get("unpublished_by") or "") == "admin" and not is_admin:
            raise DomainError(403, "admin_unpublished_requires_review", "管理员强制下架的应用必须整改后重新提交审核")
        if not app_row.get("published_version_id"):
            raise DomainError(409, "no_published_version", "没有已过审的可上架版本，请先提交审核")
        updated = self._repo.update_app(
            app_id,
            {"review_status": "published", "unpublished_by": None, "unpublished_reason": None},
        )
        self._notify_cache_invalidation(str(app_row["runtime_kind"]))
        return {"app": updated}

    def admin_approve(self, app_id: int, *, publish_immediately: bool = True, admin_user_id: int) -> dict[str, Any]:
        app_row = self._repo.get_app(app_id)
        if not app_row:
            raise DomainError(404, "app_not_found", "应用不存在")
        editing_id = app_row.get("editing_version_id")
        ver = self._repo.get_version(int(editing_id)) if editing_id else None
        if not ver or ver["review_status"] not in {"pending_review", "draft", "approved"}:
            raise DomainError(409, "invalid_state_transition", "当前没有待审批版本")

        policies = self._policy_service.get_policies()
        coexistence = policies["version_coexistence_mode"]
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        next_status = "published" if publish_immediately else "approved"

        updated_ver = self._repo.update_version(
            int(editing_id),
            {
                "review_status": next_status,
                "reviewed_by": admin_user_id,
                "reviewed_at": now_str,
                "reject_reason": None,
            },
        )
        app_fields: dict[str, Any] = {
            "editing_version_id": None,
            "unpublished_by": None,
            "unpublished_reason": None,
        }
        if publish_immediately:
            if coexistence in {"single_replace", "strict_overwrite"}:
                self._repo.archive_other_published_versions(
                    app_id,
                    int(editing_id),
                    mark_purge_pending=bool(policies["auto_purge_superseded_packages"]),
                )
            app_fields["published_version_id"] = int(editing_id)
            app_fields["review_status"] = "published"
        elif not app_row.get("published_version_id"):
            app_fields["review_status"] = "approved"

        updated_app = self._repo.update_app(app_id, app_fields)
        if publish_immediately:
            self._notify_cache_invalidation(str(app_row["runtime_kind"]))
        return {"app": updated_app, "published_version": updated_ver, "coexistence_mode": coexistence}

    def admin_reject(self, app_id: int, *, reason: str, admin_user_id: int) -> dict[str, Any]:
        clean_reason = str(reason or "").strip()
        if not clean_reason:
            raise DomainError(400, "reject_reason_required", "驳回审核必须填写具体原因")
        app_row = self._repo.get_app(app_id)
        if not app_row:
            raise DomainError(404, "app_not_found", "应用不存在")
        editing_id = app_row.get("editing_version_id")
        ver = self._repo.get_version(int(editing_id)) if editing_id else None
        if not ver or ver["review_status"] != "pending_review":
            raise DomainError(409, "invalid_state_transition", "仅待审核版本可执行驳回")

        updated_ver = self._repo.update_version(
            int(editing_id),
            {
                "review_status": "rejected",
                "reviewed_by": admin_user_id,
                "reviewed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "reject_reason": clean_reason[:1000],
            },
        )
        app_fields = {"review_status": "rejected"} if not app_row.get("published_version_id") else {}
        updated_app = self._repo.update_app(app_id, app_fields) if app_fields else app_row
        return {"app": updated_app, "editing_version": updated_ver}

    def admin_force_unpublish(
        self,
        app_id: int,
        *,
        reason: str,
        terminate_active_tasks: bool = False,
        admin_user_id: int,
    ) -> dict[str, Any]:
        _ = admin_user_id
        app_row = self._repo.get_app(app_id)
        if not app_row:
            raise DomainError(404, "app_not_found", "应用不存在")
        clean_reason = str(reason or "管理员强制下架").strip()[:500]
        updated = self._repo.update_app(
            app_id,
            {
                "review_status": "unpublished",
                "unpublished_by": "admin",
                "unpublished_reason": clean_reason,
            },
        )
        cancelled_count = self._repo.cancel_active_tasks_for_app(app_id) if terminate_active_tasks else 0
        self._notify_cache_invalidation(str(app_row["runtime_kind"]))
        return {"app": updated, "cancelled_task_count": cancelled_count}

    def archive_app(self, app_id: int, *, actor_id: int, is_admin: bool) -> dict[str, Any]:
        app_row = self._repo.get_app(app_id)
        if not app_row:
            raise DomainError(404, "app_not_found", "应用不存在")
        self._require_owner_or_admin(app_row, actor_id=actor_id, is_admin=is_admin)
        updated = self._repo.update_app(app_id, {"review_status": "archived", "is_active": 0})
        self._notify_cache_invalidation(str(app_row["runtime_kind"]))
        return {"app": updated}

    def compute_version_diff(self, app_id: int) -> dict[str, Any]:
        app_row = self._repo.get_app(app_id)
        if not app_row:
            raise DomainError(404, "app_not_found", "应用不存在")
        pub = self._repo.get_version(int(app_row["published_version_id"])) if app_row.get("published_version_id") else None
        edt = self._repo.get_version(int(app_row["editing_version_id"])) if app_row.get("editing_version_id") else None
        fields = ("version", "entry_file", "normalized_entry_url", "package_sha256", "manual_md", "form_config_json")
        changes = []
        for field in fields:
            before = pub.get(field) if pub else None
            after = edt.get(field) if edt else None
            if before != after:
                changes.append({"field": field, "before": before, "after": after})
        return {"app_id": app_id, "published_version": pub, "editing_version": edt, "changes": changes}

    def list_plaza_apps(
        self,
        *,
        user_id: int,
        is_admin: bool = False,
        business_category: str | None = None,
        runtime_kind: str | None = None,
        keyword: str | None = None,
    ) -> list[dict[str, Any]]:
        user_dept = self._repo.get_user_department(user_id)
        kw = str(keyword or "").strip().lower()
        items = []
        for row in self._repo.list_apps_for_plaza():
            visibility = str(row.get("visibility") or "public")
            owner_id = int(row.get("owner_user_id") or 0)
            if not is_admin and owner_id != user_id:
                if visibility == "private":
                    continue
                if visibility == "department" and (not user_dept or user_dept != str(row.get("owner_department") or "").strip()):
                    continue
            if business_category and row.get("business_category") != business_category:
                continue
            if runtime_kind and row.get("runtime_kind") != runtime_kind:
                continue
            if kw:
                hay = f"{row.get('name', '')} {row.get('summary', '')} {row.get('app_code', '')}".lower()
                if kw not in hay:
                    continue
            items.append(row)
        return items

    def purge_superseded_packages(self) -> int:
        """优雅排空清理被替换的旧包目录：仅当零活跃任务引用时物理删除。"""
        purged = 0
        for row in self._repo.list_purge_pending_versions():
            app_id = int(row["app_id"])
            if self._repo.count_active_tasks_for_app(app_id) > 0:
                continue
            rel = str(row.get("package_rel_path") or "").strip()
            if rel:
                target_dir = (self._packages_root / rel).resolve()
                if str(target_dir).startswith(str(self._packages_root) + os.sep) and target_dir.exists():
                    shutil.rmtree(target_dir, ignore_errors=True)
            self._repo.mark_version_purged(int(row["id"]))
            purged += 1
        return purged

    def cleanup_stale_staging_files(self, max_age_hours: int = 24) -> int:
        """清理超时未提交的暂存上传包与分片元数据，防止 _staging 目录膨胀。"""
        staging = self._packages_root / "_staging"
        if not staging.is_dir():
            return 0
        cutoff = datetime.now().timestamp() - max(1, int(max_age_hours)) * 3600
        removed = 0
        for item in list(staging.iterdir()):
            if not item.is_file():
                continue
            try:
                if item.stat().st_mtime < cutoff:
                    item.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                continue
        return removed
