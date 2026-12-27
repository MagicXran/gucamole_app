"""Opt-in diagnostic for a disposable PRESENT2 session. No motion or GL barrier."""
import json
import os
import time
from collections import deque

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QApplication


def attach_probe(window, widget, view, publisher, destination, scene=False, queries=None, cpu=False,
                 readback=False):
    """Record GUI counters and actual reader commits separately."""
    if publisher.layout != "PRESENT2" or widget.window() != window:
        raise ValueError("Expected a scoped PRESENT2 surface")
    if queries is not None and not scene:
        raise ValueError("GL queries require scene markers")
    events = deque()
    clock = time.perf_counter_ns
    paint = 0

    if readback:
        # This is the single existing reader. Do not fetch a second image,
        # change its lifetime, or issue any extra graphics calls.
        reads = deque()
        take = publisher.take

        def timed_take(*args):
            start = clock()
            sequence = take(*args)
            end = clock()
            if sequence > 0:
                reads.append((sequence, start, end))
            return sequence

        publisher.take = timed_take

    def gui(name, edge=False):
        counts = ()
        event = (name, clock(), paint)
        timing = (time.thread_time_ns(), time.process_time_ns()) if cpu else ()
        if edge:
            counts = tuple(publisher.hit(i) for i in (0, 3, 4, 5, 6, 9, 10))
        events.append(event + counts + timing)

    class Events(QObject):
        def eventFilter(self, obj, event):
            nonlocal paint
            if event.type() == QEvent.Type.Paint:
                paint += 1
                gui("paint")
            return False

    original = publisher.commit

    def commit(slot, sequence):
        previous = publisher.sequence
        ok = original(slot, sequence)
        if ok and sequence != previous:
            events.append(("commit", clock(), sequence))
        return ok

    publisher.commit = commit
    window._phase_events = Events(window)
    widget.installEventFilter(window._phase_events)
    widget.aboutToCompose.connect(lambda: gui("compose", edge=True))
    widget.frameSwapped.connect(lambda: gui("swap", edge=True))
    if scene:
        from pivy import coin

        def marker(name):
            def record(*args):
                action = next((a for a in args if hasattr(a, "getTypeId")), None)
                if action is not None and str(action.getTypeId().getName()) == "SoBoxSelectionRenderAction":
                    gui(name)
                    if queries is not None:
                        queries.mark(name, paint)
            node = coin.SoCallback()
            node.setCallback(record)
            return node, record

        # Only route the known lab binding warning to the trace. Never close
        # a notification window or relax the Agent's single-window guard.
        import warnings
        with warnings.catch_warnings():
            show = warnings.showwarning

            def binding_warning(message, category, filename, lineno, file=None, line=None):
                if (category is DeprecationWarning
                        and str(message) == "builtin type SwigPyObject has no __module__ attribute"):
                    events.append(("swig_warning", clock(), paint))
                else:
                    show(message, category, filename, lineno, file, line)

            warnings.showwarning = binding_warning
            head, tail = marker("enter"), marker("leave")
            window._phase_callbacks = head, tail
            view.getSceneGraph().insertChild(head[0], 0)
            view.getSceneGraph().addChild(tail[0])

    def drain():
        batch = [events.popleft() for _ in range(len(events))]
        visible = [w.metaObject().className() for w in QApplication.topLevelWidgets()
                   if w.isVisible()]
        row = dict(pid=os.getpid(), wall=time.time_ns(), mono=clock(),
                   published=publisher.sequence, visible=visible, events=batch)
        if cpu:
            row["cpu_ns"] = ["gui", "process"]
        if readback:
            row["read_ns"] = [reads.popleft() for _ in range(len(reads))]
        if queries is not None:
            row["gl"] = queries.drain()
        with destination.open("a", encoding="utf-8") as output:
            print(json.dumps(row, separators=(",", ":")), file=output)

    timer = QTimer(window)
    timer.timeout.connect(drain)
    timer.start(1000)
    window._phase_timer = timer
