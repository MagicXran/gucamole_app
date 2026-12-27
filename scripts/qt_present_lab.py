"""Server-side PySide6/Mesa experiment for a disposable, single-window session.

Keep a PresentLab(main_window, gl_widget) alive in the application. Give only
that process and its --target-pid Agent (feature present-lab) the same random
32-hex PORTAL_PRESENT_LAB. No desktop or window scraping. GL_BACK after swap
is driver-dependent: verify the marker lag before using this on another stack.
"""
import ctypes as c
import mmap
import os
import re
import struct

from PySide6.QtCore import QTimer
from PySide6.QtGui import QOpenGLContext

W, H = 1920, 1080
SIZE = W * H * 4
HEADER = 64
K = c.WinDLL("kernel32", use_last_error=True)
K.CreateMutexW.argtypes = [c.c_void_p, c.c_int, c.c_wchar_p]
K.CreateMutexW.restype = c.c_void_p
K.CreateEventW.argtypes = [c.c_void_p, c.c_int, c.c_int, c.c_wchar_p]
K.CreateEventW.restype = c.c_void_p
K.SetEvent.argtypes = [c.c_void_p]
K.WaitForSingleObject.argtypes = [c.c_void_p, c.c_uint]
K.ReleaseMutex.argtypes = K.CloseHandle.argtypes = [c.c_void_p]
K.GetTickCount64.restype = c.c_ulonglong


class PresentLab:
    def __init__(self, window, widget):
        tag = os.environ["PORTAL_PRESENT_LAB"]
        if not re.fullmatch("[0-9a-f]{32}", tag) or widget.window() != window:
            raise ValueError("Invalid test scope")
        name = "Local\\PortalPresent-" + tag
        self.window = window
        self.hwnd = int(window.winId())
        self.gl = c.WinDLL("opengl32.dll")
        self.slot = self.sequence = 0
        self.tail_requested = False
        self.ready = None
        self.lock = K.CreateMutexW(None, False, name + "-lock")
        if not self.lock:
            raise c.WinError(c.get_last_error())
        if c.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            K.CloseHandle(self.lock)
            raise RuntimeError("Present lab ID already in use")
        try:
            self.ready = K.CreateEventW(None, False, False, name + "-ready")
            if not self.ready or c.get_last_error() == 183:
                raise RuntimeError("Cannot reserve a unique frame event")
            self.mem = mmap.mmap(-1, HEADER + 2 * SIZE, tagname=name)
        except Exception:
            if self.ready:
                K.CloseHandle(self.ready)
            K.CloseHandle(self.lock)
            raise
        self.tail = QTimer(window)
        self.tail.setSingleShot(True)
        self.tail.timeout.connect(self.flush_tail)
        self.pulse = QTimer(window)
        self.pulse.timeout.connect(self.heartbeat)
        self.pulse.start(350)
        widget.frameSwapped.connect(self.publish)
        window.destroyed.connect(self.close)

    def close(self, *_):
        if self.lock:
            K.CloseHandle(self.ready)
            K.CloseHandle(self.lock)
            self.lock = None
            self.mem.close()

    def flush_tail(self):
        # This Mesa swap chain returns the previous buffer. Ask Qt for one
        # final composition after motion, never a periodic animation.
        self.tail_requested = True
        self.window.update()

    def heartbeat(self):
        if self.lock and self.sequence and self.window.isVisible() and not self.window.isMinimized():
            self.commit(self.slot, self.sequence)

    def commit(self, slot, sequence):
        result = K.WaitForSingleObject(self.lock, 0)
        if result == 258:  # A copy is in flight. Drop, never block the GUI.
            return False
        if result != 0:
            if result == 128:
                K.ReleaseMutex(self.lock)
            raise RuntimeError("Lost present mutex")
        try:
            struct.pack_into("<8sIIIIQQQ", self.mem, 0, b"PRESENT1", os.getpid(),
                             W, H, slot, self.hwnd, sequence, K.GetTickCount64())
            self.slot, self.sequence = slot, sequence
            return True
        finally:
            K.ReleaseMutex(self.lock)

    def publish(self):
        if not self.lock:
            return
        try:
            context = QOpenGLContext.currentContext()
            window = self.window.windowHandle()
            if not window or (window.width(), window.height(), window.devicePixelRatio()) != (W, H, 1):
                self.pulse.stop()
                return
            if not context or context.surface() != window or int(window.winId()) != self.hwnd:
                raise RuntimeError("Unexpected window surface")
            gl = self.gl
            state = (c.c_int * 4)()
            gl.glGetIntegerv(0x0BA2, state)  # viewport in physical pixels
            if tuple(state) != (0, 0, W, H):
                raise RuntimeError("Wrong present viewport")
            # Only a default framebuffer, GL_BACK and tight CPU packing. Do
            # not modify application GL state or read into a bound pack buffer.
            for prop, value in ((0x8CAA, 0), (0x0C02, 0x405), (0x88ED, 0),
                                (0x0D02, 0), (0x0D03, 0), (0x0D04, 0)):
                gl.glGetIntegerv(prop, state)
                if state[0] != value:
                    raise RuntimeError(f"Unexpected GL state {prop:#x}")
            target = 1 - self.slot
            dst = (c.c_ubyte * SIZE).from_buffer(self.mem, HEADER + target * SIZE)
            gl.glReadPixels(0, 0, W, H, 0x80E1, 0x1401, dst)  # BGRA, unsigned byte
            del dst
            if gl.glGetError():
                raise RuntimeError("GL window read failed")
            published = self.commit(target, self.sequence + 1)
            if published:
                if not K.SetEvent(self.ready):
                    raise RuntimeError("Frame notification failed")
                if not self.pulse.isActive():
                    self.pulse.start()
            if not self.tail_requested or not published:
                self.tail.start(32)
            self.tail_requested = False
        except Exception:
            self.pulse.stop()
            self.tail.stop()
            self.close()
            raise
