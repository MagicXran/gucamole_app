import json
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.webrtc_lab_report import delivery, phases


MS = 1_000_000


def test_credit_demand_uses_submission_and_service_not_just_receipt():
    data = dict(start=0, end=1000, net=[], protocol="portal-mask-br-v2", flow={
        "9": dict(header=18, worker=30, size=50000, bytes=50000, chunks=[[29, 50000]])})
    log = ["PDE-WRITE 9 50000 1 2 3000 4 100", "PDE-CREDIT 9 0 3 50008",
           "PDE-RECEIPT 9 30000", "PDE-FEEDBACK 9 49000 1000"]
    budget = delivery(data, log)["credit_budget"]
    assert budget["mean_ms"] == 50
    assert budget["mean_inflight_at_60"] == 3
    assert budget["payload_mbps_at_60"] == 24
    assert delivery(data, log[:-1])["credit_budget"] is None
    with pytest.raises(ValueError, match="precedes"):
        delivery(data, log[:-1] + ["PDE-FEEDBACK 9 25000 5000"])


def cycle(paint, start, seq):
    names = ("paint", "enter", "leave", "enter", "leave", "compose", "swap")
    rows = [[name, (start + offset) * MS, paint]
            for name, offset in zip(names, (0, 3, 4, 5, 6, 15, 19))]
    rows[-2].extend([seq - 1, seq - 1, 0, (seq - 1) * 4 * MS, 0, 0, 0])
    rows[-1].extend([seq, seq, 0, seq * 4 * MS, 0, 0, 0])
    return rows


def test_next_paint_and_overlapping_publication_are_not_serial_costs():
    rows = [dict(pid=7, events=cycle(1, 0, 8), read_ns=[]),
            dict(pid=7, events=cycle(2, 20, 9) + [["commit", 24 * MS, 8]],
                 read_ns=[[8, 20 * MS, 23 * MS]]),
            dict(pid=7, events=[["commit", 43 * MS, 9]], read_ns=[])]
    report = phases(rows)["two_pass_cadence"]
    assert report["pairs"] == report["matched_reads"] == report["commit_after_next_enter"] == 1
    means = {key: v["mean"] for key, v in report["ms"].items()}
    assert means == dict(paint_period=20, pre=3, scene=3, post=9, compose_swap=4,
                         swap_next_paint=1, wait=4, period_less_wait=16,
                         publication_period=19, commit_minus_next_enter=1,
                         compose_read_start=5, take=3, take_end_commit=1)
    assert report["over_budget"] == dict(paint_period=1, period_less_wait=0, post=0,
                                         publication_period=1)
    rows[1]["read_ns"][0][2] = 25 * MS
    with pytest.raises(ValueError, match="readback"):
        phases(rows)


def test_no_bridging_across_bad_swaps_missing_ids_or_lost_publications():
    rows = cycle(1, 0, 8) + [["swap", 20 * MS, 1]] + cycle(2, 21, 9)
    rows += cycle(4, 42, 10) + cycle(5, 63, 15) + cycle(6, 84, 16)
    rows += [["commit", 102 * MS, 16]]
    report = phases([dict(pid=7, events=rows)])["two_pass_cadence"]
    assert report["pairs"] == 1
    assert "publication_period" not in report["ms"]
    assert report["ms"]["paint_period"]["mean"] == 21


def test_readback_probe_observes_existing_take_once_without_copy(monkeypatch, tmp_path):
    callbacks = []
    signal = SimpleNamespace(connect=callbacks.append)
    timer = SimpleNamespace(timeout=signal, start=lambda _: None)
    qt = SimpleNamespace(QObject=type("QObject", (), {"__init__": lambda self, parent: None}),
                         QTimer=lambda _: timer, QEvent=object)
    monkeypatch.setitem(sys.modules, "PySide6.QtCore", qt)
    monkeypatch.setitem(sys.modules, "PySide6.QtWidgets", SimpleNamespace(
        QApplication=SimpleNamespace(topLevelWidgets=lambda: [])))
    probe = Path(__file__).resolve().parents[1] / "scripts/mesa_present_lab/phase_probe.py"
    attach = runpy.run_path(str(probe))["attach_probe"]
    window = SimpleNamespace()
    widget = SimpleNamespace(window=lambda: window, installEventFilter=lambda _: None,
                             aboutToCompose=signal, frameSwapped=signal)
    calls = []

    def take(*args):
        calls.append(args)
        return len(calls) - 1

    publisher = SimpleNamespace(layout="PRESENT2", take=take, sequence=0, commit=lambda *_: True)
    output = tmp_path / "trace.jsonl"
    attach(window, widget, None, publisher, output, readback=True)
    buffer = object()
    assert publisher.take(1, buffer) == 0
    assert publisher.take(2, buffer) == 1
    assert calls == [(1, buffer), (2, buffer)]
    callbacks[-1]()
    callbacks[-1]()
    first, second = map(json.loads, output.read_text(encoding="utf8").splitlines())
    [(seq, start, end)] = first["read_ns"]
    assert seq == 1 and 0 < start <= end
    assert second["read_ns"] == []
