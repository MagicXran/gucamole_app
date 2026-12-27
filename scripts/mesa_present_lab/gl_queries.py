"""Asynchronous per-traversal counters for a disposable GL compatibility context."""
import ctypes
import os
from collections import deque


class GlCounter:
    TARGETS = {"elapsed_ns": 0x88BF, "primitives": 0x82EF}

    def __init__(self, metric):
        # RTC22F: the isolated D3D12 software process exited with c0000005
        # before its first batch in this arm. Do not repeat on a live seat.
        if (metric == "primitives" and os.environ.get("GALLIUM_DRIVER") == "d3d12"
                and os.environ.get("D3D_ALWAYS_SOFTWARE") == "1"):
            raise RuntimeError("RTC22F: pipeline statistics quarantined on software D3D12")
        self.target = self.TARGETS[metric]
        gl = self.gl = ctypes.WinDLL("opengl32.dll")
        gl.wglGetCurrentContext.restype = ctypes.c_void_p
        gl.wglGetProcAddress.argtypes = [ctypes.c_char_p]
        gl.wglGetProcAddress.restype = ctypes.c_void_p
        gl.glGetString.argtypes = [ctypes.c_uint]
        gl.glGetString.restype = ctypes.c_char_p
        gl.glGetIntegerv.argtypes = [ctypes.c_uint, ctypes.POINTER(ctypes.c_int)]
        gl.glGetIntegerv.restype = None
        gl.glGetError.restype = ctypes.c_uint
        self.context = gl.wglGetCurrentContext()
        if not self.context:
            raise RuntimeError("No current GL context")
        self.check()
        extensions = (gl.glGetString(0x1F03) or b"").split()
        self.check()
        required = (b"GL_ARB_timer_query" if metric == "elapsed_ns"
                    else b"GL_ARB_pipeline_statistics_query")
        if required not in extensions:
            raise RuntimeError("Missing " + required.decode("ascii"))
        i, u = ctypes.c_int, ctypes.c_uint
        for name, args in {
            "GenQueries": (i, ctypes.POINTER(u)), "DeleteQueries": (i, ctypes.POINTER(u)),
            "BeginQuery": (u, u), "EndQuery": (u,), "GetQueryiv": (u, u, ctypes.POINTER(i)),
            "GetQueryObjectui64v": (u, u, ctypes.POINTER(ctypes.c_uint64)),
        }.items():
            address = gl.wglGetProcAddress(("gl" + name).encode("ascii"))
            if address in (None, 0, 1, 2, 3, ctypes.c_void_p(-1).value):
                raise RuntimeError("Missing GL function " + name)
            setattr(self, name, ctypes.WINFUNCTYPE(None, *args)(address))
        if self.property(0x8864) < 32:  # GL_QUERY_COUNTER_BITS
            raise RuntimeError("Insufficient GL counter width")

    def check(self):
        error = self.gl.glGetError()
        if error:
            raise RuntimeError("GL error 0x%x" % error)

    def verify(self):
        if self.gl.wglGetCurrentContext() != self.context:
            raise RuntimeError("GL context changed")
        self.check()

    def property(self, key):
        result = ctypes.c_int()
        self.GetQueryiv(self.target, key, ctypes.byref(result))
        self.check()
        return result.value

    def begin(self):
        self.verify()
        if self.property(0x8865):  # GL_CURRENT_QUERY
            raise RuntimeError("GL counter already active")
        handle = ctypes.c_uint()
        self.GenQueries(1, ctypes.byref(handle))
        self.check()
        self.BeginQuery(self.target, handle.value)
        self.check()
        return handle

    def end(self, handle):
        self.verify()
        if self.property(0x8865) != handle.value:
            raise RuntimeError("GL counter ownership changed")
        self.EndQuery(self.target)
        self.check()

    def poll(self, handle):
        self.verify()
        binding = ctypes.c_int()
        self.gl.glGetIntegerv(0x9193, ctypes.byref(binding))  # GL_QUERY_BUFFER_BINDING
        self.check()
        if binding.value:
            raise RuntimeError("GL query buffer bound")
        value = ctypes.c_uint64()
        self.GetQueryObjectui64v(handle.value, 0x8867, ctypes.byref(value))  # AVAILABLE
        self.check()
        if not value.value:
            return None
        self.GetQueryObjectui64v(handle.value, 0x8866, ctypes.byref(value))  # RESULT
        self.check()
        self.DeleteQueries(1, ctypes.byref(handle))
        self.check()
        return value.value


class SceneQueries:
    """Use the phase probe's Paint ID. Batch drainage never resets pass numbers."""

    def __init__(self, metric, factory=GlCounter):
        if metric not in GlCounter.TARGETS:
            raise ValueError("Unknown GL metric")
        self.metric, self.factory = metric, factory
        self.driver = self.active = self.error = None
        self.waiting = deque()
        self.paint = self.traversal = self.started = 0
        self.rows = []

    def mark(self, name, paint):
        if self.error or not paint:
            return
        try:
            if name == "enter":
                self.enter(paint)
            elif name == "leave":
                if self.active is None or self.paint != paint:
                    raise RuntimeError("Unpaired GL scene tail")
                self.driver.end(self.active)
                self.waiting.append((paint, self.traversal, self.active))
                self.active = None
            else:
                raise ValueError("Unknown GL event")
        except Exception as exc:
            # Never end or delete a foreign query. The disposable context owns
            # remaining handles. A failed run must still drain the phase log.
            self.error = [paint, self.traversal, type(exc).__name__, str(exc)]

    def enter(self, paint):
        if self.active is not None or paint < self.paint:
            raise RuntimeError("Overlapping or stale GL scene")
        if self.driver is None:
            self.driver = self.factory(self.metric)
        if paint != self.paint:
            self.paint, self.traversal = paint, 0
            while self.waiting and self.waiting[0][0] + 2 <= paint:
                previous, index, handle = self.waiting[0]
                value = self.driver.poll(handle)
                if value is None:
                    break
                self.waiting.popleft()
                self.rows.append([previous, index, value, paint])
        if len(self.waiting) >= 16:
            raise RuntimeError("GL query backlog")
        self.traversal += 1
        self.active = self.driver.begin()
        self.started += 1

    def drain(self):
        rows, self.rows = self.rows, []
        return dict(metric=self.metric, rows=rows, error=self.error, started=self.started,
                    pending=len(self.waiting) + int(self.active is not None))
