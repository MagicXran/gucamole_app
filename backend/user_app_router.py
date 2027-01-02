"""用户侧仿真 App 广场、三卡片上传探包与生命周期流转 API。"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.audit import log_action
from backend.auth import JWT_SECRET, get_current_user
from backend.database import db
from backend.domain_events import DomainError
from backend.models import UserInfo
from backend.package_inspector import APP_CODE_RE, HASH_CHUNK_BYTES, SEMVER_RE
from backend.request_utils import get_client_ip
from backend.user_app_policy_service import UserAppPolicyService
from backend.user_app_repository import MySQLUserAppRepository
from backend.user_app_service import UserAppService

USER_APP_UPLOAD_CHUNK_BYTES = 4 * 1024 * 1024
MAX_USER_APP_PACKAGE_BYTES = 2 * 1024 * 1024 * 1024
RUNTIME_PACKAGE_TOKEN_TTL_SECONDS = 8 * 3600
_UPLOAD_ID_RE = re.compile(r"^[a-f0-9]{32}$")
_RUNTIME_TOKEN_RE = re.compile(r"^[0-9]{10,12}\.[a-f0-9]{32}$")


def create_runtime_package_token(
    app_code: str,
    version: str,
    package_sha256: str,
    *,
    ttl_seconds: int = RUNTIME_PACKAGE_TOKEN_TTL_SECONDS,
) -> str:
    """为 Windows RDS 受控启动器签发短时效、只读、绑定单一版本 SHA-256 的拉包令牌（不含用户 JWT）。"""
    exp = int(time.time()) + max(60, int(ttl_seconds))
    msg = f"userapp-pkg-v1:{app_code}|{version}|{package_sha256.lower()}|{exp}".encode("utf-8")
    sig = hmac.new(str(JWT_SECRET).encode("utf-8"), msg, hashlib.sha256).hexdigest()[:32]
    return f"{exp}.{sig}"


def verify_runtime_package_token(token: str, app_code: str, version: str, package_sha256: str) -> bool:
    if not _RUNTIME_TOKEN_RE.match(str(token or "")):
        return False
    exp_str, sig_hex = token.split(".", 1)
    try:
        exp = int(exp_str)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    msg = f"userapp-pkg-v1:{app_code}|{version}|{package_sha256.lower()}|{exp}".encode("utf-8")
    expected = hmac.new(str(JWT_SECRET).encode("utf-8"), msg, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(sig_hex, expected)


def _safe_package_suffix(filename: str) -> str:
    clean_name = Path(filename or "package.bin").name
    suffix = "".join(Path(clean_name).suffixes[-2:]) if clean_name.lower().endswith(".tar.gz") else Path(clean_name).suffix
    if not suffix or len(suffix) > 16:
        return ".bin"
    return suffix.lower()


def _validate_upload_id_or_400(upload_id: str) -> str:
    cleaned = str(upload_id or "").strip().lower()
    if not _UPLOAD_ID_RE.match(cleaned):
        raise HTTPException(status_code=400, detail={"code": "invalid_upload_id", "message": "无效的上传任务标识"})
    return cleaned


def _append_chunk_sync(part_path: Path, data: bytes) -> None:
    with open(part_path, "ab") as handle:
        handle.write(data)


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
    integration_tier: Optional[Literal["tier1_launch", "tier2_sdk"]] = None
    sdk_mode: Optional[Literal["auto", "disabled", "enabled"]] = None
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
    sdk_mode: Optional[Literal["auto", "disabled", "enabled"]] = None
    summary: Optional[str] = Field(default=None, max_length=500)
    manual_md: Optional[str] = Field(default=None, max_length=20000)
    entry_file: Optional[str] = Field(default=None, max_length=500)
    entry_url: Optional[str] = Field(default=None, max_length=1000)
    staged_upload_token: Optional[str] = Field(default=None, max_length=64)
    form_config: Optional[dict[str, Any]] = None


class RevisionCreateRequest(BaseModel):
    version: str = Field(..., min_length=1, max_length=64)


class UserAppUploadInitRequest(BaseModel):
    runtime_kind: Literal["static_h5", "win_exe", "linux_bin"]
    filename: str = Field(..., min_length=1, max_length=255)
    size_bytes: int = Field(..., gt=0, le=MAX_USER_APP_PACKAGE_BYTES)
    fast_fingerprint: str = Field(default="", max_length=128)


class UserAppUploadCompleteRequest(BaseModel):
    upload_id: str = Field(..., min_length=32, max_length=32)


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
    suffix = _safe_package_suffix(filename)
    token = uuid.uuid4().hex
    staged_path = user_app_service.staging_dir / f"{token}{suffix}"
    try:
        digest = hashlib.sha256()
        with open(staged_path, "wb") as dst:
            while True:
                chunk = file.file.read(HASH_CHUNK_BYTES)
                if not chunk:
                    break
                dst.write(chunk)
                digest.update(chunk)
        info = user_app_service.inspect_uploaded_package(
            staged_path,
            filename,
            runtime_kind,
            precomputed_sha256=digest.hexdigest(),
        )
    except DomainError as exc:
        staged_path.unlink(missing_ok=True)
        raise exc.to_http_exception() from exc
    except Exception as exc:
        staged_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail={"code": "upload_failed", "message": str(exc)}) from exc

    return {"staged_upload_token": token, **info}


@router.post("/upload/init")
def init_chunked_upload(
    req: UserAppUploadInitRequest,
    user: UserInfo = Depends(get_current_user),
):
    filename = Path(req.filename).name
    suffix = _safe_package_suffix(filename)
    staging = user_app_service.staging_dir
    fingerprint = str(req.fast_fingerprint or "").strip()

    if fingerprint:
        for meta_path in sorted(staging.glob("*.meta"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if (
                int(meta.get("user_id") or 0) != user.user_id
                or meta.get("runtime_kind") != req.runtime_kind
                or meta.get("filename") != filename
                or int(meta.get("size_bytes") or 0) != req.size_bytes
                or str(meta.get("fast_fingerprint") or "") != fingerprint
            ):
                continue
            existing_id = meta_path.stem
            if not _UPLOAD_ID_RE.match(existing_id):
                continue
            if meta.get("state") == "completed":
                staged_file = staging / f"{existing_id}{meta.get('suffix', suffix)}"
                if staged_file.is_file() and staged_file.stat().st_size == req.size_bytes:
                    inspect_cache = meta.get("inspect_result")
                    return {
                        "upload_id": existing_id,
                        "offset": req.size_bytes,
                        "chunk_size": USER_APP_UPLOAD_CHUNK_BYTES,
                        "already_complete": True,
                        "staged_upload_token": existing_id,
                        "inspect_result": inspect_cache if isinstance(inspect_cache, dict) else None,
                    }
            elif meta.get("state") == "uploading":
                part_file = staging / f"{existing_id}.part"
                if part_file.is_file():
                    current_offset = part_file.stat().st_size
                    if 0 <= current_offset <= req.size_bytes:
                        return {
                            "upload_id": existing_id,
                            "offset": current_offset,
                            "chunk_size": USER_APP_UPLOAD_CHUNK_BYTES,
                            "already_complete": current_offset == req.size_bytes,
                            "staged_upload_token": None,
                            "inspect_result": None,
                        }

    upload_id = uuid.uuid4().hex
    meta_path = staging / f"{upload_id}.meta"
    part_path = staging / f"{upload_id}.part"
    meta_payload = {
        "upload_id": upload_id,
        "user_id": user.user_id,
        "runtime_kind": req.runtime_kind,
        "filename": filename,
        "suffix": suffix,
        "size_bytes": req.size_bytes,
        "fast_fingerprint": fingerprint,
        "state": "uploading",
        "created_at": time.time(),
    }
    meta_path.write_text(json.dumps(meta_payload, ensure_ascii=False), encoding="utf-8")
    part_path.touch()
    return {
        "upload_id": upload_id,
        "offset": 0,
        "chunk_size": USER_APP_UPLOAD_CHUNK_BYTES,
        "already_complete": False,
        "staged_upload_token": None,
        "inspect_result": None,
    }


@router.post("/upload/chunk")
async def append_chunked_upload(
    upload_id: str = Form(...),
    offset: int = Form(...),
    chunk: UploadFile = File(...),
    user: UserInfo = Depends(get_current_user),
):
    clean_id = _validate_upload_id_or_400(upload_id)
    staging = user_app_service.staging_dir
    meta_path = staging / f"{clean_id}.meta"
    part_path = staging / f"{clean_id}.part"
    if not meta_path.is_file() or not part_path.is_file():
        raise HTTPException(status_code=404, detail={"code": "upload_not_found", "message": "上传任务不存在或已过期"})
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail={"code": "upload_meta_corrupt", "message": "上传元数据损坏"}) from exc
    if int(meta.get("user_id") or 0) != user.user_id:
        raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "无权操作他人上传任务"})
    if meta.get("state") != "uploading":
        raise HTTPException(status_code=409, detail={"code": "upload_already_finished", "message": "该上传任务已结束"})

    current_size = part_path.stat().st_size
    if offset != current_size:
        raise HTTPException(
            status_code=409,
            detail={"code": "offset_mismatch", "message": f"分片偏移不匹配（期望 {current_size}，收到 {offset}）", "expected_offset": current_size},
        )
    data = await chunk.read()
    expected_total = int(meta.get("size_bytes") or 0)
    new_size = current_size + len(data)
    if new_size > expected_total:
        part_path.unlink(missing_ok=True)
        meta_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail={"code": "size_exceeded", "message": "上传字节数超过声明文件大小"})

    await asyncio.to_thread(_append_chunk_sync, part_path, data)
    return {"upload_id": clean_id, "offset": new_size, "complete": new_size >= expected_total}


@router.post("/upload/complete")
def complete_chunked_upload(
    req: UserAppUploadCompleteRequest,
    user: UserInfo = Depends(get_current_user),
):
    clean_id = _validate_upload_id_or_400(req.upload_id)
    staging = user_app_service.staging_dir
    meta_path = staging / f"{clean_id}.meta"
    if not meta_path.is_file():
        raise HTTPException(status_code=404, detail={"code": "upload_not_found", "message": "上传任务不存在或已过期"})
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail={"code": "upload_meta_corrupt", "message": "上传元数据损坏"}) from exc
    if int(meta.get("user_id") or 0) != user.user_id:
        raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "无权操作他人上传任务"})

    suffix = str(meta.get("suffix") or ".bin")
    staged_path = staging / f"{clean_id}{suffix}"
    if meta.get("state") == "completed" and staged_path.is_file():
        cached = meta.get("inspect_result")
        if isinstance(cached, dict):
            return {"staged_upload_token": clean_id, **cached}
        info = user_app_service.inspect_uploaded_package(staged_path, str(meta["filename"]), str(meta["runtime_kind"]))
        return {"staged_upload_token": clean_id, **info}

    part_path = staging / f"{clean_id}.part"
    if not part_path.is_file():
        raise HTTPException(status_code=404, detail={"code": "upload_part_missing", "message": "暂存分片文件缺失"})
    expected_total = int(meta.get("size_bytes") or 0)
    actual_size = part_path.stat().st_size
    if actual_size != expected_total:
        raise HTTPException(
            status_code=400,
            detail={"code": "upload_incomplete", "message": f"上传未完成（已传 {actual_size} / {expected_total} 字节）"},
        )

    os.replace(part_path, staged_path)
    try:
        info = user_app_service.inspect_uploaded_package(staged_path, str(meta["filename"]), str(meta["runtime_kind"]))
    except DomainError as exc:
        staged_path.unlink(missing_ok=True)
        meta_path.unlink(missing_ok=True)
        raise exc.to_http_exception() from exc
    except Exception as exc:
        staged_path.unlink(missing_ok=True)
        meta_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail={"code": "upload_failed", "message": str(exc)}) from exc

    meta["state"] = "completed"
    meta["completed_at"] = time.time()
    meta["inspect_result"] = info
    try:
        meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return {"staged_upload_token": clean_id, **info}


@router.delete("/upload/{upload_id}")
def cancel_chunked_upload(
    upload_id: str,
    user: UserInfo = Depends(get_current_user),
):
    clean_id = _validate_upload_id_or_400(upload_id)
    staging = user_app_service.staging_dir
    meta_path = staging / f"{clean_id}.meta"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            meta = {}
        if meta and int(meta.get("user_id") or 0) != user.user_id:
            raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "无权取消他人上传任务"})
    for target in (staging / f"{clean_id}.part", meta_path):
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
    return {"status": "cancelled", "upload_id": clean_id}


@router.get("/runtime-packages/{token}/{app_code}/{version}")
def download_signed_runtime_package(token: str, app_code: str, version: str):
    """供 Windows RDS 宿主按需拉取已过审 win_exe 包（HMAC 绑定版本与 SHA-256，Fail-Closed）。"""
    clean_code = str(app_code or "").strip().lower()
    clean_ver = str(version or "").strip()
    if not APP_CODE_RE.match(clean_code) or not SEMVER_RE.match(clean_ver):
        raise HTTPException(status_code=400, detail={"code": "invalid_package_coords", "message": "应用标识或版本号非法"})

    app_row = app_repo.find_app_by_code(clean_code)
    if not app_row:
        raise HTTPException(status_code=404, detail={"code": "app_not_found", "message": "应用不存在"})
    full_app = app_repo.get_app(int(app_row["id"]))
    if (
        not full_app
        or not full_app.get("is_active", 1)
        or str(full_app.get("runtime_kind") or "") != "win_exe"
        or str(full_app.get("review_status") or "") in {"archived", "unpublished"}
    ):
        raise HTTPException(status_code=403, detail={"code": "app_unavailable", "message": "应用已下架或不可运行"})

    versions = app_repo.list_app_versions(int(full_app["id"]), include_archived=False)
    ver = next((row for row in versions if str(row.get("version") or "") == clean_ver), None)
    if not ver or not ver.get("package_rel_path") or not ver.get("package_sha256"):
        raise HTTPException(status_code=404, detail={"code": "package_not_found", "message": "版本包不存在"})

    expected_sha = str(ver["package_sha256"]).lower()
    if not verify_runtime_package_token(token, clean_code, clean_ver, expected_sha):
        raise HTTPException(status_code=403, detail={"code": "invalid_runtime_token", "message": "拉包凭证无效或已过期"})

    root = user_app_service._packages_root
    pkg_dir = (root / str(ver["package_rel_path"])).resolve()
    if not str(pkg_dir).startswith(str(root) + os.sep) or not pkg_dir.is_dir():
        raise HTTPException(status_code=404, detail={"code": "package_dir_missing", "message": "包目录不存在"})

    bundle_zip = pkg_dir / ".portal_bundle.zip"
    if bundle_zip.is_file():
        return FileResponse(
            path=str(bundle_zip),
            filename=f"{clean_code}-v{clean_ver}.zip",
            media_type="application/zip",
            headers={"X-Package-SHA256": expected_sha, "X-Package-Format": "zip"},
        )

    entry_name = Path(str(ver.get("entry_file") or "")).name
    target = (pkg_dir / entry_name).resolve() if entry_name else None
    if not target or not target.is_file() or not str(target).startswith(str(pkg_dir) + os.sep):
        raise HTTPException(status_code=404, detail={"code": "entry_not_found", "message": "入口文件不存在"})
    return FileResponse(
        path=str(target),
        filename=target.name,
        media_type="application/octet-stream",
        headers={"X-Package-SHA256": expected_sha, "X-Package-Format": "exe"},
    )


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
    if str(app_row.get("business_category") or "") == "compute_tool":
        raise HTTPException(status_code=400, detail={"code": "compute_tool_l1_only", "message": "仿真计算工具仅支持 L1 轻量打开，不支持签发 SDK 凭证"})
    if str(app_row.get("sdk_mode") or "auto") == "disabled":
        raise HTTPException(status_code=400, detail={"code": "sdk_disabled", "message": "该应用已设置为强制纯 L1 模式，请先切回自动识别或启用 SDK 后再签发凭证"})
    from backend.app_sdk_gateway_router import gateway_service

    creds = gateway_service.rotate_credentials(app_id)
    next_status = str(app_row.get("sdk_status") or "l1_only")
    next_source = str(app_row.get("sdk_detection_source") or "none")
    if next_status == "l1_only":
        next_status = "l2_detected"
    if next_source == "none":
        next_source = "credentials"
    app_repo.update_app(
        app_id,
        {
            "sdk_status": next_status,
            "sdk_detection_source": next_source,
        },
    )
    log_action(
        user.user_id,
        user.username,
        "user_app_rotate_credentials",
        "catalog_app",
        app_id,
        str(app_row["name"]),
        ip_address=get_client_ip(request),
    )
    return {**creds, "sdk_status": next_status, "sdk_detection_source": next_source}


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
    """按五级调度规则启动已上架的自研 Windows (.exe) 或 Linux (.AppImage/.tar.gz/ELF) 应用。"""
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
    if runtime_kind not in {"win_exe", "linux_bin"}:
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
    from backend.router import resolve_remote_session_external_url
    dynamic_external_url = resolve_remote_session_external_url(scheme, host)
    sdk_endpoint = f"{scheme}://{host}/api/app-sdk/v1" if host else ""
    internal_sdk_endpoint = "http://portal-backend:8000/api/app-sdk/v1"

    form_cfg = ver.get("form_config_json") or {}
    pkg_dir = user_app_service._packages_root / str(ver.get("package_rel_path") or "")
    package_sha256 = str(ver.get("package_sha256") or "").strip().lower() or None
    integration_tier = str(app_row.get("integration_tier") or "tier1_launch")

    from backend.admin_execution_node_router import execution_node_service
    from backend.router import (
        _build_all_connections_with_errors,
        build_user_linux_bin_connection,
        build_user_win_exe_connection,
        guac_service,
        resolve_portal_package_base_url,
    )

    if runtime_kind == "linux_bin":
        ui_mode = str(form_cfg.get("ui_mode") or "gui_vnc")
        if ui_mode not in {"gui_vnc", "tui_ssh", "headless_batch"}:
            ui_mode = "gui_vnc"
        try:
            decision = execution_node_service.schedule_for_app(
                app_row=app_row,
                version_row=ver,
                required_arch="x64",
                extra_capabilities=(ui_mode,),
            )
        except DomainError as exc:
            raise exc.to_http_exception() from exc

        from backend.app_sdk_gateway_router import gateway_service
        from backend.linux_container_runner import linux_container_runner

        cpu_cores = int(form_cfg.get("cpu_cores") or 2)
        memory_mb = int(form_cfg.get("memory_mb") or 2048)

        if ui_mode == "headless_batch":
            task_row = gateway_service.create_task(
                app_id=app_id,
                user_id=user.user_id,
                title=f"{app_row['name']} v{ver['version']}",
                entry_path=str(ver["entry_file"]),
                params={"runtime_kind": "linux_bin", "ui_mode": ui_mode, "version": ver["version"], "node_key": decision.node.node_key},
                task_kind="external_app_task",
            )
            task_id = str(task_row["task_id"])
            app_token: str | None = None
            if integration_tier == "tier2_sdk":
                department = app_repo.get_user_department(user.user_id)
                app_token = gateway_service.mint_app_session_token(
                    app_id=app_id,
                    user_id=user.user_id,
                    username=user.username,
                    department=department,
                )

            lease_id = execution_node_service.record_launch_lease(
                node_id=decision.node.id,
                app_id=app_id,
                version=str(ver["version"]),
                package_sha256=package_sha256,
                user_id=user.user_id,
                task_id=task_id,
                container_name=f"nercar-linux-batch-{task_id.lower()}",
                ui_mode=ui_mode,
                status="running",
            )

            def _on_batch_done(exit_code: int, log_lines: list[str], output_dir: Path) -> None:
                try:
                    if log_lines:
                        gateway_service.append_logs(
                            task_id,
                            app_id=app_id,
                            user_id=user.user_id,
                            items=[
                                {"seq_no": idx, "level": "info", "message": ln[:1000]}
                                for idx, ln in enumerate(log_lines[-100:], start=1)
                            ],
                        )
                    # 自动归档 /output 产物到个人空间 Output/<task_id>/（跳过符号链接防越界）
                    if output_dir.is_dir():
                        user_out_root = (gateway_service._drive_root / f"portal_u{user.user_id}" / "Output" / task_id).resolve()
                        files = [p for p in output_dir.rglob("*") if p.is_file() and not p.is_symlink()]
                        if files:
                            user_out_root.mkdir(parents=True, exist_ok=True)
                            import shutil
                            for fp in files:
                                resolved_fp = fp.resolve()
                                if not str(resolved_fp).startswith(str(output_dir.resolve()) + os.sep):
                                    continue
                                rel = fp.relative_to(output_dir)
                                dest = (user_out_root / rel).resolve()
                                if not str(dest).startswith(str(user_out_root) + os.sep):
                                    continue
                                dest.parent.mkdir(parents=True, exist_ok=True)
                                shutil.copy2(resolved_fp, dest)
                                gateway_service.register_artifact(
                                    task_id,
                                    app_id=app_id,
                                    user_id=user.user_id,
                                    artifact_kind="workspace_output",
                                    display_name=rel.as_posix(),
                                    relative_path=f"Output/{task_id}/{rel.as_posix()}",
                                    size_bytes=dest.stat().st_size,
                                )
                    detail = gateway_service.get_task_detail_for_user(task_id, user_id=user.user_id, is_admin=True)
                    if detail.get("cancel_requested") or str(detail.get("status") or "") in {"succeeded", "failed", "cancelled"}:
                        pass
                    elif exit_code == 0:
                        gateway_service.complete_task(
                            task_id,
                            app_id=app_id,
                            user_id=user.user_id,
                            result_summary={"exit_code": 0, "node_key": decision.node.node_key},
                        )
                    else:
                        gateway_service.fail_task(
                            task_id,
                            app_id=app_id,
                            user_id=user.user_id,
                            error_message=f"Linux 容器退出码 {exit_code}",
                        )
                finally:
                    execution_node_service.release_lease(lease_id, status="released" if exit_code == 0 else "failed")

            try:
                run_info = linux_container_runner.launch_batch(
                    user_id=user.user_id,
                    app_id=app_id,
                    task_id=task_id,
                    package_rel_path=str(ver.get("package_rel_path") or ""),
                    entry_file=str(ver["entry_file"]),
                    cpu_cores=cpu_cores,
                    memory_mb=memory_mb,
                    integration_tier=integration_tier,
                    sdk_endpoint=internal_sdk_endpoint if integration_tier == "tier2_sdk" else None,
                    app_token=app_token,
                    on_finished=_on_batch_done,
                )
            except DomainError as exc:
                execution_node_service.release_lease(lease_id, status="failed")
                gateway_service.fail_task(task_id, app_id=app_id, user_id=user.user_id, error_message=exc.message)
                raise exc.to_http_exception() from exc

            log_action(
                user.user_id,
                user.username,
                "user_app_launch_linux_batch",
                "catalog_app",
                app_id,
                str(app_row["name"]),
                detail={"version": ver["version"], "task_id": task_id, "node_key": decision.node.node_key, "quota": run_info["quota"]},
                ip_address=get_client_ip(request),
            )
            return {
                "status": "started",
                "redirect_url": "",
                "connection_name": "",
                "app_id": app_id,
                "app_name": str(app_row["name"]),
                "version": str(ver["version"]),
                "runtime_kind": runtime_kind,
                "ui_mode": ui_mode,
                "integration_tier": integration_tier,
                "node_id": decision.node.id,
                "node_key": decision.node.node_key,
                "node_name": decision.node.display_name,
                "schedule_reason": decision.reason,
                "task_id": task_id,
                "quota": run_info["quota"],
            }

        # Interactive Linux: gui_vnc / tui_ssh
        task_id_ui: str | None = None
        app_token_ui: str | None = None
        if integration_tier == "tier2_sdk":
            task_row = gateway_service.create_task(
                app_id=app_id,
                user_id=user.user_id,
                title=f"{app_row['name']} v{ver['version']}",
                entry_path=str(ver["entry_file"]),
                params={"runtime_kind": "linux_bin", "ui_mode": ui_mode, "version": ver["version"], "node_key": decision.node.node_key},
                task_kind="external_app_task",
            )
            task_id_ui = str(task_row["task_id"])
            department = app_repo.get_user_department(user.user_id)
            app_token_ui = gateway_service.mint_app_session_token(
                app_id=app_id,
                user_id=user.user_id,
                username=user.username,
                department=department,
            )

        lease_id = execution_node_service.record_launch_lease(
            node_id=decision.node.id,
            app_id=app_id,
            version=str(ver["version"]),
            package_sha256=package_sha256,
            user_id=user.user_id,
            task_id=task_id_ui,
            container_name=f"nercar-linux-u{user.user_id}-a{app_id}",
            ui_mode=ui_mode,
            status="running",
        )
        try:
            run_info = linux_container_runner.launch_interactive(
                user_id=user.user_id,
                app_id=app_id,
                ui_mode=ui_mode,
                package_rel_path=str(ver.get("package_rel_path") or ""),
                entry_file=str(ver["entry_file"]),
                cpu_cores=cpu_cores,
                memory_mb=memory_mb,
                jwt_secret=str(JWT_SECRET),
                task_id=task_id_ui,
                sdk_endpoint=internal_sdk_endpoint if task_id_ui else None,
                app_token=app_token_ui,
                on_exited=lambda code: execution_node_service.release_lease(lease_id, status="released" if code == 0 else "failed"),
            )
        except DomainError as exc:
            execution_node_service.release_lease(lease_id, status="failed")
            raise exc.to_http_exception() from exc

        guac_username = f"portal_u{user.user_id}"
        try:
            connections, _ = _build_all_connections_with_errors(user.user_id)
            connection_name, linux_conn = build_user_linux_bin_connection(
                user_id=user.user_id,
                app_id=app_id,
                ui_mode=ui_mode,
            )
            connections.update(linux_conn)
            redirect_url = await guac_service.launch_connection(
                username=guac_username,
                connections=connections,
                target_connection_name=connection_name,
                external_url=dynamic_external_url,
            )
        except Exception as exc:
            linux_container_runner.stop_and_remove_container(run_info["container_name"])
            execution_node_service.release_lease(lease_id, status="failed")
            raise HTTPException(
                status_code=502,
                detail={"code": "remote_session_launch_failed", "message": f"远程会话通道启动失败: {exc}"},
            ) from exc

        log_action(
            user.user_id,
            user.username,
            "user_app_launch_linux_ui",
            "catalog_app",
            app_id,
            str(app_row["name"]),
            detail={"version": ver["version"], "ui_mode": ui_mode, "node_key": decision.node.node_key, "quota": run_info["quota"]},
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
            "ui_mode": ui_mode,
            "integration_tier": integration_tier,
            "node_id": decision.node.id,
            "node_key": decision.node.node_key,
            "node_name": decision.node.display_name,
            "schedule_reason": decision.reason,
            "task_id": task_id_ui,
            "quota": run_info["quota"],
        }

    # --- win_exe 多机五级选机与 P4 按节点连接路由 ---
    safe_args = str(form_cfg.get("safe_args_template") or "")
    package_format = "zip" if (pkg_dir / ".portal_bundle.zip").is_file() else "exe"
    portal_pkg_base = resolve_portal_package_base_url(request_scheme=scheme, request_host=host)
    package_url: str | None = None
    if portal_pkg_base and package_sha256:
        pkg_token = create_runtime_package_token(str(app_row["app_code"]), str(ver["version"]), package_sha256)
        package_url = f"{portal_pkg_base}/api/user-apps/runtime-packages/{pkg_token}/{app_row['app_code']}/{ver['version']}"

    selected_node = None
    schedule_reason = "默认 Windows RDS 节点"
    rds_template = None
    all_win_nodes = execution_node_service.list_nodes(os_type="windows")

    if all_win_nodes:
        try:
            decision = execution_node_service.schedule_for_app(
                app_row=app_row,
                version_row=ver,
                required_arch="x64",
            )
        except DomainError as exc:
            raise exc.to_http_exception() from exc
        selected_node = decision.node
        schedule_reason = decision.reason
        rds_template = execution_node_service.get_rdp_template(selected_node.id)
        if not rds_template:
            raise HTTPException(
                status_code=409,
                detail={"code": "rds_template_missing", "message": f"执行节点 {selected_node.node_key} 缺少 RDP 认证模板"},
            )

    task_id: str | None = None
    app_token = None
    if integration_tier == "tier2_sdk":
        from backend.app_sdk_gateway_router import gateway_service

        task_row = gateway_service.create_task(
            app_id=app_id,
            user_id=user.user_id,
            title=f"{app_row['name']} v{ver['version']}",
            entry_path=str(ver["entry_file"]),
            params={
                "runtime_kind": "win_exe",
                "version": ver["version"],
                "node_key": selected_node.node_key if selected_node else None,
            },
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

    connections, _ = _build_all_connections_with_errors(user.user_id)
    try:
        connection_name, win_conn, rds_host = build_user_win_exe_connection(
            user_id=user.user_id,
            app_id=app_id,
            app_code=str(app_row["app_code"]),
            version=str(ver["version"]),
            entry_file=str(ver["entry_file"]),
            sha256=package_sha256,
            package_url=package_url,
            package_format=package_format,
            safe_args=safe_args,
            task_id=task_id,
            sdk_endpoint=sdk_endpoint if task_id else None,
            app_token=app_token,
            rds_template=rds_template,
            node_id=selected_node.id if selected_node else None,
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
            detail={"code": "remote_session_launch_failed", "message": f"远程会话通道启动失败: {exc}"},
        ) from exc

    if selected_node is not None:
        try:
            execution_node_service.record_launch_lease(
                node_id=selected_node.id,
                app_id=app_id,
                version=str(ver["version"]),
                package_sha256=package_sha256,
                user_id=user.user_id,
                task_id=task_id,
                ui_mode="remoteapp",
                status="running" if task_id else "released",
            )
        except Exception:
            pass

    log_action(
        user.user_id,
        user.username,
        "user_app_launch_win_exe",
        "catalog_app",
        app_id,
        str(app_row["name"]),
        detail={
            "version": ver["version"],
            "integration_tier": integration_tier,
            "task_id": task_id,
            "rds_host": rds_host,
            "node_key": selected_node.node_key if selected_node else None,
            "schedule_reason": schedule_reason,
        },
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
        "node_id": selected_node.id if selected_node else None,
        "node_key": selected_node.node_key if selected_node else None,
        "node_name": selected_node.display_name if selected_node else None,
        "schedule_reason": schedule_reason,
        "task_id": task_id,
        "sdk_endpoint": sdk_endpoint if task_id else None,
    }
