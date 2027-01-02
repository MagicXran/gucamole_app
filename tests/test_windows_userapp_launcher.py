import os
import struct
import subprocess
import zipfile
from pathlib import Path

import pytest

from backend.launch_strategies import LaunchContext, LaunchPolicyError, UserAppRemoteAppStrategy, launch_policy_registry
from backend.package_inspector import PackageInspectionError, compute_file_sha256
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

    with pytest.raises(LaunchPolicyError):
        strategy.validate_config({"remote_app": "||cmd.exe", "remote_app_args": "--app-code a --version 1.0.0 --entry a.exe"})

    with pytest.raises(LaunchPolicyError):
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


def test_portal_userapp_launcher_compiles_and_pulls_verified_packages(tmp_path: Path):
    import http.server
    import threading

    csc = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    if not csc.exists():
        pytest.skip("csc.exe not available on this host")
    source = Path("scripts/windows/PortalUserAppLauncher.cs").resolve()
    out_exe = tmp_path / "PortalUserAppLauncher.exe"
    result = subprocess.run(
        [
            str(csc),
            "/nologo",
            "/target:winexe",
            "/optimize+",
            "/codepage:65001",
            "/r:System.Windows.Forms.dll",
            "/r:System.Drawing.dll",
            "/r:System.IO.Compression.dll",
            "/r:System.IO.Compression.FileSystem.dll",
            f"/out:{out_exe}",
            str(source),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"csc failed: {result.stdout}\n{result.stderr}"
    assert out_exe.exists()

    # Compile a tiny real child .exe that writes a marker file in NERCAR_OUTPUT_DIR and exits 0
    child_cs = tmp_path / "HelloSolver.cs"
    child_exe = tmp_path / "HelloSolver.exe"
    child_cs.write_text(
        'using System; using System.IO; class P { static int Main() { '
        'var outDir = Environment.GetEnvironmentVariable("NERCAR_OUTPUT_DIR") ?? "."; '
        'File.WriteAllText(Path.Combine(outDir, "ran.txt"), "ok"); return 0; } }',
        encoding="utf-8",
    )
    c2 = subprocess.run([str(csc), "/nologo", "/target:winexe", f"/out:{child_exe}", str(child_cs)], capture_output=True, text=True)
    assert c2.returncode == 0, c2.stdout + c2.stderr
    exe_bytes = child_exe.read_bytes()
    exe_sha = compute_file_sha256(child_exe)

    pkg_zip = tmp_path / "bundle.zip"
    with zipfile.ZipFile(pkg_zip, "w") as zf:
        zf.write(child_exe, arcname="bin/HelloSolver.exe")
    zip_bytes = pkg_zip.read_bytes()
    zip_sha = compute_file_sha256(pkg_zip)

    hits = {"exe": 0, "zip": 0}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/pkg.exe":
                hits["exe"] += 1
                self.send_response(200)
                self.send_header("Content-Length", str(len(exe_bytes)))
                self.end_headers()
                self.wfile.write(exe_bytes)
            elif self.path == "/pkg.zip":
                hits["zip"] += 1
                self.send_response(200)
                self.send_header("Content-Length", str(len(zip_bytes)))
                self.end_headers()
                self.wfile.write(zip_bytes)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, format, *args):
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        apps_root = tmp_path / "apps"
        state_root = tmp_path / "state"
        env = {
            **os.environ,
            "NERCAR_LAUNCHER_HEADLESS": "1",
            "NERCAR_USERAPPS_ROOT": str(apps_root),
            "NERCAR_STATE_ROOT": str(state_root),
        }

        no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        # 1. Missing local file + no package-url -> exit 4 + log written under logs/
        r_missing = subprocess.run(
            [str(out_exe), "--app-code", "demo-app", "--version", "1.0.0", "--entry", "HelloSolver.exe"],
            env=env,
            capture_output=True,
            creationflags=no_win,
        )
        assert r_missing.returncode == 4
        assert (state_root / "logs" / "userapp-launcher.log").is_file()

        # 2. Tampered SHA-256 -> exit 5 (fail-closed)
        r_bad_sha = subprocess.run(
            [
                str(out_exe),
                "--app-code", "demo-app",
                "--version", "1.0.0",
                "--entry", "HelloSolver.exe",
                "--sha256", "0" * 64,
                "--package-url", f"http://127.0.0.1:{port}/pkg.exe",
                "--package-format", "exe",
            ],
            env=env,
            capture_output=True,
            creationflags=no_win,
        )
        assert r_bad_sha.returncode == 5
        assert hits["exe"] == 1

        # 3. Valid single .exe pull -> executes and caches; second run hits cache without HTTP fetch
        r_ok1 = subprocess.run(
            [
                str(out_exe),
                "--app-code", "demo-app",
                "--version", "1.0.0",
                "--entry", "HelloSolver.exe",
                "--sha256", exe_sha,
                "--package-url", f"http://127.0.0.1:{port}/pkg.exe",
                "--package-format", "exe",
                "--task-id", "task_exe_1",
            ],
            env=env,
            capture_output=True,
            creationflags=no_win,
        )
        assert r_ok1.returncode == 0
        assert hits["exe"] == 2
        assert (state_root / "output" / "task_exe_1" / "ran.txt").read_text(encoding="utf-8") == "ok"

        r_ok2 = subprocess.run(
            [
                str(out_exe),
                "--app-code", "demo-app",
                "--version", "1.0.0",
                "--entry", "HelloSolver.exe",
                "--sha256", exe_sha,
                "--package-url", f"http://127.0.0.1:{port}/pkg.exe",
                "--package-format", "exe",
                "--task-id", "task_exe_2",
            ],
            env=env,
            capture_output=True,
            creationflags=no_win,
        )
        assert r_ok2.returncode == 0
        assert hits["exe"] == 2  # Cache hit!

        # 4. Valid portable .zip pull -> extracts safely and runs nested entry
        r_zip = subprocess.run(
            [
                str(out_exe),
                "--app-code", "zip-app",
                "--version", "1.2.0",
                "--entry", "bin/HelloSolver.exe",
                "--sha256", zip_sha,
                "--package-url", f"http://127.0.0.1:{port}/pkg.zip",
                "--package-format", "zip",
                "--task-id", "task_zip_1",
            ],
            env=env,
            capture_output=True,
            creationflags=no_win,
        )
        assert r_zip.returncode == 0
        assert hits["zip"] == 1
        assert (state_root / "output" / "task_zip_1" / "ran.txt").read_text(encoding="utf-8") == "ok"
    finally:
        server.shutdown()
        server.server_close()
