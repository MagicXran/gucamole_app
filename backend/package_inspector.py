"""上传安装包安全探包与边界校验模块（零执行、流式读取、ZipSlip/SSRF/SVG XSS 防护）。"""

from __future__ import annotations

import hashlib
import ipaddress
import os
import re
import shutil
import socket
import struct
import tarfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit, urlunsplit

MAX_SVG_BYTES = 512 * 1024
MAX_ARCHIVE_ENTRIES = 5000
MAX_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
HASH_CHUNK_BYTES = 1024 * 1024

APP_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(-[A-Za-z0-9.]+)?$")
SAFE_ARG_FORBIDDEN_RE = re.compile(r"[\r\n&|<>^%`;]")
SAFE_ARG_TOKEN_RE = re.compile(r"\{([^{}]+)\}")
ALLOWED_SAFE_ARG_TOKENS = frozenset({"workspace_dir", "output_dir", "task_id"})

BLOCKED_INTERNAL_HOSTS = frozenset({
    "localhost",
    "guac-sql",
    "guac-web",
    "guacd",
    "portal-backend",
    "nginx",
    "mysql",
    "redis",
    "metadata.google.internal",
})

SVG_DANGEROUS_PATTERNS = (
    re.compile(r"<\s*script\b", re.IGNORECASE),
    re.compile(r"<\s*foreignobject\b", re.IGNORECASE),
    re.compile(r"<\s*iframe\b", re.IGNORECASE),
    re.compile(r"<!\s*entity\b", re.IGNORECASE),
    re.compile(r"<!\s*doctype\b", re.IGNORECASE),
    re.compile(r"\bon[a-z]+\s*=", re.IGNORECASE),
    re.compile(r"javascript\s*:", re.IGNORECASE),
    re.compile(r"data\s*:\s*text/html", re.IGNORECASE),
)


class PackageInspectionError(ValueError):
    """上传包或配置未通过安全边界校验。"""


def normalize_app_name(name: str) -> str:
    return " ".join(str(name or "").strip().split()).lower()


def validate_app_code(code: str) -> str:
    cleaned = str(code or "").strip().lower()
    if not APP_CODE_RE.match(cleaned):
        raise PackageInspectionError("app_code 仅允许 2-48 位小写字母、数字和连字符，且须以字母或数字开头")
    return cleaned


def slugify_app_code(name: str, fallback_suffix: str = "app") -> str:
    ascii_part = re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")
    if len(ascii_part) >= 2:
        return ascii_part[:48].rstrip("-")
    digest = hashlib.sha256(str(name or fallback_suffix).encode("utf-8")).hexdigest()[:8]
    return f"sim-{digest}"


def validate_semver(version: str) -> str:
    cleaned = str(version or "").strip().lstrip("vV")
    if not SEMVER_RE.match(cleaned):
        raise PackageInspectionError("版本号必须符合语义化格式，例如 1.0.0 或 1.2.0-beta.1")
    return cleaned


def validate_safe_args_template(raw_args: str) -> str:
    text = str(raw_args or "").strip()
    if not text:
        return ""
    if len(text) > 500:
        raise PackageInspectionError("启动参数模板长度不能超过 500 字符")
    if SAFE_ARG_FORBIDDEN_RE.search(text):
        raise PackageInspectionError("启动参数模板包含不允许的控制或 Shell 元字符")
    tokens = SAFE_ARG_TOKEN_RE.findall(text)
    unknown = sorted({tok for tok in tokens if tok not in ALLOWED_SAFE_ARG_TOKENS})
    if unknown:
        raise PackageInspectionError(f"启动参数模板包含未登记占位符: {', '.join(unknown)}")
    return text


