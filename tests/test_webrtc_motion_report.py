import pytest

from scripts.webrtc_motion_report import motion, rgb, swaps


def test_frozen_second_between_two_full_buckets():
    result = motion(list(range(60)) + list(range(1940, 2000)), 2000)
    assert result["fixed_min"] == 60 and result["below_60"] == 0
    assert result["sliding_min"] == 0
    assert result["stalled"] and result["tail_gap_ms"] == 1
    assert result["longest_pause_ms"] == 1881


def test_half_open_window_includes_matching_arrival_after_left_edge():
    assert motion([0, 0, 1000, 1000, 2000, 2000], 3000)["sliding_min"] == 2
    assert motion([0, 500], 1500)["sliding_min"] == 1
    assert motion([0, 500], 1501)["sliding_min"] == 0


def test_canvas_kept_alive_after_an_interrupted_stream_is_not_success():
    result = rgb({"valid": True, "start": 0, "end": 25000, "frames": [
        [15, 1, 0, 0, 0, "visible"], [100, 2, 99, 0, 0, "visible"],
        [24999, 3, 0, 0, 0, "visible"]]})
    assert result["stalled"] and result["tail_gap_ms"] == 24900
    assert not motion([0, 1000], 2000)["stalled"]


def test_missing_and_duplicate_swaps_are_not_new_rotations():
    data = {"frame_ids": [0, 1, 1, 5, 6], "swaps_ms": [1, 5, 8, 35, 1000]}
    result = swaps(data, 1, 1.02)
    assert result["count"] == 2 and result["gap_p95_ms"] == 30
    assert result["longest_pause_ms"] == 965
    with pytest.raises(ValueError):
        swaps(data, 2, 1.02)
    with pytest.raises(ValueError):
        swaps({**data, "swaps_ms": [0]}, 1, 1.02)
    with pytest.raises(ValueError):
        swaps({**data, "frame_ids": [0, 2, 1, 2, 3]}, 1, 1.02)


def test_canvas_uses_changed_pixels_not_submission_count_or_marker():
    data = {"start": 5, "end": 2005, "frames": [
        [5, 1, 30, 1, 0, "visible"], [100, 2, 31, 2, 0, "visible"],
        [2005, 3, 55, 3, 0, "visible"]]}
    assert rgb(data)["rate"] == 0.5
    data["frames"][1][-1] = "hidden"
    with pytest.raises(ValueError):
        rgb(data)


def test_no_changes_and_invalid_times():
    result = motion([], 1000)
    assert result["stalled"] and result["tail_gap_ms"] == 1000
    assert result["gap_p95_ms"] is None and result["longest_pause_ms"] == 1000
    for times in ([1, 0], [-1], [1000], [float("nan")]):
        with pytest.raises(ValueError):
            motion(times, 1000)
