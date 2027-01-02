"""Linux 受限容器执行器（直连 Docker Engine Unix Socket，零额外 SDK 依赖，硬配额与 /data 落盘护栏）。"""

from __future__ import annotations

import logging
import os
import shutil
import socket
import struct
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import httpx

from backend.domain_events import DomainError
from backend.vnc_proxy_router import (
    ProxySlotConflictError,
    derive_linux_session_password,
    fixed_proxy_port,
    vnc_proxy_registry,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LinuxContainerQuota:
    cpu_cores: int
    memory_mb: int
    pids_limit: int = 256


def enforce_linux_container_quota(
    requested_cpu_cores: int,
    requested_memory_mb: int,
    *,
    host_max_cpu_cores: int | None = None,
    host_max_memory_mb: int | None = None,
) -> LinuxContainerQuota:
    """对门户本机 Linux 容器强制套用硬上限（默认单容器 <= 2C / 2048MB / 256 PIDs）。"""
    max_cpu = host_max_cpu_cores if host_max_cpu_cores is not None else int(os.environ.get("PORTAL_LINUX_MAX_CPU_CORES", "2") or 2)
    max_mem = host_max_memory_mb if host_max_memory_mb is not None else int(os.environ.get("PORTAL_LINUX_MAX_MEMORY_MB", "2048") or 2048)
    cpu = max(1, min(max(1, max_cpu), int(requested_cpu_cores or 1)))
    mem = max(256, min(max(256, max_mem), int(requested_memory_mb or 512)))
    return LinuxContainerQuota(cpu_cores=cpu, memory_mb=mem, pids_limit=256)


def decode_docker_muxed_logs(raw: bytes) -> list[str]:
    """解析 Docker Engine non-TTY 8 字节多路复用日志帧（同时兼容纯文本日志）。"""
    if not raw:
        return []
    out: list[bytes] = []
    pos = 0
    total = len(raw)
    muxed = total >= 8 and raw[0] in (1, 2) and raw[1:4] == b"\x00\x00\x00"
    if muxed:
        while pos + 8 <= total:
            stream_type = raw[pos]
            frame_len = struct.unpack_from(">I", raw, pos + 4)[0]
            pos += 8
            if stream_type not in (1, 2) or pos + frame_len > total:
                out.append(raw[pos - 8 :])
                break
            out.append(raw[pos : pos + frame_len])
            pos += frame_len
        text = b"".join(out).decode("utf-8", errors="replace")
    else:
        text = raw.decode("utf-8", errors="replace")
    return [line.rstrip("\r") for line in text.splitlines() if line.strip()]


class LinuxContainerRunner:
    """管理本机 Linux 仿真应用容器的生命周期（headless_batch / gui_vnc / tui_ssh）。"""

    def __init__(
        self,
        *,
        docker_socket: str | None = None,
        base_image: str | None = None,
        docker_network: str | None = None,
        host_packages_root: str | None = None,
        host_linux_tmp_root: str | None = None,
        container_linux_tmp_root: str | None = None,
        host_drive_root: str | None = None,
    ):
        self._docker_socket = docker_socket
        self._base_image = base_image
        self._docker_network = docker_network
        self._host_packages_root = host_packages_root
        self._host_linux_tmp_root = host_linux_tmp_root
        self._container_linux_tmp_root = container_linux_tmp_root
        self._host_drive_root = host_drive_root

    @property
    def docker_socket(self) -> str:
        return self._docker_socket or os.environ.get("PORTAL_LINUX_DOCKER_SOCKET", "/var/run/docker.sock")

    @property
    def base_image(self) -> str:
        return self._base_image or os.environ.get("PORTAL_LINUX_BASE_IMAGE", "nercar-portal-linux-app-base:latest")

    @property
    def docker_network(self) -> str:
        return self._docker_network or os.environ.get("PORTAL_LINUX_DOCKER_NETWORK", "nercar-portal_default")

    @property
    def host_packages_root(self) -> str:
        return (self._host_packages_root or os.environ.get("PORTAL_HOST_APP_PACKAGES_SOURCE", "/data/nercar-portal/app_packages")).rstrip("/")

    @property
    def host_linux_tmp_root(self) -> str:
        return (self._host_linux_tmp_root or os.environ.get("PORTAL_HOST_LINUX_TMP_SOURCE", "/data/nercar-portal/linux_tmp")).rstrip("/")

    @property
    def container_linux_tmp_root(self) -> Path:
        return Path(self._container_linux_tmp_root or os.environ.get("PORTAL_LINUX_TMP_ROOT", "/linux_tmp")).resolve()

    @property
    def host_drive_root(self) -> str:
        return (self._host_drive_root or os.environ.get("PORTAL_HOST_DRIVE_SOURCE", "")).rstrip("/")

    def _client(self, timeout: float = 30.0) -> httpx.Client:
        transport = httpx.HTTPTransport(uds=self.docker_socket)
        return httpx.Client(transport=transport, base_url="http://docker", timeout=timeout)

    def check_ready(self) -> tuple[bool, str]:
        if not os.path.exists(self.docker_socket):
            return False, f"Docker Socket 不存在: {self.docker_socket}"
        try:
            with self._client(timeout=5.0) as client:
                ping = client.get("/_ping")
                if ping.status_code != 200:
                    return False, f"Docker Engine 响应异常: HTTP {ping.status_code}"
                img = client.get(f"/images/{self.base_image}/json")
                if img.status_code != 200:
                    return False, f"基础镜像 {self.base_image} 尚未构建"
            return True, f"Docker 就绪且基础镜像 {self.base_image} 可用"
        except Exception as exc:
            return False, f"无法连接 Docker Engine: {exc}"

    def _prepare_run_dirs(self, run_id: str) -> tuple[Path, Path, str, str]:
        local_root = self.container_linux_tmp_root / run_id
        local_tmp = local_root / "tmp"
        local_out = local_root / "output"
        local_tmp.mkdir(parents=True, exist_ok=True)
        local_out.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(local_root, 0o777)
            os.chmod(local_tmp, 0o777)
            os.chmod(local_out, 0o777)
        except OSError:
            pass
        host_tmp = f"{self.host_linux_tmp_root}/{run_id}/tmp"
        host_out = f"{self.host_linux_tmp_root}/{run_id}/output"
        return local_tmp, local_out, host_tmp, host_out

    def _build_container_spec(
        self,
        *,
        ui_mode: str,
        package_rel_path: str,
        entry_file: str,
        quota: LinuxContainerQuota,
        host_tmp: str,
        host_out: str,
        user_id: int,
        extra_env: dict[str, str],
        attach_network: bool,
    ) -> dict[str, Any]:
        clean_rel = str(package_rel_path or "").strip().strip("/")
        clean_entry = str(entry_file or "").strip().lstrip("/")
        binds = [
            f"{self.host_packages_root}/{clean_rel}:/app_pkg:ro",
            f"{host_tmp}:/tmp:rw",
            f"{host_out}:/output:rw",
        ]
        if self.host_drive_root:
            binds.append(f"{self.host_drive_root}/portal_u{int(user_id)}:/workspace:rw")

        env_map = {
            "NERCAR_ENTRY_FILE": f"/app_pkg/{clean_entry}",
            "NERCAR_UI_MODE": ui_mode,
            "NERCAR_OUTPUT_DIR": "/output",
            "NERCAR_WORKSPACE_DIR": "/workspace",
            **extra_env,
        }
        mem_bytes = quota.memory_mb * 1024 * 1024
        host_cfg: dict[str, Any] = {
            "Binds": binds,
            "NanoCpus": quota.cpu_cores * 1_000_000_000,
            "Memory": mem_bytes,
            "MemorySwap": mem_bytes,
            "PidsLimit": quota.pids_limit,
            "NetworkMode": self.docker_network if attach_network else "none",
            "AutoRemove": False,
        }
        if ui_mode == "tui_ssh":
            host_cfg["CapDrop"] = ["ALL"]
            host_cfg["CapAdd"] = ["CHOWN", "SETUID", "SETGID", "SYS_CHROOT", "DAC_OVERRIDE"]
        else:
            host_cfg["CapDrop"] = ["ALL"]
            host_cfg["CapAdd"] = ["SETUID", "SETGID"]
            host_cfg["SecurityOpt"] = ["no-new-privileges:true"]

        return {
            "Image": self.base_image,
            "Env": [f"{k}={v}" for k, v in env_map.items()],
            "WorkingDir": "/workspace",
            "HostConfig": host_cfg,
            "Labels": {
                "nercar.managed": "true",
                "nercar.ui_mode": ui_mode,
                "nercar.user_id": str(user_id),
            },
        }

    def container_exists(self, container_name: str) -> bool | None:
        """查询 Docker 容器是否存在；Socket 不可用或请求异常时返回 None（避免误回收）。"""
        if not container_name or not os.path.exists(self.docker_socket):
            return None
        try:
            with self._client(timeout=5.0) as client:
                resp = client.get(f"/containers/{container_name}/json")
                if resp.status_code == 200:
                    return True
                if resp.status_code == 404:
                    return False
                return None
        except Exception:
            return None

    def stop_and_remove_container(self, container_name: str) -> None:
        if not container_name or not os.path.exists(self.docker_socket):
            return
        try:
            with self._client(timeout=10.0) as client:
                client.post(f"/containers/{container_name}/kill")
                client.delete(f"/containers/{container_name}", params={"force": "1"})
        except Exception as exc:
            logger.debug("清理 Linux 容器 %s 忽略异常: %s", container_name, exc)

    def _inspect_container_ip(self, client: httpx.Client, container_id: str) -> str:
        resp = client.get(f"/containers/{container_id}/json")
        resp.raise_for_status()
        net_settings = resp.json().get("NetworkSettings") or {}
        networks = net_settings.get("Networks") or {}
        if self.docker_network in networks and networks[self.docker_network].get("IPAddress"):
            return str(networks[self.docker_network]["IPAddress"])
        for net_info in networks.values():
            if isinstance(net_info, dict) and net_info.get("IPAddress"):
                return str(net_info["IPAddress"])
        return str(net_settings.get("IPAddress") or "")

    @staticmethod
    def _wait_for_tcp(host: str, port: int, timeout_seconds: float = 12.0) -> bool:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            try:
                with socket.create_connection((host, port), timeout=0.6):
                    return True
            except OSError:
                time.sleep(0.25)
        return False

    def launch_batch(
        self,
        *,
        user_id: int,
        app_id: int,
        task_id: str,
        package_rel_path: str,
        entry_file: str,
        cpu_cores: int,
        memory_mb: int,
        integration_tier: str,
        sdk_endpoint: str | None = None,
        app_token: str | None = None,
        on_finished: Callable[[int, list[str], Path], None] | None = None,
    ) -> dict[str, Any]:
        ok, detail = self.check_ready()
        if not ok:
            raise DomainError(503, "linux_runner_unavailable", f"Linux 容器执行环境未就绪：{detail}")

        quota = enforce_linux_container_quota(cpu_cores, memory_mb)
        container_name = f"nercar-linux-batch-{task_id.lower()}"
        _local_tmp, local_out, host_tmp, host_out = self._prepare_run_dirs(task_id)
        extra_env = {"NERCAR_TASK_ID": task_id}
        if sdk_endpoint:
            extra_env["NERCAR_SDK_ENDPOINT"] = sdk_endpoint
        if app_token:
            extra_env["NERCAR_APP_TOKEN"] = app_token

        attach_network = integration_tier == "tier2_sdk" and bool(sdk_endpoint)
        spec = self._build_container_spec(
            ui_mode="headless_batch",
            package_rel_path=package_rel_path,
            entry_file=entry_file,
            quota=quota,
            host_tmp=host_tmp,
            host_out=host_out,
            user_id=user_id,
            extra_env=extra_env,
            attach_network=attach_network,
        )

        self.stop_and_remove_container(container_name)
        try:
            with self._client(timeout=20.0) as client:
                c_res = client.post("/containers/create", params={"name": container_name}, json=spec)
                if c_res.status_code not in (200, 201):
                    raise DomainError(502, "docker_create_failed", f"创建 Linux 容器失败: {c_res.text[:300]}")
                cid = str(c_res.json()["Id"])
                s_res = client.post(f"/containers/{cid}/start")
                if s_res.status_code not in (200, 204, 304):
                    client.delete(f"/containers/{cid}", params={"force": "1"})
                    raise DomainError(502, "docker_start_failed", f"启动 Linux 容器失败: {s_res.text[:300]}")
        except DomainError:
            raise
        except Exception as exc:
            raise DomainError(502, "docker_launch_error", f"调用 Docker 启动 Linux 容器失败: {exc}") from exc

        def _watch() -> None:
            exit_code = -1
            logs: list[str] = []
            try:
                with self._client(timeout=3600.0) as w_client:
                    wait_res = w_client.post(f"/containers/{cid}/wait")
                    if wait_res.status_code == 200:
                        exit_code = int(wait_res.json().get("StatusCode", -1))
                    log_res = w_client.get(
                        f"/containers/{cid}/logs",
                        params={"stdout": "1", "stderr": "1", "tail": "400"},
                    )
                    if log_res.status_code == 200:
                        logs = decode_docker_muxed_logs(log_res.content)
                    w_client.delete(f"/containers/{cid}", params={"force": "1"})
            except Exception as exc:
                logs.append(f"[runner-error] {exc}")
            finally:
                if on_finished is not None:
                    try:
                        on_finished(exit_code, logs, local_out)
                    except Exception:
                        logger.exception("Linux 批处理回调处理失败 task_id=%s", task_id)
                shutil.rmtree(self.container_linux_tmp_root / task_id, ignore_errors=True)

        threading.Thread(target=_watch, name=f"linux-watch-{task_id}", daemon=True).start()
        return {
            "container_name": container_name,
            "container_id": cid[:12],
            "quota": {"cpu_cores": quota.cpu_cores, "memory_mb": quota.memory_mb, "pids_limit": quota.pids_limit},
        }

    def launch_interactive(
        self,
        *,
        user_id: int,
        app_id: int,
        ui_mode: str,
        package_rel_path: str,
        entry_file: str,
        cpu_cores: int,
        memory_mb: int,
        jwt_secret: str,
        task_id: str | None = None,
        sdk_endpoint: str | None = None,
        app_token: str | None = None,
        on_exited: Callable[[int], None] | None = None,
    ) -> dict[str, Any]:
        ok, detail = self.check_ready()
        if not ok:
            raise DomainError(503, "linux_runner_unavailable", f"Linux 容器执行环境未就绪：{detail}")

        protocol = "ssh" if ui_mode == "tui_ssh" else "vnc"
        upstream_port = 2222 if protocol == "ssh" else 5900
        quota = enforce_linux_container_quota(cpu_cores, memory_mb)
        container_name = f"nercar-linux-u{int(user_id)}-a{int(app_id)}"
        run_id = f"ui_{int(user_id)}_{int(app_id)}_{uuid.uuid4().hex[:8]}"
        _local_tmp, _local_out, host_tmp, host_out = self._prepare_run_dirs(run_id)
        session_password = derive_linux_session_password(jwt_secret, user_id, app_id)

        extra_env = {
            "NERCAR_VNC_PASSWORD": session_password,
            "NERCAR_SSH_PASSWORD": session_password,
        }
        if task_id:
            extra_env["NERCAR_TASK_ID"] = task_id
        if sdk_endpoint:
            extra_env["NERCAR_SDK_ENDPOINT"] = sdk_endpoint
        if app_token:
            extra_env["NERCAR_APP_TOKEN"] = app_token

        spec = self._build_container_spec(
            ui_mode=ui_mode,
            package_rel_path=package_rel_path,
            entry_file=entry_file,
            quota=quota,
            host_tmp=host_tmp,
            host_out=host_out,
            user_id=user_id,
            extra_env=extra_env,
            attach_network=True,
        )

        self.stop_and_remove_container(container_name)
        try:
            with self._client(timeout=20.0) as client:
                c_res = client.post("/containers/create", params={"name": container_name}, json=spec)
                if c_res.status_code not in (200, 201):
                    raise DomainError(502, "docker_create_failed", f"创建 Linux 交互容器失败: {c_res.text[:300]}")
                cid = str(c_res.json()["Id"])
                s_res = client.post(f"/containers/{cid}/start")
                if s_res.status_code not in (200, 204, 304):
                    client.delete(f"/containers/{cid}", params={"force": "1"})
                    raise DomainError(502, "docker_start_failed", f"启动 Linux 交互容器失败: {s_res.text[:300]}")
                container_ip = self._inspect_container_ip(client, cid)
        except DomainError:
            shutil.rmtree(self.container_linux_tmp_root / run_id, ignore_errors=True)
            raise
        except Exception as exc:
            shutil.rmtree(self.container_linux_tmp_root / run_id, ignore_errors=True)
            raise DomainError(502, "docker_launch_error", f"调用 Docker 启动 Linux 交互容器失败: {exc}") from exc

        if not container_ip or not self._wait_for_tcp(container_ip, upstream_port, timeout_seconds=12.0):
            self.stop_and_remove_container(container_name)
            shutil.rmtree(self.container_linux_tmp_root / run_id, ignore_errors=True)
            raise DomainError(
                502,
                "linux_container_port_timeout",
                f"Linux 容器启动后 {protocol.upper()} 端口({upstream_port}) 未就绪，请检查入口程序是否正常驻留",
            )

        owner_token = cid[:12]
        try:
            vnc_proxy_registry.register(
                user_id,
                app_id,
                container_ip,
                upstream_port,
                container_name=container_name,
                protocol=protocol,
                owner_token=owner_token,
            )
        except ProxySlotConflictError as exc:
            self.stop_and_remove_container(container_name)
            shutil.rmtree(self.container_linux_tmp_root / run_id, ignore_errors=True)
            raise DomainError(409, "linux_proxy_slot_conflict", str(exc)) from exc
        listen_port = fixed_proxy_port(protocol, user_id, app_id)

        def _watch_interactive() -> None:
            exit_code = 0
            try:
                with self._client(timeout=86400.0) as w_client:
                    wait_res = w_client.post(f"/containers/{cid}/wait")
                    if wait_res.status_code == 200:
                        exit_code = int(wait_res.json().get("StatusCode", 0))
                    w_client.delete(f"/containers/{cid}", params={"force": "1"})
            except Exception:
                pass
            finally:
                vnc_proxy_registry.remove(user_id, app_id, protocol=protocol, expected_owner=owner_token)
                shutil.rmtree(self.container_linux_tmp_root / run_id, ignore_errors=True)
                if on_exited is not None:
                    try:
                        on_exited(exit_code)
                    except Exception:
                        pass

        threading.Thread(target=_watch_interactive, name=f"linux-ui-{container_name}", daemon=True).start()
        return {
            "container_name": container_name,
            "container_id": cid[:12],
            "container_ip": container_ip,
            "protocol": protocol,
            "proxy_port": listen_port,
            "quota": {"cpu_cores": quota.cpu_cores, "memory_mb": quota.memory_mb, "pids_limit": quota.pids_limit},
        }


linux_container_runner = LinuxContainerRunner()
