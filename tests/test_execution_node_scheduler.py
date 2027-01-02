import io
import struct
import tarfile
from pathlib import Path

import pytest

from backend.domain_events import DomainError
from backend.execution_node_service import (
    ExecutionNodeCandidate,
    SchedulingRequirement,
    select_execution_node,
)
from backend.linux_container_runner import decode_docker_muxed_logs, enforce_linux_container_quota
from backend.package_inspector import PackageInspectionError, safe_extract_tar_gz
from backend.vnc_proxy_router import compute_fixed_proxy_slot, derive_linux_session_password, fixed_proxy_port


def _node(**overrides) -> ExecutionNodeCandidate:
    base = dict(
        id=1,
        node_key="win-rds-01",
        display_name="Windows RDS #1",
        os_type="windows",
        arch="x64",
        host="10.0.9.108",
        port=3389,
        protocol="rdp",
        runner_ready=True,
        capabilities=("win_exe",),
        max_concurrent_sessions=10,
        weight=100,
        status="active",
        last_health_status="healthy",
        active_userapp_sessions=0,
        commercial_active_sessions=0,
    )
    base.update(overrides)
    return ExecutionNodeCandidate(**base)


def test_five_stage_scheduler_fail_closed_filters_and_load_scoring():
    win1 = _node(id=1, node_key="win-rds-01", host="10.0.9.108", runner_ready=True, active_userapp_sessions=4, max_concurrent_sessions=10, weight=100)
    win2_unready = _node(id=2, node_key="win-rds-02", host="10.0.3.31", port=7301, runner_ready=False, active_userapp_sessions=0, max_concurrent_sessions=8, weight=80)
    linux1 = _node(id=3, node_key="linux-portal-local", os_type="linux", host="127.0.0.1", port=0, protocol="docker_local", runner_ready=True, capabilities=("linux_bin", "headless_batch", "gui_vnc"), max_concurrent_sessions=2, weight=50)

    # 1. win-rds-02 is unready -> must pick win-rds-01
    d1 = select_execution_node([win1, win2_unready, linux1], SchedulingRequirement(runtime_kind="win_exe"))
    assert d1.node.node_key == "win-rds-01"

    # 2. Once win-rds-02 is ready and less loaded -> picks win-rds-02
    win2_ready = _node(id=2, node_key="win-rds-02", host="10.0.3.31", port=7301, runner_ready=True, active_userapp_sessions=0, max_concurrent_sessions=8, weight=80)
    d2 = select_execution_node([win1, win2_ready, linux1], SchedulingRequirement(runtime_kind="win_exe"))
    assert d2.node.node_key == "win-rds-02"

    # 3. Commercial load penalty shifts traffic away from busy commercial node
    win1_busy_comm = _node(id=1, node_key="win-rds-01", active_userapp_sessions=0, commercial_active_sessions=4, weight=100)
    win2_idle = _node(id=2, node_key="win-rds-02", active_userapp_sessions=0, commercial_active_sessions=0, weight=80)
    d3 = select_execution_node([win1_busy_comm, win2_idle], SchedulingRequirement(runtime_kind="win_exe"))
    assert d3.node.node_key == "win-rds-02"

    # 4. Warm cache breaks tie on equally idle nodes
    win1_idle = _node(id=1, node_key="win-rds-01", weight=100)
    d4 = select_execution_node(
        [win1_idle, win2_idle],
        SchedulingRequirement(runtime_kind="win_exe", warm_cache_node_ids=frozenset({2})),
    )
    assert d4.node.node_key == "win-rds-02"

    # 5. Pinned node is strictly enforced (and fails closed if draining/unready)
    d5 = select_execution_node(
        [win1_idle, win2_idle],
        SchedulingRequirement(runtime_kind="win_exe", placement_mode="pinned_node", target_node_id=2),
    )
    assert d5.node.node_key == "win-rds-02"

    with pytest.raises(DomainError) as exc_pin:
        select_execution_node(
            [win1_idle, win2_unready],
            SchedulingRequirement(runtime_kind="win_exe", placement_mode="pinned_node", target_node_id=2),
        )
    assert exc_pin.value.code == "pinned_node_unavailable"

    # 6. Draining / full nodes rejected fail-closed
    win1_draining = _node(id=1, node_key="win-rds-01", status="draining")
    with pytest.raises(DomainError) as exc_none:
        select_execution_node([win1_draining], SchedulingRequirement(runtime_kind="win_exe"))
    assert exc_none.value.code == "no_eligible_execution_node"

    linux_full = _node(
        id=3,
        node_key="linux-portal-local",
        os_type="linux",
        protocol="docker_local",
        runner_ready=True,
        capabilities=("linux_bin", "headless_batch"),
        max_concurrent_sessions=2,
        active_userapp_sessions=2,
    )
    with pytest.raises(DomainError) as exc_cap:
        select_execution_node(
            [linux_full],
            SchedulingRequirement(runtime_kind="linux_bin", required_capabilities=("headless_batch",)),
        )
    assert exc_cap.value.code == "execution_nodes_at_capacity"


