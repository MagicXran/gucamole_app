import io
import struct
import tarfile
import time
import zipfile
from pathlib import Path

import pytest

from backend.package_inspector import (
    PackageInspectionError,
    inspect_elf_bytes,
    inspect_pe_bytes,
    inspect_tar_gz_archive,
    inspect_zip_archive,
    sanitize_svg_icon,
    validate_external_url,
    validate_safe_args_template,
)


def _build_minimal_pe(machine: int = 0x8664) -> bytes:
    buf = bytearray(128)
    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, 0x40)
    buf[0x40:0x44] = b"PE\x00\x00"
    struct.pack_into("<H", buf, 0x44, machine)
    return bytes(buf)


def _build_minimal_elf64(machine: int = 0x3E) -> bytes:
    buf = bytearray(64)
    buf[0:4] = b"\x7fELF"
    buf[4] = 2  # 64-bit
    buf[5] = 1  # little-endian
    struct.pack_into("<HH", buf, 16, 2, machine)  # ET_EXEC, x86_64
    return bytes(buf)


def test_zip_inspector_detects_html_and_exe_and_blocks_zipslip(tmp_path: Path):
    good_zip = tmp_path / "app.zip"
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("assets/app.js", "console.log(1)")
        zf.writestr("sub/demo.html", "<h1>sub</h1>")
        zf.writestr("index.html", "<h1>root</h1>")
        zf.writestr("bin/solver.exe", _build_minimal_pe())

    info = inspect_zip_archive(good_zip)
    assert info["suggested_html"] == "index.html"
    assert info["html_candidates"] == ["index.html", "sub/demo.html"]
    assert info["suggested_exe"] == "bin/solver.exe"

    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../../etc/passwd", "root:x:0:0")
    with pytest.raises(PackageInspectionError, match="ZipSlip"):
        inspect_zip_archive(evil_zip)

    symlink_zip = tmp_path / "sym.zip"
    with zipfile.ZipFile(symlink_zip, "w") as zf:
        zi = zipfile.ZipInfo("link.html")
        zi.create_system = 3
        zi.external_attr = (0o120777 << 16)
        zf.writestr(zi, "/etc/passwd")
    with pytest.raises(PackageInspectionError, match="符号链接"):
        inspect_zip_archive(symlink_zip)


