"""上传安装包安全探包与边界校验模块（零执行、流式读取、ZipSlip/SSRF/SVG XSS 防护）。"""

from __future__ import annotations

import hashlib
import html as html_lib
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
from urllib.parse import quote, urlsplit, urlunsplit

MAX_SVG_BYTES = 512 * 1024
MAX_ARCHIVE_ENTRIES = 5000
MAX_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
HASH_CHUNK_BYTES = 1024 * 1024
AUTO_HUB_SENTINEL = "__auto_hub__"
AUTO_HUB_FILENAME = "_portal_hub.html"

SDK_MARKER_FILE = ".nercar-sdk"
MAX_SDK_SCAN_BYTES = 64 * 1024 * 1024  # 64 MiB binary scan cap
MAX_SDK_ARCHIVE_TEXT_FILES = 200
MAX_SDK_ARCHIVE_TEXT_BYTES = 8 * 1024 * 1024  # 8 MiB text scan cap
MAX_SDK_TEXT_FILE_BYTES = 256 * 1024  # 256 KiB per text file
H5_SDK_MARKERS = ("nercar-app-sdk-v1", "nercar-app-sdk.js", "NercarAppSDK", "NERCAR_SDK_V1_MARKER")
NATIVE_SDK_MARKERS = ("NERCAR_SDK_V1_MARKER", "NERCAR_APP_TOKEN", "NERCAR_SDK_ENDPOINT", "NERCAR_STATUS_FILE")
_H5_TEXT_SUFFIXES = (".html", ".htm", ".js", ".mjs")
_WIN_ZIP_SCAN_SUFFIXES = (".exe", ".dll", ".py", ".ps1", ".bat", ".cmd", ".js", ".config", ".json")
_LINUX_TAR_SCAN_SUFFIXES = (".sh", ".py", ".js", ".mjs", ".appimage", ".bin", ".elf")

IGNORED_ARCHIVE_PARTS = frozenset({".git", "__MACOSX", "node_modules", ".svn", ".hg"})
IGNORED_ARCHIVE_BASENAMES = frozenset({".DS_Store", "Thumbs.db"})
HTML_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
UTILITY_HTML_RE = re.compile(
    r"(^_|_old\.html?$|_bak\.html?$|backup\.html?$|icon_gen\.html?$|test[^/]*\.html?$)",
    re.IGNORECASE,
)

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
    raw = str(name or "").strip()
    ascii_part = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")
    has_non_ascii = any(ord(ch) > 127 for ch in raw)
    digest = hashlib.sha256((raw or fallback_suffix).encode("utf-8")).hexdigest()[:8]
    if has_non_ascii:
        if len(ascii_part) >= 2:
            return f"{ascii_part[:36].rstrip('-')}-{digest[:6]}"
        return f"sim-{digest}"
    if len(ascii_part) >= 2:
        return ascii_part[:48].rstrip("-")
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


def _is_ignored_archive_path(pure: PurePosixPath) -> bool:
    if not pure.parts:
        return True
    if any(part in IGNORED_ARCHIVE_PARTS for part in pure.parts):
        return True
    if pure.name in IGNORED_ARCHIVE_BASENAMES:
        return True
    return False


def _is_utility_html(rel_path: str) -> bool:
    pure = PurePosixPath(rel_path)
    if any(part.lower() in {"tests", "test", "__tests__", "docs", "doc", "examples"} for part in pure.parts[:-1]):
        return True
    return bool(UTILITY_HTML_RE.search(pure.name))