def test_linux_quota_guardrail_and_muxed_log_decoding():
    q = enforce_linux_container_quota(8, 16384, host_max_cpu_cores=2, host_max_memory_mb=2048)
    assert q.cpu_cores == 2
    assert q.memory_mb == 2048
    assert q.pids_limit == 256

    q_min = enforce_linux_container_quota(0, 64, host_max_cpu_cores=2, host_max_memory_mb=2048)
    assert q_min.cpu_cores == 1
    assert q_min.memory_mb == 256

    payload1 = b"hello stdout\n"
    payload2 = b"warn stderr\n"
    muxed = (
        bytes([1, 0, 0, 0]) + struct.pack(">I", len(payload1)) + payload1
        + bytes([2, 0, 0, 0]) + struct.pack(">I", len(payload2)) + payload2
    )
    assert decode_docker_muxed_logs(muxed) == ["hello stdout", "warn stderr"]
    assert decode_docker_muxed_logs(b"plain line 1\r\nplain line 2\n") == ["plain line 1", "plain line 2"]


def test_fixed_proxy_slot_and_password_are_deterministic_for_p4():
    p1 = fixed_proxy_port("vnc", 1, 35)
    p2 = fixed_proxy_port("vnc", 1, 35)
    ps = fixed_proxy_port("ssh", 1, 35)
    assert p1 == p2
    assert 15901 <= p1 <= 15916
    assert 15201 <= ps <= 15216
    assert compute_fixed_proxy_slot(1, 35) == compute_fixed_proxy_slot(1, 35)
    assert derive_linux_session_password("sec", 1, 35) == derive_linux_session_password("sec", 1, 35)
    assert derive_linux_session_password("sec", 1, 35) != derive_linux_session_password("sec", 2, 35)


def test_safe_extract_tar_gz_blocks_zipslip_and_symlinks(tmp_path: Path):
    good_tar = tmp_path / "good.tar.gz"
    with tarfile.open(good_tar, "w:gz") as tf:
        info = tarfile.TarInfo("bin/solver.sh")
        data = b"#!/bin/sh\necho ok\n"
        info.size = len(data)
        info.mode = 0o755
        tf.addfile(info, io.BytesIO(data))
    out_dir = tmp_path / "out"
    safe_extract_tar_gz(good_tar, out_dir)
    assert (out_dir / "bin" / "solver.sh").is_file()

    evil_tar = tmp_path / "evil.tar.gz"
    with tarfile.open(evil_tar, "w:gz") as tf:
        info = tarfile.TarInfo("../../pwn.sh")
        info.size = 2
        tf.addfile(info, io.BytesIO(b"hi"))
    with pytest.raises(PackageInspectionError, match="ZipSlip"):
        safe_extract_tar_gz(evil_tar, tmp_path / "out_evil")


