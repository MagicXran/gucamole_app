"""Linux AppImage / tar.gz / ELF 一次性隔离容器运行时编排模块。"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.domain_events import DomainError
from backend.package_inspector import PackageInspectionError, validate_app_code, validate_semver

CONTAINER_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{1,63}$")
DEFAULT_BASE_IMAGE = "nercar-linux-app-base:1.0"
DEFAULT_STOP_GRACE_SECONDS = 10


@dataclass(frozen=True)
class LinuxContainerSpec:
    container_name: str
    image: str
    app_dir_host: Path
    workspace_dir_host: Path
    output_dir_host: Path
    entry_file: str
    ui_mode: str
    cpu_cores: float
    memory_mb: int
    env: dict[str, str]
    network: str = "nercar_sandbox_net"

    def to_docker_command(self) -> list[str]:
        """生成最小权限 docker run 参数数组（绝不拼接 Shell 字符串）。"""
        cmd = [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            self.container_name,
            "--network",
            self.network,
            "--cpus",
            f"{self.cpu_cores:.2f}",
            "--memory",
            f"{self.memory_mb}m",
            "--pids-limit",
            "256",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,nosuid,size=512m",
            "-v",
            f"{self.app_dir_host}:/opt/app:ro",
            "-v",
            f"{self.workspace_dir_host}:/workspace:rw",
            "-v",
            f"{self.output_dir_host}:/output:rw",
        ]
        for key, value in sorted(self.env.items()):
            cmd.extend(["-e", f"{key}={value}"])
        cmd.append(self.image)
        return cmd


def build_linux_container_spec(
    *,
    app_code: str,
    version: str,
    entry_file: str,
    user_id: int,
    task_id: str,
    ui_mode: str = "gui_vnc",
    cpu_cores: float = 2.0,
    memory_mb: int = 2048,
    packages_root: Path = Path("/app_packages"),
    drive_root: Path = Path("/drive"),
    sdk_endpoint: str = "",
    app_token: str = "",
    image: str = DEFAULT_BASE_IMAGE,
) -> LinuxContainerSpec:
    """校验路径边界与配额后构建容器启动规范。"""
    try:
        clean_code = validate_app_code(app_code)
        clean_ver = validate_semver(version)
    except PackageInspectionError as exc:
        raise DomainError(400, "invalid_app_identifier", str(exc)) from exc

    norm_entry = str(entry_file or "").strip().replace("\\", "/").lstrip("/")
    if not norm_entry or ".." in norm_entry.split("/"):
        raise DomainError(400, "invalid_entry_file", "Linux 入口可执行文件路径非法")
    if ui_mode not in {"gui_vnc", "tui_ssh", "headless_batch"}:
        raise DomainError(400, "invalid_ui_mode", f"不支持的 Linux 界面模式: {ui_mode}")

    pkg_root = Path(packages_root).resolve()
    app_dir = (pkg_root / clean_code / f"v{clean_ver}").resolve()
    if not str(app_dir).startswith(str(pkg_root) + os.sep):
        raise DomainError(400, "path_escape", "应用包目录越界")

    drv_root = Path(drive_root).resolve()
    workspace_dir = (drv_root / f"portal_u{int(user_id)}").resolve()
    if not str(workspace_dir).startswith(str(drv_root) + os.sep):
        raise DomainError(400, "path_escape", "用户工作区目录越界")

    clean_task_id = re.sub(r"[^a-zA-Z0-9_-]", "", task_id)[:40] or "task"
    output_dir = (workspace_dir / "Output" / clean_task_id).resolve()
    if not str(output_dir).startswith(str(workspace_dir) + os.sep):
        raise DomainError(400, "path_escape", "输出目录越界")

    bounded_cpu = max(0.5, min(8.0, float(cpu_cores)))
    bounded_mem = max(512, min(16384, int(memory_mb)))
    container_name = f"simapp-u{int(user_id)}-{clean_task_id}"[:63]
    if not CONTAINER_NAME_RE.match(container_name):
        raise DomainError(400, "invalid_container_name", "容器名称非法")

    env = {
        "APPIMAGE_EXTRACT_AND_RUN": "1",
        "NERCAR_TASK_ID": clean_task_id,
        "NERCAR_WORKSPACE_DIR": "/workspace",
        "NERCAR_OUTPUT_DIR": "/output",
        "NERCAR_STATUS_FILE": "/output/status.json",
        "NERCAR_ENTRY_FILE": f"/opt/app/{norm_entry}",
        "NERCAR_UI_MODE": ui_mode,
    }
    if sdk_endpoint:
        env["NERCAR_SDK_ENDPOINT"] = sdk_endpoint
    if app_token:
        env["NERCAR_APP_TOKEN"] = app_token

    return LinuxContainerSpec(
        container_name=container_name,
        image=image,
        app_dir_host=app_dir,
        workspace_dir_host=workspace_dir,
        output_dir_host=output_dir,
        entry_file=norm_entry,
        ui_mode=ui_mode,
        cpu_cores=bounded_cpu,
        memory_mb=bounded_mem,
        env=env,
    )


def stop_linux_container(container_name: str, *, grace_seconds: int = DEFAULT_STOP_GRACE_SECONDS) -> dict[str, Any]:
    """向容器发送 SIGTERM 并在宽限期后强制回收。"""
    if not CONTAINER_NAME_RE.match(container_name):
        raise DomainError(400, "invalid_container_name", "容器名称非法")
    result = subprocess.run(
        ["docker", "stop", "-t", str(max(1, int(grace_seconds))), container_name],
        capture_output=True,
        text=True,
        check=False,
    )
    return {
        "container_name": container_name,
        "returncode": result.returncode,
        "stopped": result.returncode == 0,
        "stderr": result.stderr.strip()[:500],
    }
