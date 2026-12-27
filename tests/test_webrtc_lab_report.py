import pytest

from scripts.webrtc_lab_report import browser, delivery, phases


def batch(events):
    return [{"pid": 12, "events": events}]


def row(kind, timestamp, paint, counter=0):
    return [kind, timestamp, paint, counter, counter, 0, 0, 0, 0, 0]


def test_native_peak_uses_half_open_sliding_second_across_batches():
    rows = batch([["commit", 900_000_000, 1], ["paint", 0, 1]])
    rows += batch([["commit", 1_900_000_000, 3], ["commit", 1_100_000_000, 2],
                   ["paint", 1_000_000_000, 2]])
    assert phases(rows)["peak_events_per_second"] == {"paint": 1, "swap": 0, "commit": 2}


def test_cpu_aggregates_only_paired_intervals_across_drains():
    events = [["paint", 0, 1, 0, 0], ["enter", 2_000_000, 1, 0, 0],
              ["leave", 3_000_000, 1, 0, 0],
              row("compose", 9_000_000, 1) + [1_000_000, 18_000_000],
              row("swap", 10_000_000, 1, 1) + [1_000_000, 19_000_000]]
    rows = batch(events[:2]) + batch(events[2:])
    for part in rows:
        part["cpu_ns"] = ["gui", "process"]
    cpu = phases(rows)["cpu_mean_ms"]
    assert cpu["post_scene"] == dict(n=1, wall=6, gui=1, process=18)
    assert cpu["paint_swap"] == dict(n=1, wall=10, gui=1, process=19)
    events[-1][-1] = 0
    with pytest.raises(ValueError, match="Nonmonotonic"):
        phases(rows)
    events[-1].pop()
    with pytest.raises(ValueError, match="Missing CPU"):
        phases(rows)
    del rows[0]["cpu_ns"]
    with pytest.raises(ValueError, match="Inconsistent"):
        phases(rows)


def test_two_scene_passes_are_matched_and_outer_interval_is_used():
    rows = [row("paint", 0, 1), row("enter", 2_000_000, 1),
            row("leave", 3_000_000, 1), row("enter", 3_500_000, 1),
            row("leave", 4_000_000, 1), row("compose", 5_000_000, 1),
            row("swap", 6_000_000, 1, 1)]
    result = phases(batch(rows))
    assert result["unmatched_swaps"] == 0
    assert result["scene_passes"] == {2: 1}
    assert result["ms"]["pre_scene"]["p50"] == 2
    assert result["ms"]["scene"]["p50"] == 2
    assert result["ms"]["post_scene"]["p50"] == 1
    assert result["ms"]["paint_swap"]["p50"] == 6
    assert result["over_60hz_budget"]["post_scene"] == {"n": 1, "over": 0}
    rows[-2][1], rows[-1][1] = 21_000_000, 22_000_000
    assert phases(batch(rows))["over_60hz_budget"]["post_scene"] == {"n": 1, "over": 1}


@pytest.mark.parametrize("mode", ["main", "worker", "count"])
def test_browser_count_and_incomplete_samples_cannot_claim_motion(mode):
    connected = dict(focused=True, rtc="connected", dtls="connected")
    sample = None if mode == "count" else 60
    trace = dict(start=1, end=1001, moves=72, before=connected, after=connected,
                 net=[], flow={}, long=[], videoProbe=mode, sampleStatus="complete", frames=[
                     [2, 3, sample, .1, .3, True, 0, 0, 0, 4, 5],
                     [995, 5, sample, .2, .2, True, 0, 0, 0, 8, 10]])
    result = browser(trace)
    assert result["sample_status"] == ("count" if mode == "count" else "complete")
    assert result["callbacks_per_s"] == 2 and result["presented_gaps"] == 1
    assert not result["complete_sampling"]
    with pytest.raises(ValueError, match="presentation"):
        browser(dict(trace, frames=trace["frames"] * 2))
    with pytest.raises(ValueError, match="counter"):
        browser(dict(trace, pendingSamples=-1))
    if mode == "count":
        assert "rate" not in result and result["metric"] == "callbacks_only"
        trace["frames"][0][2] = 32
        with pytest.raises(ValueError):
            browser(trace)
    else:
        assert result["rate"] == 2 and result["metric"] == "sampled_changes"
        if mode == "worker":
            assert result["sample_roundtrip_ms"]["p95"] == 10
            for status in ("running", "skipped", "error", "timeout"):
                report = browser(dict(trace, sampleStatus=status))
                assert report["sample_status"] == status and "rate" not in report
            assert browser(dict(trace, probeError="worker"))["sample_status"] == "error"
            assert browser(dict(trace, pendingSamples=1))["sample_status"] == "timeout"
            assert browser(dict(trace, skippedSamples=1))["sample_status"] == "skipped"
            assert "rate" not in browser({k: v for k, v in trace.items() if k != "sampleStatus"})
            with pytest.raises(ValueError, match="worker timing"):
                browser(dict(trace, frames=[trace["frames"][0][:9]]))
        assert "rate" not in browser(dict(trace, pendingSamples=1))
        assert "rate" not in browser(dict(trace, skippedSamples=1))
        trace["frames"][0][2] = None
        assert "rate" not in browser(trace)