def test_fixed_proxy_registry_rejects_slot_collision_and_protects_replacement_owner():
    from backend.vnc_proxy_router import FixedRouteProxyRegistry, ProxySlotConflictError

    reg = FixedRouteProxyRegistry()
    # user 1 app 1 and user 1 app 17 map to the exact same slot (15901)
    assert fixed_proxy_port("vnc", 1, 1) == fixed_proxy_port("vnc", 1, 17)
    reg.register(1, 1, "172.19.0.10", 5900, container_name="c1", protocol="vnc", owner_token="cid_a")

    with pytest.raises(ProxySlotConflictError):
        reg.register(1, 17, "172.19.0.11", 5900, container_name="c2", protocol="vnc", owner_token="cid_b")

    # Replacing the same (user, app) pair succeeds and old watcher cannot evict the replacement
    reg.register(1, 1, "172.19.0.12", 5900, container_name="c1", protocol="vnc", owner_token="cid_new")
    assert reg.remove(1, 1, protocol="vnc", expected_owner="cid_a") is None
    assert reg.resolve_by_port(fixed_proxy_port("vnc", 1, 1)).host == "172.19.0.12"

    # Matching owner releases cleanly, allowing app 17 to claim the slot
    assert reg.remove(1, 1, protocol="vnc", expected_owner="cid_new") is not None
    reg.register(1, 17, "172.19.0.11", 5900, container_name="c2", protocol="vnc", owner_token="cid_b")
    assert reg.resolve_by_port(fixed_proxy_port("vnc", 1, 17)).host == "172.19.0.11"


def test_reconcile_orphan_leases_releases_terminal_and_vanished_containers_only():
    from backend.execution_node_service import ExecutionNodeService

    class FakeLeaseRepo:
        def __init__(self):
            self.released = []

        def list_running_leases(self):
            return [
                {"id": 1, "task_id": "t_done", "container_name": None, "task_status": "succeeded", "age_seconds": 5},
                {"id": 2, "task_id": "t_fail", "container_name": None, "task_status": "failed", "age_seconds": 5},
                {"id": 3, "task_id": "t_live", "container_name": "c_live", "task_status": "running", "age_seconds": 600},
                {"id": 4, "task_id": "t_gone", "container_name": "c_gone", "task_status": "running", "age_seconds": 600},
                {"id": 5, "task_id": "t_starting", "container_name": "c_new", "task_status": "running", "age_seconds": 20},
                {"id": 6, "task_id": "t_unknown_docker", "container_name": "c_err", "task_status": "running", "age_seconds": 600},
            ]

        def release_lease(self, lease_id, *, status="released"):
            self.released.append((lease_id, status))

    repo = FakeLeaseRepo()
    svc = ExecutionNodeService(repo=repo)
    docker_state = {"c_live": True, "c_gone": False, "c_new": False, "c_err": None}

    count = svc.reconcile_orphan_leases(container_exists_fn=lambda name: docker_state[name])
    assert count == 3
    assert repo.released == [(1, "released"), (2, "failed"), (4, "failed")]


def test_resolve_remote_session_external_url_hardening(monkeypatch):
    import backend.router as router_mod

    monkeypatch.setattr(router_mod, "CONFIG", {"guacamole": {"external_url": "http://10.0.9.93:8880/remote-session"}})
    assert router_mod.resolve_remote_session_external_url("https", "portal.example:8443") == "https://portal.example:8443/remote-session"
    assert router_mod.resolve_remote_session_external_url("javascript", "portal.example") == "http://portal.example/remote-session"
    assert router_mod.resolve_remote_session_external_url("http", "evil.example\r\nX-Injected: 1") == ""

    monkeypatch.setattr(router_mod, "CONFIG", {"guacamole": {"external_url": "http://10.0.9.93:8880//evil.com"}})
    assert router_mod.resolve_remote_session_external_url("http", "portal.example") == "http://portal.example/remote-session"

    monkeypatch.setattr(router_mod, "CONFIG", {"guacamole": {"external_url": "http://10.0.9.93:8880"}})
    assert router_mod.resolve_remote_session_external_url("http", "portal.example") == "http://portal.example/remote-session"


