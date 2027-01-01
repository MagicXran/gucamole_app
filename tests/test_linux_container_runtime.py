from pathlib import Path

import pytest

from backend.domain_events import DomainError
from backend.linux_container_runtime import build_linux_container_spec
from backend.vnc_proxy_router import FixedRouteProxyRegistry


def test_linux_container_spec_enforces_least_privilege_and_mounts(tmp_path: Path):
    spec = build_linux_container_spec(
        app_code="mesh-viewer",
        version="1.2.0",
        entry_file="MeshViewer.AppImage",
        user_id=7,
        task_id="task_abc",
        ui_mode="gui_vnc",
        cpu_cores=4,
        memory_mb=4096,
        packages_root=tmp_path / "pkgs",
        drive_root=tmp_path / "drive",
    )
    cmd = spec.to_docker_command()
    assert "--read-only" in cmd
    assert "--cap-drop=ALL" in cmd
    assert "--security-opt=no-new-privileges:true" in cmd
    assert "--cpus" in cmd and "4.00" in cmd
    assert "--memory" in cmd and "4096m" in cmd
    assert spec.env["APPIMAGE_EXTRACT_AND_RUN"] == "1"
    assert spec.env["NERCAR_WORKSPACE_DIR"] == "/workspace"
    assert spec.env["NERCAR_OUTPUT_DIR"] == "/output"
    assert any(part.endswith(":/opt/app:ro") for part in cmd)
    assert any(part.endswith(":/workspace:rw") for part in cmd)
    assert any(part.endswith(":/output:rw") for part in cmd)

    with pytest.raises(DomainError):
        build_linux_container_spec(
            app_code="mesh-viewer",
            version="1.2.0",
            entry_file="../../etc/shadow",
            user_id=7,
            task_id="task_bad",
            packages_root=tmp_path / "pkgs",
            drive_root=tmp_path / "drive",
        )


def test_fixed_route_proxy_keeps_stable_key_across_container_ports():
    reg = FixedRouteProxyRegistry()
    key1 = reg.register(user_id=7, app_id=12, host="172.22.0.10", port=5901, container_name="simapp-u7-t1")
    key2 = reg.register(user_id=7, app_id=12, host="172.22.0.11", port=5909, container_name="simapp-u7-t2")
    assert key1 == key2 == "u7_app12"
    target = reg.resolve(key1)
    assert target is not None
    assert target.host == "172.22.0.11"
    assert target.port == 5909
    reg.remove(user_id=7, app_id=12)
    assert reg.resolve(key1) is None
