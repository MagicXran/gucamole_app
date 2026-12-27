"""FreeCAD server macro tests with Qt and Coin stand-ins. No desktop is opened."""
from pathlib import Path
import sys
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest


MACRO = Path(__file__).resolve().parents[1] / "scripts/windows/freecad/portal_present.FCMacro"


class Field:
    def __init__(self, value):
        self.value = value

    def getValue(self):
        return self.value

    def setValue(self, value):
        self.value = value


class Label:
    pass


class Document:
    def __init__(self, count):
        self.scans = 0
        self.nodes = {}
        for i in range(count):
            switch = NS(whichChild=Field(i % 2))
            self.nodes[str(i)] = NS(Name=str(i), TypeId="App::FeaturePython", Proxy=Label(),
                                    ViewObject=NS(SwitchNode=switch, Visibility=True))

    @property
    def Objects(self):
        self.scans += 1
        return list(self.nodes.values())

    def getObject(self, name):
        return self.nodes.get(name)

    def switches(self):
        return [obj.ViewObject.SwitchNode.whichChild.getValue() for obj in self.nodes.values()]


@pytest.fixture
def session(monkeypatch):
    class Widget:
        def window(self):
            return window

    class Object:
        def __init__(self, parent):
            self.parent = parent

    def build(count):
        state = NS(doc=Document(count), camera=NS(position=Field(Field((0, 1, 2))),
                   orientation=Field(Field((0, 0, 0, 1))), height=Field(10)))
        state.docs = {"active": state.doc}
        view = NS(getCameraNode=lambda: state.camera, redraw=Mock())
        state.view = view
        app = NS(activeDocument=lambda: state.doc, listDocuments=lambda: state.docs, Console=Mock())
        gui = NS(activeDocument=lambda: NS(activeView=lambda: state.view))
        events = NS(Paint=1, MouseButtonPress=2, Wheel=3, Hide=4, MouseButtonRelease=5)
        qt = NS(QEvent=events, QObject=Object, QTimer=lambda parent: Mock(),
                QCoreApplication=Mock(), Qt=NS(MiddleButton=2, RightButton=3))
        for name, mod in (("FreeCAD", app), ("FreeCADGui", gui), ("PySide6.QtCore", qt),
                          ("PySide6.QtOpenGLWidgets", NS(QOpenGLWidget=Widget)),
                          ("PySide6.QtWidgets", NS(QApplication=Mock(), QMdiArea=Mock()))):
            monkeypatch.setitem(sys.modules, name, mod)
        scope = {}
        code, call = MACRO.read_text(encoding="utf8").rsplit("\nstart_portal_present()", 1)
        assert not call.strip()
        exec(compile(code, str(MACRO), "exec"), scope)
        state.lod = scope["_MotionAnnotationLod"](window)
        state.timer = state.lod._restore_timer
        state.timeout = state.timer.timeout.connect.call_args.args[0]
        state.fire = lambda name, button=2: state.lod.eventFilter(
            Widget(), NS(type=lambda: getattr(events, name), button=lambda: button))
        return state

    window = object()
    return build


def test_camera_motion_after_release_extends_lod_without_touching_second_session(session):
    arch, engine = session(83), session(0)
    original = arch.doc.switches()
    for s in (arch, engine):
        assert not s.fire("Paint")
        s.fire("MouseButtonPress")
        s.fire("MouseButtonRelease")
    for step in range(1, 21):
        for s in (arch, engine):
            s.camera.orientation.value.setValue((0, 0, step, 1))
            assert not s.fire("Paint")
            assert s.timer.start.call_count == step + 1
            assert s.doc.scans == 1
    assert arch.doc.switches() == [-1] * 83
    engine.timeout()
    assert arch.doc.switches() == [-1] * 83
    arch.timeout()
    assert arch.doc.switches() == original
    arch.view.redraw.assert_called_once()
    arch.fire("Paint")
    assert arch.doc.switches() == original
    assert arch.doc.scans == 1


@pytest.mark.parametrize("field", ["position", "orientation", "height", "heightAngle"])
def test_camera_without_button_including_perspective_and_stationary_paints(session, field):
    s = session(12)
    if field == "heightAngle":
        del s.camera.height
        s.camera.heightAngle = Field(1.5)
    s.fire("Paint")
    s.fire("Paint")
    assert s.doc.scans == 0
    value = getattr(s.camera, field)
    if field in ("position", "orientation"):
        value.value.setValue((1, 0, 0, 0))
    else:
        value.setValue(3)
    s.fire("Paint")
    assert s.doc.switches() == [-1] * 12
    s.fire("Paint")
    s.timer.start.assert_called_once_with(360)
    s.timeout()
    assert s.doc.switches() == [0, 1] * 6


def test_switch_and_close_do_not_overwrite_other_switches_or_document(session):
    s = session(13)
    old = s.doc
    original = old.switches()
    s.fire("Wheel")
    old.nodes["0"].ViewObject.Visibility = False
    old.nodes["1"].ViewObject.SwitchNode.whichChild.setValue(2)
    old.nodes.pop("2")
    old.nodes["3"] = Document(4).nodes["3"]
    old.nodes["3"].ViewObject.SwitchNode.whichChild.setValue(-1)
    s.doc = s.docs["next"] = Document(12)
    s.fire("Paint")
    assert old.switches() == [-1, 2, -1] + original[4:]
    assert s.doc.switches() == [0, 1] * 6
    s.fire("Wheel")
    s.docs.clear()
    s.doc = None
    s.fire("Hide")
    assert not s.lod._culled
    s.view.redraw.assert_not_called()


def test_light_scene_drawing_sheet_and_hidden_annotations(session):
    s = session(12)
    s.doc.nodes["0"].ViewObject.Visibility = False
    original = s.doc.switches()
    s.fire("Wheel")
    s.fire("Wheel")
    assert s.doc.scans == 1 and s.doc.switches() == original
    s.timeout()
    s.view = NS()
    s.fire("Paint")
    s.fire("Wheel")
    assert s.doc.scans == 1 and s.doc.switches() == original
