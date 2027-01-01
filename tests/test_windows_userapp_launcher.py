import os
import struct
import subprocess
import zipfile
from pathlib import Path

import pytest

from backend.launch_strategies import LaunchContext, UserAppRemoteAppStrategy, launch_policy_registry
from backend.package_inspector import PackageInspectionError, compute_file_sha256
from backend.vscode_policy_service import VscodePolicyError
from backend.worker_agent import WorkerAgent


def _minimal_pe() -> bytes:
    buf = bytearray(128)
    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, 0x40)
    buf[0x40:0x44] = b"PE\x00\x00"
    struct.pack_into("<H", buf, 0x44, 0x8664)
    return bytes(buf)


def test_user_app_remoteapp_strategy_registered_and_fail_closed():
    strategy = launch_policy_registry.get("user_app_remoteapp")
    assert isinstance(strategy, UserAppRemoteAppStrategy)
    assert "user_app_remoteapp" in launch_policy_registry.supported_modes()

    ctx = LaunchContext(
        user_id=7,
        drive_name="UserSpace",
        drive_enabled=True,
        user_drive_path="/drive/portal_u7",
        global_disable_download=False,
        global_disable_upload=False,
    )
    resolved = strategy.resolve_launch(
        {
            "remote_app": "||portal-userapp-runner",
            "remote_app_args": "--app-code slab-calc --version 1.0.0 --entry solver.exe",
            "disable_copy": 0,
            "disable_paste": 1,
            "enable_audio": 0,
        },
        ctx,
    )
    assert resolved.remote_app == "||portal-userapp-runner"
    assert resolved.remote_app_dir == ""
    assert resolved.disable_download is True
    assert resolved.disable_upload is True
    assert resolved.disable_paste is True
    assert resolved.enable_printing is False
    assert resolved.enable_audio_input is False

    with pytest.raises(VscodePolicyError):
        strategy.validate_config({"remote_app": "||cmd.exe", "remote_app_args": "--app-code a --version 1.0.0 --entry a.exe"})

    with pytest.raises(VscodePolicyError):
        strategy.validate_config({"remote_app": "||portal-userapp-runner", "remote_app_args": "--app-code a && calc.exe"})


def test_worker_sync_approved_win_app_verifies_sha256_and_zipslip(tmp_path: Path):
    pkg = tmp_path / "good.zip"
    with zipfile.ZipFile(pkg, "w") as zf:
        zf.writestr("solver.exe", _minimal_pe())
    sha = compute_file_sha256(pkg)
    apps_root = tmp_path / "PortalUserApps"

    with pytest.raises(ValueError, match="SHA-256"):
        WorkerAgent.sync_approved_win_app(
            app_code="slab-calc",
            version="1.0.0",
            entry_file="solver.exe",
            expected_sha256="0" * 64,
            payload_path=pkg,
            apps_root=apps_root,
        )

    dest = WorkerAgent.sync_approved_win_app(
        app_code="slab-calc",
        version="1.0.0",
        entry_file="solver.exe",
        expected_sha256=sha,
        payload_path=pkg,
        apps_root=apps_root,
    )
    assert (dest / "solver.exe").exists()

    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("../../pwn.exe", _minimal_pe())
    with pytest.raises(PackageInspectionError, match="ZipSlip"):
        WorkerAgent.sync_approved_win_app(
            app_code="evil-app",
            version="1.0.0",
            entry_file="pwn.exe",
            expected_sha256=compute_file_sha256(evil),
            payload_path=evil,
            apps_root=apps_root,
        )


def test_portal_userapp_launcher_compiles_with_csc(tmp_path: Path):
    csc = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    if not csc.exists():
        pytest.skip("csc.exe not available on this host")
    source = Path("scripts/windows/PortalUserAppLauncher.cs").resolve()
    out_exe = tmp_path / "PortalUserAppLauncher.exe"
    result = subprocess.run(
        [str(csc), "/nologo", "/target:exe", "/optimize+", f"/out:{out_exe}", str(source)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"csc failed: {result.stdout}\n{result.stderr}"
    assert out_exe.exists()