def _extract_html_title(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> str:
    try:
        with zf.open(info, "r") as handle:
            head = handle.read(8192)
    except Exception:
        return ""
    for encoding in ("utf-8", "gb18030"):
        try:
            text = head.decode(encoding)
            break
        except UnicodeDecodeError:
            text = ""
    if not text:
        text = head.decode("utf-8", errors="ignore")
    match = HTML_TITLE_RE.search(text)
    if not match:
        return ""
    return " ".join(html_lib.unescape(match.group(1)).split())[:120]


def generate_multi_tool_hub_html(app_name: str, html_entries: list[dict[str, Any]]) -> str:
    """为包含多个子 HTML 的工具集压缩包生成零外链、兼容严苛 CSP 的聚合导航页。"""
    usable = [e for e in html_entries if not e.get("is_utility")] or list(html_entries)
    safe_app_name = html_lib.escape(app_name or "仿真计算工具集")
    cards: list[str] = []
    for idx, entry in enumerate(usable):
        rel_path = str(entry.get("path") or "").lstrip("/")
        if not rel_path:
            continue
        title = str(entry.get("title") or "").strip() or PurePosixPath(rel_path).parent.name or PurePosixPath(rel_path).stem
        encoded_href = "/".join(quote(seg, safe="") for seg in rel_path.split("/") if seg)
        safe_title = html_lib.escape(title)
        safe_path = html_lib.escape(rel_path)
        safe_href = html_lib.escape(encoded_href, quote=True)
        cards.append(
            f'<button type="button" class="tool-card" data-idx="{idx}" data-href="{safe_href}" '
            f'data-title="{safe_title}" data-search="{html_lib.escape((title + " " + rel_path).lower(), quote=True)}">'
            f'<span class="tool-card__title">{safe_title}</span>'
            f'<span class="tool-card__path">{safe_path}</span>'
            f"</button>"
        )
    cards_html = "\n".join(cards)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{safe_app_name}</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font-family: "Microsoft YaHei", "PingFang SC", system-ui, sans-serif; background: #f4f7fb; color: #0f172a; }}
    .hub {{ max-width: 1240px; margin: 0 auto; padding: 20px 24px 32px; }}
    .hub__head {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 18px; }}
    .hub__head h1 {{ margin: 0; font-size: 20px; }}
    .hub__head p {{ margin: 4px 0 0; font-size: 13px; color: #475569; }}
    .hub__search {{ min-width: 260px; padding: 9px 12px; border: 1px solid #cbd5e1; border-radius: 8px; font-size: 14px; background: #fff; }}
    .hub__grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr)); gap: 12px; }}
    .tool-card {{ display: grid; gap: 6px; padding: 14px 16px; border: 1px solid #dbe4f0; border-radius: 10px; background: #fff; text-align: left; cursor: pointer; transition: border-color .15s, box-shadow .15s, transform .15s; }}
    .tool-card:hover {{ border-color: #0284c7; box-shadow: 0 6px 18px rgba(2, 132, 199, .12); transform: translateY(-1px); }}
    .tool-card__title {{ font-size: 15px; font-weight: 700; color: #0f172a; }}
    .tool-card__path {{ font-size: 11.5px; color: #64748b; word-break: break-all; font-family: Consolas, monospace; }}
    .runner {{ display: none; height: 100vh; grid-template-rows: auto minmax(0, 1fr); }}
    .runner--active {{ display: grid; }}
    .runner__bar {{ display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 16px; background: #fff; border-bottom: 1px solid #dbe4f0; }}
    .runner__left {{ display: flex; align-items: center; gap: 10px; }}
    .btn {{ padding: 6px 12px; border: 1px solid #cbd5e1; border-radius: 6px; background: #fff; color: #0f172a; font-size: 13px; cursor: pointer; text-decoration: none; }}
    .btn:hover {{ border-color: #0284c7; color: #0369a1; }}
    .runner__frame {{ width: 100%; height: 100%; border: 0; background: #fff; }}
  </style>
</head>
<body>
  <main id="hub-view" class="hub">
    <header class="hub__head">
      <div>
        <h1>{safe_app_name}</h1>
        <p>共聚合 <strong id="hub-count">{len(cards)}</strong> 个计算工具，点击任意卡片即刻运行。</p>
      </div>
      <input id="hub-search" class="hub__search" type="search" placeholder="搜索工具名称或路径..." aria-label="搜索工具" />
    </header>
    <section id="hub-grid" class="hub__grid">
{cards_html}
    </section>
  </main>
  <section id="runner-view" class="runner">
    <header class="runner__bar">
      <div class="runner__left">
        <button id="runner-back" type="button" class="btn">← 返回全部工具</button>
        <strong id="runner-title"></strong>
      </div>
      <a id="runner-open-tab" class="btn" href="#" target="_blank" rel="noopener noreferrer">新标签打开</a>
    </header>
    <iframe id="runner-frame" class="runner__frame" title="计算工具视图"></iframe>
  </section>
  <script>
    (function () {{
      var hubView = document.getElementById('hub-view');
      var runnerView = document.getElementById('runner-view');
      var runnerFrame = document.getElementById('runner-frame');
      var runnerTitle = document.getElementById('runner-title');
      var runnerOpenTab = document.getElementById('runner-open-tab');
      var searchInput = document.getElementById('hub-search');
      var countEl = document.getElementById('hub-count');
      var cards = Array.prototype.slice.call(document.querySelectorAll('.tool-card'));

      function openTool(card) {{
        var href = card.getAttribute('data-href') || '';
        var title = card.getAttribute('data-title') || href;
        runnerTitle.textContent = title;
        runnerOpenTab.setAttribute('href', href);
        runnerFrame.setAttribute('src', href);
        hubView.style.display = 'none';
        runnerView.classList.add('runner--active');
      }}

      cards.forEach(function (card) {{
        card.addEventListener('click', function () {{ openTool(card); }});
      }});

      document.getElementById('runner-back').addEventListener('click', function () {{
        runnerFrame.setAttribute('src', 'about:blank');
        runnerView.classList.remove('runner--active');
        hubView.style.display = '';
      }});

      searchInput.addEventListener('input', function () {{
        var q = (searchInput.value || '').trim().toLowerCase();
        var visible = 0;
        cards.forEach(function (card) {{
          var matched = !q || (card.getAttribute('data-search') || '').indexOf(q) >= 0;
          card.style.display = matched ? '' : 'none';
          if (matched) visible += 1;
        }});
        countEl.textContent = String(visible);
      }});
    }})();
  </script>
</body>
</html>
"""


def inspect_zip_archive(
    zip_path: Path,
    *,
    max_entries: int = MAX_ARCHIVE_ENTRIES,
    max_uncompressed_bytes: int = MAX_UNCOMPRESSED_BYTES,
) -> dict[str, Any]:
    """流式读取 ZIP 中央目录树，跳过 .git/__MACOSX 等冗余目录并提取 HTML 标题。"""
    if not zipfile.is_zipfile(zip_path):
        raise PackageInspectionError("上传文件不是有效的 ZIP 压缩包")

    total_entries = 0
    total_size = 0
    html_entries: list[dict[str, Any]] = []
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
            if _is_ignored_archive_path(pure):
                continue
            if info.is_dir():
                continue

            total_size += max(0, int(info.file_size))
            if total_size > max_uncompressed_bytes:
                raise PackageInspectionError("压缩包解压后总大小超过安全上限（2 GiB）")

            rel = pure.as_posix()
            lower = rel.lower()
            if lower.endswith((".html", ".htm")):
                title = _extract_html_title(zf, info)
                is_utility = _is_utility_html(rel)
                html_entries.append({
                    "path": rel,
                    "title": title,
                    "is_utility": is_utility,
                })
                if lower == "index.html":
                    has_root_index = True
            if lower.endswith(".exe"):
                exe_candidates.append(rel)

    def _html_sort_key(item: dict[str, Any]):
        rel = str(item["path"])
        low = rel.lower()
        name_low = PurePosixPath(rel).name.lower()
        return (
            bool(item["is_utility"]),
            low != "index.html",
            name_low != "index.html",
            rel.count("/"),
            low,
        )

    html_entries.sort(key=_html_sort_key)
    html_candidates = [str(item["path"]) for item in html_entries]
    real_html_entries = [item for item in html_entries if not item["is_utility"]]
    supports_auto_hub = len(real_html_entries) >= 2 and not has_root_index

    if has_root_index:
        suggested_html = "index.html"
    elif supports_auto_hub:
        suggested_html = AUTO_HUB_SENTINEL
    elif real_html_entries:
        suggested_html = str(real_html_entries[0]["path"])
    elif html_candidates:
        suggested_html = html_candidates[0]
    else:
        suggested_html = ""

    exe_candidates.sort(key=lambda p: (p.count("/"), p.lower()))
    return {
        "archive_kind": "zip",
        "entry_count": total_entries,
        "uncompressed_bytes": total_size,
        "html_candidates": html_candidates,
        "html_entries": html_entries,
        "real_html_count": len(real_html_entries),
        "supports_auto_hub": supports_auto_hub,
        "exe_candidates": exe_candidates,
        "suggested_html": suggested_html,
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
            if _is_ignored_archive_path(pure):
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


def safe_extract_tar_gz(tar_path: Path, target_dir: Path) -> None:
    target_root = target_dir.resolve()
    target_root.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_path, "r:*") as tf:
        for member in tf.getmembers():
            if member.issym() or member.islnk() or member.isdev():
                raise PackageInspectionError(f"tar 包不允许包含链接或设备文件: {member.name}")
            pure = _validate_archive_member_path(member.name)
            if _is_ignored_archive_path(pure):
                continue
            dest = (target_root / Path(*pure.parts)).resolve()
            if dest != target_root and not str(dest).startswith(str(target_root) + os.sep):
                raise PackageInspectionError(f"tar 包解压目标越界: {member.name}")
            if member.isdir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            src = tf.extractfile(member)
            if src is None:
                continue
            with src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
            if member.mode & 0o111:
                try:
                    os.chmod(dest, 0o755)
                except OSError:
                    pass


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


def _scan_stream_for_markers(
    stream,
    markers: tuple[str, ...],
    *,
    include_utf16le: bool = False,
    max_bytes: int = MAX_SDK_SCAN_BYTES,
) -> set[str]:
    """流式扫描字节流中的平台 SDK 标识串（支持 ASCII/UTF-8 与可选 UTF-16LE，防跨块漏检）。"""
    patterns: list[tuple[str, bytes]] = [(m, m.encode("utf-8")) for m in markers]
    if include_utf16le:
        patterns.extend((m, m.encode("utf-16le")) for m in markers)
    max_pat_len = max((len(p) for _, p in patterns), default=1)
    overlap_len = max(64, max_pat_len - 1)
    found: set[str] = set()
    tail = b""
    scanned = 0
    while scanned < max_bytes:
        to_read = min(HASH_CHUNK_BYTES, max_bytes - scanned)
        chunk = stream.read(to_read)
        if not chunk:
            break
        scanned += len(chunk)
        window = tail + chunk
        for marker, needle in patterns:
            if marker not in found and needle in window:
                found.add(marker)
        if len(found) == len(markers):
            break
        tail = window[-overlap_len:]
    return found


def _build_sdk_detection_result(found_markers: set[str], runtime_kind: str) -> dict[str, Any]:
    markers = sorted(found_markers)
    detected = bool(markers)
    if detected:
        note = f"已自动识别平台 SDK 接入特征（{', '.join(markers)}），将按 L2 受控模式接入。"
    elif runtime_kind in {"win_exe", "linux_bin"}:
        note = "未检测到平台 SDK 特征，将默认按 L1 轻量打开接入；若安装包已加壳压缩，可在高级选项中手动开启 L2。"
    else:
        note = "未检测到平台 SDK 特征，将默认按 L1 轻量打开接入。"
    return {
        "detected": detected,
        "markers": markers,
        "recommended_tier": "tier2_sdk" if detected else "tier1_launch",
        "confidence": "high" if detected else "none",
        "note": note,
    }


def detect_sdk_in_package(file_path: Path, original_filename: str, runtime_kind: str) -> dict[str, Any]:
    """在不执行任何代码的前提下快速探测安装包是否集成平台 SDK（有界扫描，防卡顿）。"""
    found: set[str] = set()
    lower_name = str(original_filename or file_path.name).lower()
    try:
        if runtime_kind == "static_h5" and zipfile.is_zipfile(file_path):
            scanned_files = 0
            scanned_bytes = 0
            with zipfile.ZipFile(file_path, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    member_name = _decode_zip_filename(info)
                    pure = PurePosixPath(member_name.replace("\\", "/"))
                    if _is_ignored_archive_path(pure):
                        continue
                    if pure.name.lower() == SDK_MARKER_FILE:
                        found.add(SDK_MARKER_FILE)
                        continue
                    if not pure.name.lower().endswith(_H5_TEXT_SUFFIXES):
                        continue
                    if scanned_files >= MAX_SDK_ARCHIVE_TEXT_FILES or scanned_bytes >= MAX_SDK_ARCHIVE_TEXT_BYTES:
                        continue
                    remaining = min(MAX_SDK_TEXT_FILE_BYTES, MAX_SDK_ARCHIVE_TEXT_BYTES - scanned_bytes)
                    try:
                        with zf.open(info, "r") as src:
                            hits = _scan_stream_for_markers(src, H5_SDK_MARKERS, max_bytes=remaining)
                        found.update(hits)
                        scanned_files += 1
                        scanned_bytes += min(max(0, int(info.file_size)), remaining)
                    except Exception:
                        continue
        elif runtime_kind == "win_exe":
            if lower_name.endswith(".exe"):
                with open(file_path, "rb") as handle:
                    found.update(_scan_stream_for_markers(handle, NATIVE_SDK_MARKERS, include_utf16le=True))
            elif lower_name.endswith(".zip") and zipfile.is_zipfile(file_path):
                scanned_bytes = 0
                with zipfile.ZipFile(file_path, "r") as zf:
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        member_name = _decode_zip_filename(info)
                        pure = PurePosixPath(member_name.replace("\\", "/"))
                        if _is_ignored_archive_path(pure):
                            continue
                        if pure.name.lower() == SDK_MARKER_FILE:
                            found.add(SDK_MARKER_FILE)
                            continue
                        name_low = pure.name.lower()
                        if not name_low.endswith(_WIN_ZIP_SCAN_SUFFIXES):
                            continue
                        if scanned_bytes >= MAX_SDK_SCAN_BYTES:
                            continue
                        cap = MAX_SDK_SCAN_BYTES - scanned_bytes
                        is_bin = name_low.endswith((".exe", ".dll"))
                        per_file_cap = min(cap, 16 * 1024 * 1024 if is_bin else MAX_SDK_TEXT_FILE_BYTES)
                        try:
                            with zf.open(info, "r") as src:
                                hits = _scan_stream_for_markers(
                                    src,
                                    NATIVE_SDK_MARKERS,
                                    include_utf16le=is_bin,
                                    max_bytes=per_file_cap,
                                )
                            found.update(hits)
                            scanned_bytes += min(max(0, int(info.file_size)), per_file_cap)
                        except Exception:
                            continue
        elif runtime_kind == "linux_bin":
            if lower_name.endswith((".tar.gz", ".tgz")):
                scanned_bytes = 0
                with tarfile.open(file_path, "r:*") as tf:
                    for member in tf.getmembers():
                        if not member.isfile() or member.issym() or member.islnk():
                            continue
                        pure = PurePosixPath(member.name.replace("\\", "/"))
                        if _is_ignored_archive_path(pure):
                            continue
                        if pure.name.lower() == SDK_MARKER_FILE:
                            found.add(SDK_MARKER_FILE)
                            continue
                        name_low = pure.name.lower()
                        if not ((member.mode & 0o111) or name_low.endswith(_LINUX_TAR_SCAN_SUFFIXES)):
                            continue
                        if scanned_bytes >= MAX_SDK_SCAN_BYTES:
                            continue
                        per_file_cap = min(MAX_SDK_SCAN_BYTES - scanned_bytes, 16 * 1024 * 1024)
                        try:
                            src = tf.extractfile(member)
                            if src is None:
                                continue
                            with src:
                                hits = _scan_stream_for_markers(src, NATIVE_SDK_MARKERS, max_bytes=per_file_cap)
                            found.update(hits)
                            scanned_bytes += min(max(0, int(member.size)), per_file_cap)
                        except Exception:
                            continue
            else:
                with open(file_path, "rb") as handle:
                    found.update(_scan_stream_for_markers(handle, NATIVE_SDK_MARKERS))
    except Exception:
        pass
    return _build_sdk_detection_result(found, runtime_kind)