def test_zip_inspector_handles_2000_entries_fast(tmp_path: Path):
    big_zip = tmp_path / "many.zip"
    with zipfile.ZipFile(big_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        for i in range(2000):
            zf.writestr(f"assets/f_{i}.txt", "x")
        zf.writestr("index.html", "ok")

    t0 = time.perf_counter()
    info = inspect_zip_archive(big_zip)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert info["suggested_html"] == "index.html"
    assert elapsed_ms < 500


def test_pe_and_elf_header_checks():
    assert inspect_pe_bytes(_build_minimal_pe(0x8664))["arch"] == "x64"
    with pytest.raises(PackageInspectionError):
        inspect_pe_bytes(b"NOT_A_PE_FILE")

    elf = inspect_elf_bytes(_build_minimal_elf64(0x3E))
    assert elf["bits"] == 64
    assert elf["arch"] == "x86_64"
    with pytest.raises(PackageInspectionError):
        inspect_elf_bytes(b"NOT_ELF")


def test_tar_gz_inspector_rejects_traversal(tmp_path: Path):
    tar_path = tmp_path / "linux.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tf:
        info = tarfile.TarInfo("bin/my_solver")
        payload = _build_minimal_elf64()
        info.size = len(payload)
        info.mode = 0o755
        tf.addfile(info, io.BytesIO(payload))
    res = inspect_tar_gz_archive(tar_path)
    assert res["suggested_entry"] == "bin/my_solver"

    evil_tar = tmp_path / "evil.tar.gz"
    with tarfile.open(evil_tar, "w:gz") as tf:
        info = tarfile.TarInfo("../escape.sh")
        payload = b"echo pwn"
        info.size = len(payload)
        tf.addfile(info, io.BytesIO(payload))
    with pytest.raises(PackageInspectionError, match="ZipSlip"):
        inspect_tar_gz_archive(evil_tar)


def test_svg_sanitizer_and_ssrf_url_guard_and_safe_args():
    assert "<svg" in sanitize_svg_icon('<svg viewBox="0 0 24 24"><rect width="24" height="24"/></svg>')
    with pytest.raises(PackageInspectionError):
        sanitize_svg_icon('<svg><script>alert(1)</script></svg>')
    with pytest.raises(PackageInspectionError):
        sanitize_svg_icon('<svg onload="alert(1)"></svg>')

    assert validate_external_url("HTTPS://Sim.Example.Internal:443/app/") == "https://sim.example.internal/app"
    for blocked in (
        "http://127.0.0.1:8000/admin",
        "http://localhost/secret",
        "http://guac-sql:3306/",
        "http://169.254.169.254/latest/meta-data",
        "http://172.18.0.5:8080/",
        "javascript:alert(1)",
    ):
        with pytest.raises(PackageInspectionError):
            validate_external_url(blocked, allow_docker_bridge=False)

    assert validate_safe_args_template("--work {workspace_dir} --out {output_dir}") == "--work {workspace_dir} --out {output_dir}"
    with pytest.raises(PackageInspectionError):
        validate_safe_args_template("--work {unknown_token}")
    with pytest.raises(PackageInspectionError):
        validate_safe_args_template("a && calc.exe")


def test_zip_inspector_and_extract_decode_gbk_chinese_filenames(tmp_path: Path):
    from backend.package_inspector import safe_extract_zip

    # 构造字节级真实 Windows GBK(flag_bits=0) ZIP，验证多入口中文文件名不乱码
    zip_path = tmp_path / "win_gbk_multi.zip"
    names = ["工具一/入口.html", "工具二/计算器.html", "汇总导航.html"]
    placeholders = [f"p{i}{'x' * (len(n.encode('gb18030')) - 2)}" for i, n in enumerate(names)]
    with zipfile.ZipFile(zip_path, "w") as zf:
        for ph, name in zip(placeholders, names):
            zf.writestr(ph, f"<h1>{name}</h1>".encode("utf-8"))
    raw_zip = zip_path.read_bytes()
    for ph, name in zip(placeholders, names):
        raw_zip = raw_zip.replace(ph.encode("ascii"), name.encode("gb18030"))
    zip_path.write_bytes(raw_zip)

    res = inspect_zip_archive(zip_path)
    assert res["suggested_html"] == "__auto_hub__"
    assert res["supports_auto_hub"] is True
    assert res["html_candidates"] == ["汇总导航.html", "工具一/入口.html", "工具二/计算器.html"]

    out_dir = tmp_path / "extracted"
    safe_extract_zip(zip_path, out_dir)
    for name in names:
        extracted = out_dir / name
        assert extracted.is_file(), f"Missing extracted file: {extracted}"
        assert name in extracted.read_text(encoding="utf-8")


def test_zip_inspector_skips_git_extracts_titles_and_generates_hub(tmp_path: Path):
    from backend.package_inspector import (
        AUTO_HUB_SENTINEL,
        generate_multi_tool_hub_html,
        safe_extract_zip,
    )

    zip_path = tmp_path / "nested_tools.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("tools/.git/HEAD", b"ref: refs/heads/main\n")
        zf.writestr("tools/_icon_gen.html", b"<html><body>gen</body></html>")
        zf.writestr("tools/unit/index_old.html", b"<html><title>Old</title></html>")
        zf.writestr("tools/bite/index.html", "<html><title>咬入条件计算器</title></html>".encode("utf-8"))
        zf.writestr("tools/造渣/index.html", "<html><title>造渣计算器</title></html>".encode("utf-8"))

    res = inspect_zip_archive(zip_path)
    assert res["supports_auto_hub"] is True
    assert res["real_html_count"] == 2
    assert res["suggested_html"] == AUTO_HUB_SENTINEL
    # 真实工具排在辅助/旧版文件之前
    assert res["html_candidates"][:2] == ["tools/bite/index.html", "tools/造渣/index.html"]
    assert res["html_entries"][0]["title"] == "咬入条件计算器"
    assert res["html_entries"][-1]["is_utility"] is True

    out_dir = tmp_path / "out"
    safe_extract_zip(zip_path, out_dir)
    assert not (out_dir / "tools" / ".git").exists()
    assert (out_dir / "tools" / "bite" / "index.html").is_file()

    hub = generate_multi_tool_hub_html("冶金计算工具集", res["html_entries"])
    assert "咬入条件计算器" in hub
    assert "造渣计算器" in hub
    assert "_icon_gen.html" not in hub
    assert "%E9%80%A0%E6%B8%A3" in hub
