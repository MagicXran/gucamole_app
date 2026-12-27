import ctypes
from types import SimpleNamespace

import pytest

from scripts.mesa_present_lab.gl_queries import GlCounter, SceneQueries
from scripts.webrtc_lab_report import phases, scene_queries


class Driver:
    def __init__(self):
        self.ready = False
        self.calls = []
        self.handle = 0

    def begin(self):
        self.handle += 1
        return self.handle

    def end(self, handle):
        assert handle == self.handle

    def poll(self, handle):
        self.calls.append(handle)
        return (100 if handle % 2 else 0) if self.ready else None


def traverse(probe, paint):
    probe.mark("enter", paint)
    probe.mark("leave", paint)


def test_two_pass_gl_results_survive_batch_boundaries_and_a_late_poll():
    driver = Driver()
    probe = SceneQueries("primitives", lambda _: driver)
    traverse(probe, 2000)
    first = probe.drain()
    traverse(probe, 2000)
    traverse(probe, 2001)
    assert driver.calls == []
    traverse(probe, 2002)
    traverse(probe, 2002)
    assert driver.calls == [1]
    driver.ready = True
    traverse(probe, 2003)
    second = probe.drain()
    assert second["rows"] == [[2000, 1, 100, 2003], [2000, 2, 0, 2003], [2001, 1, 100, 2003]]
    report = scene_queries([{"gl": first}, {"gl": second}], {2000: 2, 2001: 2, 2002: 2})
    assert report["complete_paints"] == 1
    assert report["unpaired_results"] == 1 and report["pending"] == 3
    assert report["samples"]["2_pass_2"]["p50"] == 0


def test_probe_failure_is_latched_and_retained_in_later_batches():
    driver = Driver()
    probe = SceneQueries("elapsed_ns", lambda _: driver)
    probe.mark("enter", 1)
    probe.mark("enter", 1)
    error = probe.drain()["error"]
    assert "Overlapping" in error[-1]
    traverse(probe, 2)
    data = probe.drain()
    assert data["error"] == error and driver.handle == 1
    with pytest.raises(ValueError, match="GL probe error"):
        phases([{"pid": 11, "events": [], "gl": data}])


def test_backlog_is_bounded_without_a_busy_wait():
    driver = Driver()
    probe = SceneQueries("primitives", lambda _: driver)
    for paint in range(1, 100):
        traverse(probe, paint)
    data = probe.drain()
    assert data["pending"] == data["started"] == 16
    assert "backlog" in data["error"][-1]
    assert len(driver.calls) == 15


@pytest.mark.parametrize("bad", [[1, 1, 0, 3], [1, 2, 1, 2], [1, 3, 1, 4], [1, 2, -1, 4]])
def test_invalid_result_cannot_be_counted(bad):
    gl = dict(metric="primitives", rows=[[1, 1, 7, 3], bad], error=None, started=2, pending=0)
    with pytest.raises(ValueError, match="Invalid GL measurement"):
        scene_queries([{"gl": gl}], {1: 2})


def test_never_end_a_foreign_query_or_read_through_a_bound_query_buffer():
    driver = GlCounter.__new__(GlCounter)
    driver.context = 2
    driver.target = 0x88BF
    driver.gl = SimpleNamespace(wglGetCurrentContext=lambda: 3, glGetError=lambda: 0)
    handle = ctypes.c_uint(1)
    with pytest.raises(RuntimeError, match="context changed"):
        driver.end(handle)
    driver.gl.wglGetCurrentContext = lambda: 2
    driver.property = lambda _: 7
    with pytest.raises(RuntimeError, match="ownership changed"):
        driver.end(handle)
    driver.gl.glGetIntegerv = lambda key, value: setattr(value._obj, "value", 1)
    with pytest.raises(RuntimeError, match="buffer bound"):
        driver.poll(handle)


def test_software_d3d12_rejects_pipeline_statistics_before_loading_gl(monkeypatch):
    monkeypatch.setenv("GALLIUM_DRIVER", "d3d12")
    monkeypatch.setenv("D3D_ALWAYS_SOFTWARE", "1")
    monkeypatch.setattr(ctypes, "WinDLL", lambda _: pytest.fail("native GL touched"), raising=False)
    probe = SceneQueries("primitives")
    traverse(probe, 1)
    assert "quarantined" in probe.drain()["error"][-1]
