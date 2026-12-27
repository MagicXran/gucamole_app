import base64

import pytest

from scripts.mesa_present_lab.check_inputs import (
    audit_events, changed_pixels, check_action, check_frames, check_readbacks, clock_bounds, input_plan, match_result,
)


def grid(start, stop, red=220, blue=75):
    pixels = bytearray(bytes(12000) + b"\xff" * 12000 + bytes(12000))
    for i in range(start, stop):
        pixels[i] = red
        pixels[i+24000] = blue
    return bytes(pixels)


def test_readbacks_pair_wire_ids_with_source_ids_and_drop_unseen_updates():
    a, b = grid(0, 0), grid(40, 110)
    grids = {1: a, 3: b, 5: a, 8: b}
    submitted = {1: (2, 0), 3: (10, 70), 5: (20, 70), 8: (30, 70)}
    reads = [[1, 3, 4, 1, 0, False, base64.b64encode(a)],
             [3, 24, 25, 2, 0, True, base64.b64encode(a)],
             [4, 31, 32, 1, 0, True, base64.b64encode(b)]]
    assert check_readbacks(reads, submitted, grids, 6) == {1: (4, 0), 5: (25, 0), 8: (32, 70)}
    with pytest.raises(ValueError, match='missing final'):
        check_readbacks(reads[:-1], submitted, grids, 6)
    for field, value, error in [(0, 1, 'order'), (1, 19, 'outside'), (2, 30, 'outside'),
                                (3, 9, 'failed'), (4, 1, 'failed'), (5, False, 'geometry'),
                                (6, base64.b64encode(b), 'pixels')]:
        broken = [row.copy() for row in reads]
        broken[1][field] = value
        with pytest.raises(ValueError, match=error):
            check_readbacks(broken, submitted, grids, 6)


def test_selection_can_change_without_green_and_pixels_are_not_double_counted():
    hover = grid(40, 110)
    selected = grid(40, 110, 255, 255)
    assert hover[12000:24000] == selected[12000:24000]
    assert changed_pixels(hover, selected, True) == 70
    with pytest.raises(ValueError, match="RGB grid size"):
        changed_pixels(hover[:12000], selected[:12000])


def test_task_panel_and_prior_pose_are_not_selection_results():
    initial, panel, final = grid(0, 0), grid(115, 150), grid(40, 110)
    grids = {1: initial, 2: panel, 3: final}
    frames = {2: (12, 35), 3: (29, 105)}
    swaps = [(2, .010), (3, .025)]
    assert match_result(swaps, grids, frames, 0, 5, 30) == 29
    with pytest.raises(ValueError, match="panel-only"):
        match_result(swaps[:1], grids, frames, 0, 5, 30)
    with pytest.raises(ValueError, match="no changed Canvas"):
        match_result(swaps, grids, {1: (26, 105)}, 0, 5, 30)
    for timestamp in (23, 30):
        with pytest.raises(ValueError, match="outside"):
            match_result(swaps, grids, {3: (timestamp, 105)}, 0, 5, 30)
    with pytest.raises(ValueError, match="missing event"):
        match_result([], grids, frames, 0, 5, 30)


def test_source_ack_and_canvas_must_agree():
    sig = base64.b64encode(grid(40, 110)).decode()
    surface = dict(closed=1, counts=[1, 1, 0, 1] + [0]*7 + [87],
                   reads=[[1, 1, 1.2]], grids=[[1, sig]])
    web = dict(acks=[[1, 1]], frames=[[30, 0, "visible", .1, sig]])
    lines = ["PDE-" + x for x in ("SOURCE 1 1", "WRITE 1 100", "CREDIT 1 0",
             "MODE 1 137 1920 1080", "GDI 1 0 0 0 0 0", "RECEIPT 1 2", "FEEDBACK 1 3", "ACK 1 4")]
    assert check_frames(web, surface, lines)[1] == {1: (30, 0)}
    with pytest.raises(ValueError, match="ACK order"):
        check_frames(web, surface, lines[:-1])
    with pytest.raises(ValueError, match="ACK order"):
        check_frames(dict(web, acks=[[2, 1]]), surface, lines)
    with pytest.raises(ValueError, match="visibility"):
        check_frames(dict(web, frames=[[30, 0, "hidden", .1, sig]]), surface, lines)
    web["frames"][0][-1] = base64.b64encode(grid(0, 0)).decode()
    with pytest.raises(ValueError, match="wrong source"):
        check_frames(web, surface, lines)


def test_operation_count_and_wrong_state():
    kinds = [row[-1] for row in input_plan(True, 20)]
    for kind in ("rotate", "zoom", "select", "clear"):
        assert kinds.count(kind) == 20
        with pytest.raises(ValueError):
            check_action(kind, [[0], 1, []], [[0], 1, []], 120, "object")
    with pytest.raises(ValueError, match="selection"):
        check_action("select", [[], 1, []], [[], 1, ["other"]], 0, "object")
    with pytest.raises(ValueError, match="clock"):
        clock_bounds([[i, i*1000, i+.01] for i in range(30)])


def test_wrong_coordinates_and_missing_reliable_packet_reject_entire_probe():
    inputs = [["mousemove", 10, 1120, 376, 0, 0, 0, True, "VIDEO"],
              ["wheel", 30, 1120, 376, 0, 0, 120, True, "VIDEO"]]
    state = [[0], 120, []]
    events = [[1, .011, ["m", "0", "1119", "375"], True, .012, state, state]]
    args = (inputs, events, [[1, 1, .02, state]], {1: grid(0, 0)}, {}, (0, .2), True, 20)
    with pytest.raises(ValueError, match="misrouted"):
        audit_events(*args)
    events[0][2][2:] = ["1120", "376"]
    with pytest.raises(ValueError, match="missing packet"):
        audit_events(*args)
    inputs[0][7] = False
    with pytest.raises(ValueError, match="browser input"):
        audit_events(*args)
