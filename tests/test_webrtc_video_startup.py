from scripts.webrtc_lab_report import browser


def trace():
    connected = dict(rtc="connected", dtls="connected", focused=True)
    return dict(
        start=1000, end=4500, moves=72, flow={}, long=[],
        before=dict(connected, t=995, framesDecoded=4, framesRendered=4),
        after=dict(connected, t=4510, framesDecoded=80),
        net=[dict(connected, t=2900, framesDecoded=67, framesRendered=4),
             dict(connected, t=3180, completed=3210, framesDecoded=79)],
        inputs=[[1004, 1, 0, 11], [1005, 2, 0, 1]],
        frames=[[3200, 5, 15, 10, .1, True, 900, 3205, 3170],
                [3250, 6, 200, 10.05, .1, True, 5400, 3257, 3220]])


def test_first_callback_does_not_stand_for_first_change_or_first_receive():
    result = browser(trace())
    first = result["video_startup"]
    assert first["button_down_ms"] == 5
    assert first["callback_ms"] == 2200
    assert first["receive_ms"] == 2170 and first["receive_to_callback_ms"] == 30
    assert first["first_sample_over_threshold_ms"] == 2250
    assert first["last_poll"] == dict(requested_ms=1900, completed_ms=None,
                                      delta=dict(framesDecoded=63, framesRendered=0))
    assert "keyframe_requests_ms" not in first and "rtp_gap_ms" not in first
    assert result["callback_cadence"]["fixed_min"] == 0
    assert result["callback_cadence"]["head_gap_ms"] == 2200
    assert result["head_gap_ms"] == 2250


def test_measure_idle_gap_with_rtp_wrap_and_keep_only_pre_callback_controls():
    data = trace()
    data.update(lastIdle=dict(callback=800, presented=2, rtp=(1 << 32) - 900),
                firstActive=dict(callback=3200, presented=5, rtp=900, presentation=3195),
                events=[[900, "request_keyframe"], [1700, "request_keyframe"],
                        [2300, "rtc"], [3210, "request_keyframe"]])
    data["net"][0].update(completed=2904)
    first = browser(data)["video_startup"]
    assert first["last_poll"]["completed_ms"] == 1904
    assert first["idle_to_start_ms"] == 200 and first["missed_callbacks_since_idle"] == 2
    assert first["presentation_ms"] == 2195 and first["rtp_gap_ms"] == 20
    assert first["keyframe_requests_ms"] == [700]


def test_missing_timestamps_and_rgb_have_no_invented_video_metrics():
    data = trace()
    data.update(net=[], inputs=[], frames=[[1010, 5, 0, None, .1, True]])
    first = browser(data)["video_startup"]
    assert first == dict(callback_ms=10, presented=5, first_sample_over_threshold_ms=None)
    result = browser(dict(data, rgbCount=5))
    assert "video_startup" not in result and "callback_cadence" not in result


def test_counter_gap_includes_post_callback_stall_not_late_or_incomplete_polls():
    data = trace()
    data["before"]["videoTotal"] = 3
    data["net"] = [dict(data["before"], t=t, completed=end, framesDecoded=n, videoTotal=v)
                   for t, end, n, v in [(1100, 1102, 5, 4), (3300, 3305, 71, 5),
                                         (3600, 3601, 88, 87), (3990, 4000, 180, 88)]]
    data["net"].append(dict(data["before"], t=3800, framesDecoded=200))
    first = browser(data)["video_startup"]
    assert first["peak_counter_gap_first_3s"] == dict(
        completed_ms=2305, polls=3, decoded_delta=67, video_delta=2)