def compute_file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(HASH_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _validate_archive_member_path(raw_name: str) -> PurePosixPath:
    if "\x00" in raw_name:
        raise PackageInspectionError(f"压缩包包含空字符非法路径: {raw_name!r}")
    normalized = raw_name.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise PackageInspectionError(f"压缩包包含绝对路径（已拦截 ZipSlip）: {raw_name}")
    pure = PurePosixPath(normalized)
    if any(part == ".." for part in pure.parts):
        raise PackageInspectionError(f"压缩包包含父目录穿越路径（已拦截 ZipSlip）: {raw_name}")
    return pure


def _decode_zip_filename(info: zipfile.ZipInfo) -> str:
    """兼容 Windows 压缩工具生成的 GBK/GB18030 中文文件名，避免被误解为 CP437 乱码。"""
    if info.flag_bits & 0x800:
        return info.filename
    try:
        raw = info.filename.encode("cp437")
    except UnicodeEncodeError:
        return info.filename
    for encoding in ("utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return info.filename


def inspect_zip_archive(
    zip_path: Path,
    *,
    max_entries: int = MAX_ARCHIVE_ENTRIES,
    max_uncompressed_bytes: int = MAX_UNCOMPRESSED_BYTES,
) -> dict[str, Any]:
    """流式读取 ZIP 中央目录树，不解压文件内容进内存。"""
    if not zipfile.is_zipfile(zip_path):
        raise PackageInspectionError("上传文件不是有效的 ZIP 压缩包")

    total_entries = 0
    total_size = 0
    html_candidates: list[str] = []
    exe_candidates: list[str] = []
    has_root_index = False

    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            total_entries += 1
            if total_entries > max_entries:
                raise PackageInspectionError(f"压缩包文件数量超过上限（{max_entries}）")

            # 检测 POSIX symlink
            unix_mode = (info.external_attr >> 16) & 0o170000
            member_name = _decode_zip_filename(info)
            if unix_mode == 0o120000:
                raise PackageInspectionError(f"压缩包不允许包含符号链接: {member_name}")

            pure = _validate_archive_member_path(member_name)
            if info.is_dir():
                continue

            total_size += max(0, int(info.file_size))
            if total_size > max_uncompressed_bytes:
                raise PackageInspectionError("压缩包解压后总大小超过安全上限（2 GiB）")

            rel = pure.as_posix()
            lower = rel.lower()
            if lower.endswith((".html", ".htm")):
                html_candidates.append(rel)
                if lower == "index.html":
                    has_root_index = True
            if lower.endswith(".exe"):
                exe_candidates.append(rel)

    html_candidates.sort(key=lambda p: (p.count("/"), p.lower() != "index.html", p.lower()))
    exe_candidates.sort(key=lambda p: (p.count("/"), p.lower()))
    return {
        "archive_kind": "zip",
        "entry_count": total_entries,
        "uncompressed_bytes": total_size,
        "html_candidates": html_candidates,
        "exe_candidates": exe_candidates,
        "suggested_html": "index.html" if has_root_index else (html_candidates[0] if html_candidates else ""),
        "suggested_exe": exe_candidates[0] if exe_candidates else "",
    }


def safe_extract_zip(zip_path: Path, target_dir: Path) -> None:
    target_root = target_dir.resolve()
    target_root.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            unix_mode = (info.external_attr >> 16) & 0o170000
            member_name = _decode_zip_filename(info)
            if unix_mode == 0o120000:
                raise PackageInspectionError(f"压缩包不允许包含符号链接: {member_name}")
            pure = _validate_archive_member_path(member_name)
            if not pure.parts:
                continue
            dest = (target_root / Path(*pure.parts)).resolve()
            if dest != target_root and not str(dest).startswith(str(target_root) + os.sep):
                raise PackageInspectionError(f"解压目标越界: {member_name}")
            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)


def inspect_pe_bytes(data: bytes) -> dict[str, Any]:
    if len(data) < 64 or data[:2] != b"MZ":
        raise PackageInspectionError("文件缺少有效的 Windows PE（MZ）头")
    pe_offset = struct.unpack_from("<I", data, 0x3C)[0]
    if pe_offset + 24 > len(data) or data[pe_offset : pe_offset + 4] != b"PE\x00\x00":
        raise PackageInspectionError("文件缺少有效的 PE\\0\\0 签名")
    machine = struct.unpack_from("<H", data, pe_offset + 4)[0]
    arch_map = {
        0x8664: "x64",
        0x014C: "x86",
        0xAA64: "arm64",
    }
    return {
        "format": "pe",
        "machine": hex(machine),
        "arch": arch_map.get(machine, "unknown"),
    }


def inspect_pe_file(path: Path) -> dict[str, Any]:
    with open(path, "rb") as handle:
        head = handle.read(4096)
    return inspect_pe_bytes(head)


def inspect_elf_bytes(data: bytes) -> dict[str, Any]:
    if len(data) < 64 or data[:4] != b"\x7fELF":
        raise PackageInspectionError("文件缺少有效的 Linux ELF（\\x7fELF）魔数头")
    ei_class = data[4]
    ei_data = data[5]
    if ei_class not in (1, 2):
        raise PackageInspectionError("无法识别的 ELF 位宽标识")
    endian = "<" if ei_data == 1 else ">"
    e_type, e_machine = struct.unpack_from(f"{endian}HH", data, 16)
    arch_map = {0x3E: "x86_64", 0x03: "x86", 0xB7: "aarch64"}
    type_map = {2: "ET_EXEC", 3: "ET_DYN"}
    return {
        "format": "elf",
        "bits": 64 if ei_class == 2 else 32,
        "arch": arch_map.get(e_machine, f"unknown({e_machine})"),
        "elf_type": type_map.get(e_type, f"other({e_type})"),
    }


def parse_elf64_needed_libraries(path: Path) -> list[str]:
    """纯 Python 解析 ELF64 PT_DYNAMIC/DT_NEEDED，绝不执行不可信二进制。"""
    with open(path, "rb") as handle:
        data = handle.read()
    info = inspect_elf_bytes(data[:64])
    if info["bits"] != 64:
        return []
    endian = "<" if data[5] == 1 else ">"
    e_phoff = struct.unpack_from(f"{endian}Q", data, 32)[0]
    e_phentsize, e_phnum = struct.unpack_from(f"{endian}HH", data, 54)

    dynamic_offset = None
    dynamic_size = 0
    segments: list[tuple[int, int, int]] = []  # (vaddr, filesz, offset)
    for idx in range(e_phnum):
        off = e_phoff + idx * e_phentsize
        if off + 56 > len(data):
            break
        p_type, _p_flags, p_offset, p_vaddr, _p_paddr, p_filesz = struct.unpack_from(f"{endian}IIQQQQ", data, off)
        if p_type == 1:  # PT_LOAD
            segments.append((p_vaddr, p_filesz, p_offset))
        elif p_type == 2:  # PT_DYNAMIC
            dynamic_offset = p_offset
            dynamic_size = p_filesz

    if dynamic_offset is None or dynamic_offset + dynamic_size > len(data):
        return []

    needed_offsets: list[int] = []
    strtab_vaddr: int | None = None
    pos = dynamic_offset
    while pos + 16 <= dynamic_offset + dynamic_size:
        d_tag, d_val = struct.unpack_from(f"{endian}QQ", data, pos)
        pos += 16
        if d_tag == 0:  # DT_NULL
            break
        if d_tag == 1:  # DT_NEEDED
            needed_offsets.append(d_val)
        elif d_tag == 5:  # DT_STRTAB
            strtab_vaddr = d_val

    if strtab_vaddr is None or not needed_offsets:
        return []

    strtab_file_off = None
    for vaddr, filesz, file_off in segments:
        if vaddr <= strtab_vaddr < vaddr + filesz:
            strtab_file_off = file_off + (strtab_vaddr - vaddr)
            break
    if strtab_file_off is None:
        return []

    libs: list[str] = []
    for name_off in needed_offsets:
        start = strtab_file_off + name_off
        if start >= len(data):
            continue
        end = data.find(b"\x00", start)
        if end > start:
            libs.append(data[start:end].decode("utf-8", errors="replace"))
    return libs


def inspect_tar_gz_archive(
    tar_path: Path,
    *,
    max_entries: int = MAX_ARCHIVE_ENTRIES,
    max_uncompressed_bytes: int = MAX_UNCOMPRESSED_BYTES,
) -> dict[str, Any]:
    total_entries = 0
    total_size = 0
    exec_candidates: list[str] = []
    with tarfile.open(tar_path, "r:*") as tf:
        for member in tf.getmembers():
            total_entries += 1
            if total_entries > max_entries:
                raise PackageInspectionError(f"压缩包文件数量超过上限（{max_entries}）")
            if member.issym() or member.islnk() or member.isdev():
                raise PackageInspectionError(f"tar 包不允许包含链接或设备文件: {member.name}")
            pure = _validate_archive_member_path(member.name)
            if member.isdir():
                continue
            total_size += max(0, int(member.size))
            if total_size > max_uncompressed_bytes:
                raise PackageInspectionError("tar 包解压总大小超过安全上限（2 GiB）")
            rel = pure.as_posix()
            if (member.mode & 0o111) or rel.lower().endswith((".appimage", ".sh", ".bin")):
                exec_candidates.append(rel)
    exec_candidates.sort(key=lambda p: (p.count("/"), p.lower()))
    return {
        "archive_kind": "tar_gz",
        "entry_count": total_entries,
        "uncompressed_bytes": total_size,
        "exec_candidates": exec_candidates,
        "suggested_entry": exec_candidates[0] if exec_candidates else "",
    }


def sanitize_svg_icon(svg_text: str) -> str:
    raw_bytes = svg_text.encode("utf-8")
    if len(raw_bytes) > MAX_SVG_BYTES:
        raise PackageInspectionError("SVG 图标大小不能超过 512 KB")
    if "<svg" not in svg_text.lower():
        raise PackageInspectionError("不是合法的 SVG 图标内容")
    for pattern in SVG_DANGEROUS_PATTERNS:
        if pattern.search(svg_text):
            raise PackageInspectionError("SVG 图标包含脚本、外链对象或事件属性，已被安全策略拒绝")
    return svg_text.strip()


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address, *, block_docker_bridge: bool) -> bool:
    if ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_unspecified or ip_obj.is_multicast:
        return True
    if block_docker_bridge and isinstance(ip_obj, ipaddress.IPv4Address):
        if ip_obj in ipaddress.ip_network("172.16.0.0/12"):
            return True
    return False