def test_nested_or_wrong_paint_never_becomes_a_valid_pair():
    invalid = [row("paint", 0, 1), row("enter", 1, 1), row("enter", 2, 1),
               row("leave", 3, 1), row("leave", 4, 1), row("compose", 5, 1),
               row("swap", 6, 1, 1)]
    result = phases(batch(invalid))
    assert result["unmatched_swaps"] == 1
    assert result["ms"]["paint_compose"]["n"] == 0
    invalid[1:5] = [row("enter", 1, 2), row("leave", 2, 2)]
    assert phases(batch(invalid))["unmatched_swaps"] == 1


def sample():
    first = dict(header=0, worker=3, submitted=8, base=0, size=9, bytes=9, chunks=[[3, 9]])
    second = dict(header=10, worker=122, base=1, size=10, bytes=10, chunks=[[11, 2], [121, 5], [122, 3]])
    return dict(start=5, end=105, flow={"1": first, "7": second}, protocol="portal-mask-br-v3",
                net=[{"t": 8, "rtt": .024}, {"t": 99}, {"t": 105, "rtt": .7}])


def test_delivery_pairs_nonconsecutive_ids_and_clips_busy_time_only():
    report = delivery(sample(), ["1000 PDE-WRITE 7 10 1 2 3000 4 100", "PDE-CREDIT 7 0 2 10",
                                 "PDE-FEEDBACK 7 40000 888", "PDE-RECEIPT 7 39000"])
    assert report["headers"] == 1 and not report["missing_sender"]
    assert report["base_ack_to_header_ms"]["p50"] == 2
    assert report["assembly_fraction"] == .95 and report["assembly_ms"]["p50"] == 112
    assert report["over_100ms_by_largest_gap"] == {"middle": 1}
    assert report["largest_fragment_gap_ms"]["maximum"] == 110
    assert report["ice_rtt_ms"]["p50"] == 24 and report["missing_rtt"] == 1
    assert report["receipt_ms"]["p50"] == 39 and report["encode_ms"]["p95"] == 3
    assert report["pending"] == {2: 1}


def test_delivery_retains_truncated_and_missing_feedback():
    data = sample()
    data["partial"] = {"header": 123, "size": 3, "bytes": 12}
    data["flow"]["7"]["chunks"] = [[122, 10]]
    report = delivery(data, ["PDE-WRITE 6 10 1 2 3000 4 100"])
    assert report["partial"] and report["missing_sender"]["PDE-WRITE"] == 1
    assert report["over_100ms_by_largest_gap"] == {"single": 1}


@pytest.mark.parametrize("case", ["reference", "clock", "duplicate", "length", "sender", "malformed"])
def test_delivery_rejects_ambiguous_or_contradictory_measurements(case):
    data, lines = sample(), ["PDE-WRITE 7 10 1 2 3000 4 100"]
    if case == "reference":
        data["flow"]["1"]["submitted"] = 11
    elif case == "clock":
        data["flow"]["7"]["chunks"][0][0] = 9
    elif case == "duplicate":
        lines *= 2
    elif case == "length":
        data["flow"]["7"]["chunks"].pop()
    elif case == "sender":
        lines = ["PDE-WRITE 7 11 1 2 3000 4 100"]
    else:
        lines.append("PDE-RECEIPT 7")
    with pytest.raises(ValueError):
        delivery(data, lines)


def test_overlapping_dual_lanes_do_not_assume_serial_delivery_or_packet_loss():
    data = dict(protocol="portal-mask-br-v3-dual", motionLane={"messages": 3}, flow={
        "2": dict(id=2, header=1, worker=10, submitted=11, base=0, bytes=100),
        "8": dict(id=8, header=12, worker=30, received=31, base=2, bytes=200),
        "10": dict(id=10, header=20, worker=25, transient=True, base=2, bytes=20),
        "12": dict(id=12, header=32, worker=40, transient=True, base=8, bytes=30)})
    logs = ["PDE-MOTION 2 1 100 1500 500", "PDE-MOTION-DROP 4 backlog", "PDE-MOTION 6 0 15 800 105",
            "PDE-MOTION 8 1 200 2500 600", "PDE-MOTION 10 0 20 750 115", "PDE-MOTION 12 0 30 770 110"]
    report = delivery(data, logs)
    assert report["motion"]["not_queued"] == 1 and report["backlog_drops"] == 1
    assert report["anchor"]["encode_ms"]["p95"] == 2.5
    assert report["base_age_ms"]["maximum"] == 9
    connected = dict(focused=True, rtc="connected", dtls="connected")
    dual = browser(dict(data, start=0, end=1000, before=connected, after=connected, moves=72,
                        net=[], long=[], rgbCount=1, frames=[[25, 1, 55, 0, .1, True]]))["dual"]
    assert dual["anchor_assembly_ms"]["maximum"] == 18
    assert dual["anchor_bytes"]["maximum"] == 200
    assert dual["assembly_ms"]["maximum"] == 8
    with pytest.raises(ValueError):
        delivery(data, logs + [logs[0]])
    data["flow"]["12"]["base"] = 10
    with pytest.raises(ValueError, match="Unconfirmed"):
        delivery(data, logs)
