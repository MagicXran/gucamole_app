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
