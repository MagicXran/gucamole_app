import pytest

from scripts.webrtc_frame_report import summarize


def sample():
    return {
        "stats": [[i * 1000, 60 * i, 1296, 838, i, 125000 * i] for i in range(31)],
        "frames": [[t, 1296, 838, 45 if t % 100 == 0 else 30] for t in range(0, 30000, 50)],
        "rotated": True, "ended": 30000,
    }


def test_separate_changed_frames_from_decoder_and_keepalive():
    result = summarize(sample())
    assert result["min_fps"] == result["max_fps"] == result["changed_fps"] == 10
    assert result["decoded_fps"] == 60 and result["mbps"] == 1
    assert result["lost"] == 26
    assert result["p95_ms"] == result["max_gap_ms"] == 100
    assert result["recovery"] == "not_applicable" and result["recovery_ms"] is None


def test_recovery_requires_native_frame_after_last_small_frame():
    data = sample()
    data["frames"].extend([[30010, 906, 586, 80], [30070, 906, 586, 80]])
    result = summarize(data)
    assert result["recovery"] == "not_observed" and result["recovery_ms"] is None
    data["frames"].extend([[30216, 1296, 838, 900], [30400, 1296, 838, 0]])
    result = summarize(data)
    assert result["switches"] == 2 and result["recovery_ms"] == 216
    del data["ended"]
    assert summarize(data)["recovery"] == "no_release_timestamp"


def test_reject_short_or_failed_drag():
    for change in ({"rotated": False}, {"zoomed": False}, {"ended": 25000}):
        with pytest.raises(ValueError):
            summarize({**sample(), **change})


def test_frozen_video_has_no_interframe_sample():
    data = sample()
    data["frames"] = [[0, 1296, 838, 0]]
    result = summarize(data)
    assert result["changed_fps"] == 0 and result["max_gap_ms"] is None
    assert result["longest_unchanged_ms"] == 26000


def test_include_stalled_tail_in_window_and_reject_counter_reset():
    data = sample()
    data["frames"] = data["frames"][:201]
    assert summarize(data)["longest_unchanged_ms"] == 18000
    data["stats"][14][1] = 0
    with pytest.raises(ValueError, match="counters"):
        summarize(data)


def test_fractional_clock_and_dead_second_across_fixed_buckets():
    data = sample()
    data["frames"] = [
        [2000.25 + 1000 * second + (940 if second == 1 else 0) + i, 1296, 838, 45]
        for second in range(26)
        for i in range(60)
    ]
    result = summarize(data)
    assert result["min_fps"] == result["max_fps"] == 60
    assert result["below_60"] == 0 and result["sliding_min"] == 0
    assert result["max_gap_ms"] == 1881
    assert result["head_gap_ms"] == 0.25 and result["tail_gap_ms"] == 940.75


def test_p95_uses_nearest_rank_for_twenty_intervals():
    data = sample()
    data["frames"] = [[2000 + t, 1296, 838, 45] for t in [*range(0, 400, 20), 460]]
    result = summarize(data)
    assert result["p95_ms"] == 20
    assert result["max_gap_ms"] == 80


def test_single_axis_resolution_loss_is_not_native():
    data = sample()
    data["frames"].append([29999, 1296, 720, 45])
    assert summarize(data)["recovery"] == "not_observed"


def test_nonfinite_browser_clock_rejected():
    data = sample()
    data["frames"][90][0] = float("nan")
    with pytest.raises(ValueError, match="timestamps"):
        summarize(data)


def test_fractional_time_origin_keeps_all_twenty_six_seconds():
    data = sample()
    for row in data["stats"]:
        row[0] += 4768.003
    data["ended"] += 4768.003
    data["frames"] = [[7000, 1296, 838, 0]]
    assert summarize(data)["below_60"] == 26
