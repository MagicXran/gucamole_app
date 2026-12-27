"""Exercise the isolated startup contract without launching an industrial application."""
import os
from pathlib import Path
import runpy
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
LAB = SCRIPTS / "mesa_present_lab"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows launcher compiler")
def test_published_launcher_lab_is_explicit_and_scoped(tmp_path):
    build = SCRIPTS / "windows" / "build-published-launcher.ps1"
    home = tmp_path / "test app"
    exe = home / "FreeCAD-lab" / "bin" / "FreeCAD.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    normal = home / "other.exe"
    normal.touch()

    def compile_launcher(alias, target, *flags):
        # Windows PowerShell must discover its own built-in modules when pytest runs under pwsh.
        env = os.environ.copy()
        env.pop("PSMODULEPATH", None)
        return subprocess.run([
            "powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(build),
            "-Alias", alias, "-Executable", str(target), "-OutputDirectory", str(home), *flags,
        ], env=env, capture_output=True, timeout=30)

    assert compile_launcher("portal-normal", normal).returncode == 0
    assert compile_launcher("portal-lab", normal, "-FreeCadPresentLab").returncode != 0
    assert not (home / "portal-lab.exe").exists()
    result = compile_launcher("portal-lab", exe, "-FreeCadPresentLab")
    assert result.returncode == 0, result.stderr
    for alias, enabled in (("portal-normal", False), ("portal-lab", True)):
        binary = (home / (alias + ".exe")).read_bytes()
        for marker in ("QT_OPENGL_DLL", "PORTAL_STREAM_REQUIRE_PRESENT_V2", "portal_present.FCMacro"):
            assert (marker.encode("utf-16le") in binary) == enabled
    assert not list(home.glob("*.cs"))


def test_publisher_patch_applies_to_export(tmp_path):
    # Git applies unified diffs to LF exports, even on a CRLF checkout.
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("qt_present_lab.py", "webrtc_cpu_benchmark.FCMacro"):
        (scripts / name).write_bytes((SCRIPTS / name).read_text(encoding="utf8").encode())
    patch = (LAB / "qt-publisher.patch").read_text(encoding="utf8").encode()
    for options in (["--check"], []):
        subprocess.run(["git", "apply", *options, "-"], input=patch, cwd=tmp_path, check=True)
    for file in scripts.iterdir():
        compile(file.read_bytes(), str(file), "exec")
    assert 'layout = "PRESENT2"' in (scripts / "qt_present_lab.py").read_text(encoding="utf8")


@pytest.mark.parametrize("case", ["fresh", "existing", "auxiliary", "ambiguous",
                                  "missing_document", "multiple_documents", "scaled", "replay", "wrong_layout"])
def test_startup_uses_only_one_live_surface(tmp_path, monkeypatch, case):
    home = tmp_path / "FreeCAD-lab"
    macro = home / "bin" / "portal_present.FCMacro"
    macro.parent.mkdir(parents=True)
    macro.write_bytes((LAB / macro.name).read_bytes())
    for key, value in {
        "PORTAL_PRESENT_LAB": "a" * 32, "GALLIUM_DRIVER": "d3d12",
        "LIBGL_ALWAYS_SOFTWARE": "1", "D3D_ALWAYS_SOFTWARE": "1",
    }.items():
        monkeypatch.setenv(key, value)
    for key in ("PDE_RGB_REPLAY", "PDE_FREECAD_TEST", "PORTAL_CPU_TEST_DIR"):
        monkeypatch.delenv(key, raising=False)
    if case == "replay":
        monkeypatch.setenv("PDE_RGB_REPLAY", "1")

    app = SimpleNamespace(getHomePath=lambda: str(home), newDocument=Mock(),
                          ActiveDocument=None if case == "fresh" else object())
    surface = SimpleNamespace(width=lambda: 1920, height=lambda: 1080,
                              devicePixelRatio=lambda: 2 if case == "scaled" else 1)
    widget = SimpleNamespace(isVisible=lambda: True, window=lambda: window)
    auxiliary = SimpleNamespace(isVisible=lambda: True, window=lambda: window)
    widgets = [widget, widget] if case == "ambiguous" else [widget]
    if case == "auxiliary":
        widgets.insert(0, auxiliary)
    document = SimpleNamespace(isAncestorOf=lambda item: item is widget)
    area = SimpleNamespace(isVisible=lambda: True,
                           activeSubWindow=lambda: None if case == "missing_document" else document)
    areas = [area, area] if case == "multiple_documents" else [area]
    gl_type, mdi_type = object(), object()
    attempts = iter([[], widgets])
    window = SimpleNamespace(windowHandle=lambda: surface, showNormal=Mock(),
                             setFixedSize=Mock(), update=Mock(),
                             findChildren=Mock(side_effect=lambda kind: areas if kind is mdi_type
                                               else next(attempts, widgets)))
    gui = Mock()
    gui.getMainWindow.return_value = window
    qt = Mock()
    queue = []
    qt.QTimer.singleShot.side_effect = lambda delay, callback: queue.append(callback)
    for name, module in (("FreeCAD", app), ("FreeCADGui", gui), ("PySide6.QtCore", qt),
                         ("PySide6.QtOpenGLWidgets", SimpleNamespace(QOpenGLWidget=gl_type)),
                         ("PySide6.QtWidgets", SimpleNamespace(QMdiArea=mdi_type))):
        monkeypatch.setitem(sys.modules, name, module)
    provider = Mock(layout="PRESENT1" if case == "wrong_layout" else "PRESENT2")
    load = Mock(return_value={"PresentLab": provider})
    monkeypatch.setattr(runpy, "run_path", load)

    def launch():
        exec(compile(macro.read_bytes(), str(macro), "exec"), {})
        while queue:
            queue.pop(0)()

    if case not in ("fresh", "existing", "auxiliary"):
        with pytest.raises(RuntimeError, match={
            "ambiguous": "exactly one", "scaled": "physical application",
            "missing_document": "exactly one", "multiple_documents": "exactly one",
            "replay": "isolated live", "wrong_layout": "top-down",
        }[case]):
            launch()
        provider.assert_not_called()
        if case == "replay":
            load.assert_not_called()
        return
    launch()
    load.assert_called_once_with(str(macro.with_name("qt_present_lab.py")))
    if case == "fresh":
        app.newDocument.assert_called_once_with("Untitled")
    else:
        app.newDocument.assert_not_called()
    window.setFixedSize.assert_called_once_with(1920, 1080)
    provider.assert_called_once_with(window, widget)
    qt.QCoreApplication.instance().aboutToQuit.connect.assert_called_once_with(provider.return_value.close)
    gui.activeDocument().activeView().redraw.assert_called_once_with()
    window.update.assert_called_once_with()