def test_linux_runner_interactive_cleans_temp_dir_and_handles_slot_conflict(tmp_path: Path, monkeypatch):
    import time
    from backend.linux_container_runner import LinuxContainerRunner
    from backend.vnc_proxy_router import vnc_proxy_registry

    class FakeResp:
        def __init__(self, status_code, data=None):
            self.status_code = status_code
            self._data = data or {}
            self.text = str(self._data)

        def json(self):
            return self._data

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    class FakeDockerClient:
        def __init__(self):
            self.deleted = []
            self.killed = []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, params=None, json=None):
            if url == "/containers/create":
                return FakeResp(201, {"Id": "abcdef1234567890"})
            if url.endswith("/start"):
                return FakeResp(204)
            if url.endswith("/wait"):
                time.sleep(0.05)
                return FakeResp(200, {"StatusCode": 0})
            if url.endswith("/kill"):
                self.killed.append(url)
                return FakeResp(204)
            return FakeResp(404)

        def get(self, url, params=None):
            if url == "/_ping":
                return FakeResp(200)
            if url.startswith("/images/"):
                return FakeResp(200, {"Id": "img"})
            if url.endswith("/json"):
                return FakeResp(200, {"NetworkSettings": {"Networks": {"nercar-portal_default": {"IPAddress": "172.19.0.55"}}}})
            return FakeResp(404)

        def delete(self, url, params=None):
            self.deleted.append(url)
            return FakeResp(204)

    fake_client = FakeDockerClient()
    runner = LinuxContainerRunner(
        docker_socket=str(tmp_path / "docker.sock"),
        base_image="test-base:latest",
        host_packages_root=str(tmp_path / "pkgs"),
        host_linux_tmp_root=str(tmp_path / "linux_tmp"),
        container_linux_tmp_root=str(tmp_path / "linux_tmp"),
    )
    (tmp_path / "docker.sock").write_text("", encoding="utf-8")
    monkeypatch.setattr(runner, "_client", lambda timeout=30.0: fake_client)
    monkeypatch.setattr(runner, "_wait_for_tcp", lambda host, port, timeout_seconds=12.0: True)

    # Occupy slot 1 with (1, 17) first -> launching (1, 1) must fail 409 and clean up container + temp dir
    vnc_proxy_registry.register(1, 17, "172.19.0.99", 5900, container_name="other", protocol="vnc", owner_token="owner17")
    try:
        with pytest.raises(DomainError) as exc:
            runner.launch_interactive(
                user_id=1,
                app_id=1,
                ui_mode="gui_vnc",
                package_rel_path="demo/v1.0.0",
                entry_file="app",
                cpu_cores=2,
                memory_mb=1024,
                jwt_secret="secret",
            )
        assert exc.value.code == "linux_proxy_slot_conflict"
        assert list((tmp_path / "linux_tmp").glob("ui_1_1_*")) == []
        assert any("/kill" in u for u in fake_client.killed)
    finally:
        vnc_proxy_registry.remove(1, 17, protocol="vnc", expected_owner="owner17")

    # Normal launch creates unique run_id dir and removes it once watcher exits
    exited = []
    runner.launch_interactive(
        user_id=1,
        app_id=1,
        ui_mode="gui_vnc",
        package_rel_path="demo/v1.0.0",
        entry_file="app",
        cpu_cores=2,
        memory_mb=1024,
        jwt_secret="secret",
        on_exited=lambda code: exited.append(code),
    )
    deadline = time.monotonic() + 2.0
    while not exited and time.monotonic() < deadline:
        time.sleep(0.05)
    assert exited == [0]
    assert list((tmp_path / "linux_tmp").glob("ui_1_1_*")) == []
    assert vnc_proxy_registry.resolve_by_port(fixed_proxy_port("vnc", 1, 1)) is None