def validate_external_url(
    raw_url: str,
    *,
    resolve_dns: bool = False,
    allow_docker_bridge: bool | None = None,
) -> str:
    """校验第三方 B/S 入口或 Webhook URL，防止 SSRF 探测本机与内部容器。"""
    cleaned = str(raw_url or "").strip()
    if not cleaned:
        raise PackageInspectionError("外部 URL 不能为空")
    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise PackageInspectionError("外部 URL 仅允许 http 或 https 协议")
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise PackageInspectionError("外部 URL 缺少有效主机名")
    if hostname in BLOCKED_INTERNAL_HOSTS:
        raise PackageInspectionError(f"出于 SSRF 防护策略，不允许指向内部地址: {hostname}")

    if allow_docker_bridge is None:
        allow_docker_bridge = os.environ.get("PORTAL_APP_SSRF_ALLOW_DOCKER_BRIDGE", "0") in {"1", "true", "yes"}
    block_bridge = not allow_docker_bridge

    try:
        ip_literal = ipaddress.ip_address(hostname)
    except ValueError:
        ip_literal = None
    if ip_literal is not None and _is_forbidden_ip(ip_literal, block_docker_bridge=block_bridge):
        raise PackageInspectionError(f"出于 SSRF 防护策略，不允许指向受限 IP: {hostname}")

    if resolve_dns and ip_literal is None:
        try:
            infos = socket.getaddrinfo(hostname, parsed.port or (443 if scheme == "https" else 80))
        except OSError as exc:
            raise PackageInspectionError(f"无法解析目标主机名: {hostname}") from exc
        for info in infos:
            ip_str = info[4][0]
            try:
                resolved_ip = ipaddress.ip_address(ip_str)
            except ValueError:
                continue
            if _is_forbidden_ip(resolved_ip, block_docker_bridge=block_bridge):
                raise PackageInspectionError(f"目标域名解析到受限内网 IP，已被 SSRF 策略拦截: {ip_str}")

    port = parsed.port
    default_port = 443 if scheme == "https" else 80
    netloc = hostname if (port is None or port == default_port) else f"{hostname}:{port}"
    path = parsed.path.rstrip("/") if parsed.path not in ("", "/") else ""
    return urlunsplit((scheme, netloc, path, parsed.query, ""))
