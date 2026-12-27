"""Exercise the standalone FreeCAD macro without importing its GUI on CI."""
import ast
import ctypes
from pathlib import Path

import pytest


def statistics_class():
    path = Path(__file__).resolve().parents[1] / 'scripts' / 'webrtc_cpu_benchmark.FCMacro'
    module = ast.parse(path.read_text(encoding='utf-8'))
    module.body = [n for n in module.body if isinstance(n, ast.ClassDef) and n.name == 'SceneStatistics']
    scope = {'ctypes': ctypes}
    exec(compile(module, str(path), 'exec'), scope)
    return scope['SceneStatistics']


class FakeGL:
    def __init__(self):
        self.context = 1
        self.active = {}
        self.deleted = []
        self.buffer = 0
        self.failure = None
        self.error = 0

    def wglGetCurrentContext(self):
        return self.context

    def glGetError(self):
        result, self.error = self.error, 0
        return result

    def glGetIntegerv(self, key, ptr):
        if key == 0x0BA2:
            ptr[:] = [0, 0, 1654, 846]
        else:
            assert key == 0x9193
            ptr._obj.value = self.buffer

    def GenQueries(self, count, ids):
        ids[:] = range(10, 10 + count)

    def BeginQuery(self, target, handle):
        assert target not in self.active
        if self.failure == handle:
            self.error = 0x502
        else:
            self.active[target] = handle

    def EndQuery(self, target):
        self.active.pop(target)

    def DeleteQueries(self, count, ids):
        assert count == len(ids)
        self.deleted.append(list(ids))

    def GetQueryiv(self, target, key, ptr):
        assert key == 0x8865
        ptr._obj.value = self.active.get(target, 0)

    def GetQueryObjectui64v(self, handle, key, ptr):
        assert not self.buffer and key == 0x8866 and not self.active
        ptr._obj.value = 2**32 + handle


@pytest.fixture
def probe():
    gl = FakeGL()
    p = statistics_class()(gl)
    p.context = gl.context
    for name in ('GenQueries', 'GetQueryiv', 'BeginQuery', 'EndQuery',
                 'DeleteQueries', 'GetQueryObjectui64v'):
        setattr(p, name, getattr(gl, name))
    return p


def test_bounded_and_paired(probe):
    for frame in range(20):
        for _ in range(2):
            probe.begin(frame)
            probe.end(frame)
    rows = probe.report(list(range(20)))
    assert [r['id'] for r in rows] == list(range(5, 13))
    assert rows[0]['vs'] == 2**32 + 12 and rows[-1]['angle_deg'] == 121
    assert len(probe.gl.deleted) == 8
    for ids in (list(range(6, 13)), list(range(5, 13)) + [6]):
        with pytest.raises(RuntimeError, match='Unpaired'):
            probe.report(ids)
    rows[4]['viewport'][2] -= 1
    with pytest.raises(RuntimeError, match='resized'):
        probe.report(list(range(20)))


def test_conflict_and_partial_start(probe):
    target = probe.targets['vs']
    probe.gl.active[target] = 42
    with pytest.raises(RuntimeError, match='already in use'):
        probe.begin(5)
    assert probe.gl.active == {target: 42} and not probe.gl.deleted
    probe.gl.active.clear()
    probe.gl.failure = 12
    with pytest.raises(RuntimeError, match='0x502'):
        probe.begin(5)
    assert not probe.gl.active and len(probe.gl.deleted) == 1


def test_missing_tail_and_wrong_context(probe):
    probe.begin(5)
    with pytest.raises(RuntimeError, match='Missing scene tail'):
        probe.begin(6)
    probe.gl.context = 2
    with pytest.raises(RuntimeError, match='context'):
        probe.end(5)
    assert not probe.gl.deleted and len(probe.gl.active) == 6
    with pytest.raises(RuntimeError, match='Incomplete'):
        probe.report([5])


def test_replaced_query_is_not_ended(probe):
    probe.begin(5)
    probe.gl.active[probe.targets['vs']] = 99
    with pytest.raises(RuntimeError, match='ownership'):
        probe.end(5)
    assert probe.gl.active == {probe.targets['vs']: 99}
    assert 99 not in probe.gl.deleted[0] and not probe.rows


def test_timed_scene_is_opt_in_and_preserves_64_bits(probe):
    probe.__init__(probe.gl, timed=True)
    probe.context = probe.gl.context
    for i in range(5, 37):
        probe.begin(i)
        probe.end(i)
    rows = probe.report(list(range(5, 37)))
    assert rows[-1]['elapsed_ns'] == 2**32 + 17 and rows[-1]['samples'] == 2**32 + 16
    assert rows[-1]['angle_deg'] == 385
    assert len(probe.gl.deleted) == 32 and not probe.gl.active
    normal = type(probe)(probe.gl)
    assert len(normal.targets) == 6 and normal.count == 8


def test_timer_extension_and_ownership(probe):
    probe.__init__(probe.gl, timed=True)
    probe.gl.glGetString = lambda key: b'GL_ARB_pipeline_statistics_query GL_ARB_timer_query_extra'
    with pytest.raises(RuntimeError, match='No GL_ARB_timer_query'):
        probe.begin(5)
    probe.context = probe.gl.context
    probe.gl.active[0x88BF] = 93
    with pytest.raises(RuntimeError, match='already in use'):
        probe.begin(5)
    assert probe.gl.active == {0x88BF: 93} and not probe.gl.deleted
    probe.gl.active.clear()
    probe.gl.failure = 17
    with pytest.raises(RuntimeError, match='0x502'):
        probe.begin(5)
    assert not probe.gl.active and probe.gl.deleted == [list(range(10, 18))]


@pytest.mark.parametrize('frame,buffer', [(6, 0), (5, 1)])
def test_bad_readback_cleans_up_without_recording(probe, frame, buffer):
    probe.begin(5)
    probe.gl.buffer = buffer
    with pytest.raises(RuntimeError, match='frame changed|buffer bound'):
        probe.end(frame)
    assert not probe.gl.active and not probe.rows and len(probe.gl.deleted) == 1


def test_extension_required(probe):
    probe.context = None
    probe.gl.glGetString = lambda key: b'GL_ARB_pipeline_statistics_query_extra'
    with pytest.raises(RuntimeError, match='No GL_ARB'):
        probe.begin(5)
    assert not probe.gl.active

@pytest.mark.parametrize('address', [0, 1, 2, 3, ctypes.c_void_p(-1).value, 42])
def test_invalid_gl_api_or_short_counter(probe, monkeypatch, address):
    probe.context = None
    probe.gl.glGetString = lambda key: b'GL_ARB_pipeline_statistics_query'
    probe.gl.wglGetProcAddress = lambda key: address
    monkeypatch.setattr(ctypes, 'WINFUNCTYPE', lambda *args: lambda ptr: None, raising=False)
    probe.query = lambda target, key: 16
    reason = 'counter width' if address == 42 else 'entry point'
    with pytest.raises(RuntimeError, match=reason):
        probe.begin(5)
    assert not probe.gl.active
