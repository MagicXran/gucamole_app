import json

import pytest

from scripts.mesa_present_lab.check_series import compare


def run(folder, viewport=(1654, 846), fallback=False, seq=2):
    folder.mkdir()
    files = {
        "app": dict(active=True, renderer=dict(renderer="D3D12 (Microsoft Basic Render Driver)"),
                    model="test", mesh_facets=123, elapsed_s=2.01, target_interval_ms=1),
        "app-camera": dict(window=[1920, 1080, 1], camera="fixed"),
        "app-swaps": dict(size=viewport, widget="QOpenGLWidget", swap_paced=True,
                          swap_timeouts=0, tail_probe="", swaps_ms=[30, 35], frame_ids=[1, 2]),
        "layout": [dict(kind="Gui::MainWindow", size=[1920, 1080])],
        "present": dict(closed=1, counts=[2, 2, 0, 2, 0, 0, 0, 0, 0, 0, 0, 174],
                        reads=[[1, 1, 0.1], [seq, 2, 0.1]]),
        "browser": dict(start=100, seconds=2, error="", fallback=fallback, video=0,
                        channels=[["portal-rgb-v1", "portal-mask-br-v2"]],
                        frames=[[80, 100, "visible"], [130, 31, "visible"],
                                [135, 30, "visible"], [2100, 150, "visible"]]),
    }
    for name, data in files.items():
        (folder / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
    (folder / "timing.txt").write_text("PDE-MODE 1 137 1920 1080\n", encoding="ascii")
    return folder


def test_same_outer_window_cannot_hide_changed_viewport(tmp_path):
    a = run(tmp_path / "a")
    b = run(tmp_path / "b", viewport=(1654, 807))
    with pytest.raises(ValueError, match="different viewport"):
        compare([a, b])


def test_counts_source_separately_and_keeps_idle_tail(tmp_path):
    result = compare([run(tmp_path / "a"), run(tmp_path / "b")])
    assert result["a"] == result["b"]
    assert result["a"]["app"]["count"] == 2
    assert result["a"]["canvas"]["count"] == 1
    assert result["a"]["canvas"]["sliding_min"] == 0
    assert result["a"]["canvas"]["tail_gap_ms"] == 1970


def test_fail_closed_on_bad_handoff(tmp_path):
    with pytest.raises(ValueError, match="RGB channel"):
        compare([run(tmp_path / "fallback", fallback=True)])
    with pytest.raises(ValueError, match="present/close"):
        compare([run(tmp_path / "stale", seq=1)])
    a = run(tmp_path / "worker")
    (a / "worker-error.json").touch()
    with pytest.raises(ValueError, match="worker-error"):
        compare([a])


def test_cannot_mix_discrete_quality_and_motion_runs(tmp_path):
    a, b = run(tmp_path / "a"), run(tmp_path / "b")
    (b / "moments.json").write_text("[]", encoding="ascii")
    with pytest.raises(ValueError, match="different discrete"):
        compare([a, b])
