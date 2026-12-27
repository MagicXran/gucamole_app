import hashlib
from pathlib import Path

import pytest

from scripts.mesa_present_lab.check_poses import LATTICE, canvas_hash, ordered


def test_bgra_oracle_covers_all_channel_values_and_ignores_alpha():
    bgra = b"".join(bytes([x, 255 - x, x // 2, x % 3]) for x in range(256))
    expected = bytearray()
    for i in range(0, len(bgra), 4):
        for channel in reversed(bgra[i:i+3]):
            expected.append(min(range(0, 256, 5), key=lambda v: abs(v - channel)))
        expected.append(255)
    assert max(abs(value - i) for i, value in enumerate(LATTICE)) == 2
    assert canvas_hash(bgra) == hashlib.sha256(expected).hexdigest()


def test_repeated_state_requires_new_observation():
    ordered(["a", "b", "a"], ["a", "noise", "b", "a"], "poses")
    with pytest.raises(ValueError, match="image 3"):
        ordered(["a", "b", "a"], ["a", "a", "b"], "poses")


def test_application_cache_only_in_disposable_macro(monkeypatch):
    import ast
    import os
    from types import SimpleNamespace

    path = Path(__file__).resolve().parents[1] / "scripts" / "webrtc_cpu_benchmark.FCMacro"
    module = ast.parse(path.read_text(encoding="utf-8"))
    module.body = [node for node in module.body if isinstance(node, ast.ClassDef)
                   and node.name == "CpuBenchmark"]
    saved = {}
    scope = dict(coin=SimpleNamespace(SoSeparator=SimpleNamespace(ON=1)),
                 save_json=saved.__setitem__, PEER_TEST=False, os=os)
    exec(compile(module, str(path), "exec"), scope)
    cls = scope["CpuBenchmark"]
    app = cls.__new__(cls)
    field = SimpleNamespace(value=2)
    field.getValue = lambda: field.value
    field.setValue = lambda value: setattr(field, "value", value)
    root = SimpleNamespace(getField=lambda key: field if key == "renderCaching" else None,
                           getTypeId=lambda: SimpleNamespace(getName=lambda: "SoFCSelectionRoot"))
    obj = SimpleNamespace(Name="Test", ViewObject=SimpleNamespace(RootNode=root))
    app.doc = SimpleNamespace(Objects=[obj])
    monkeypatch.setenv("PDE_CAD_RENDER_CACHE", "on")
    def stop_at_redraw():
        raise StopIteration

    app.view = SimpleNamespace(redraw=stop_at_redraw)
    with pytest.raises(StopIteration):
        app.ready()
    assert not saved and field.value == 2
    app.configure_render_cache("baseline")
    assert saved["roots.json"] == [["SoFCSelectionRoot", "2", "2"]]
    app.configure_render_cache("on")
    assert saved["roots.json"] == [["SoFCSelectionRoot", "2", "1"]]
    with pytest.raises(ValueError, match="PDE_CAD_RENDER_CACHE"):
        app.configure_render_cache("invalid")
    root.getField = lambda key: None
    with pytest.raises(RuntimeError, match="Missing renderCaching"):
        app.configure_render_cache("on")
