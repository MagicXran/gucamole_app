"""Audit the isolated 20-cycle pointer probe. Canvas samples, NOT physical display."""
import argparse
import base64
import json
import math
from collections import defaultdict
from pathlib import Path


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def input_plan(mesh, count):
    hit = (1120, 376) if mesh else (1099, 397)
    yield "mousemove", hit, 0, 0, 0, None
    for i in range(count):
        yield "wheel", hit, 0, 0, 120 if i % 2 == 0 else -120, "zoom"
    for _ in range(count):
        for point, name in [(hit, "select"), ((621, 315), "clear")]:
            yield "mousemove", point, 0, 0, 0, None
            yield "mousedown", point, 0, 1, 0, "press"
            yield "mouseup", point, 0, 0, 0, name
    start = (972, 563)
    yield "mousemove", start, 0, 0, 0, None
    yield "mousedown", start, 1, 4, 0, None
    yield "mousedown", start, 0, 5, 0, None
    yield "mousemove", (1003, 581), 0, 5, 0, None
    for i in range(count):
        end = (1023, 595) if i % 2 == 0 else start
        yield "mousemove", end, 0, 5, 0, "rotate"
    yield "mouseup", end, 0, 4, 0, None
    yield "mouseup", end, 1, 0, 0, None


def clock_bounds(samples):
    require(len(samples) == 30, "missing clock samples")
    last = last_ms = -math.inf
    for start, ms, end in samples:
        require(last <= start <= end and last_ms <= ms
                and all(map(math.isfinite, (start, ms, end))), "clock order")
        last, last_ms = end, ms
    low = max(start * 1000 - ms for start, ms, _ in samples)
    high = min(end * 1000 - ms for _, ms, end in samples)
    require(0 <= high - low < 3, "inconsistent clock bounds")
    return low, high


def changed_pixels(previous, current, model_only=False):
    # R, G, B planes, each 150 x 80 at 8-pixel intervals. On the fixture
    # both hover and selection can saturate green while red and blue change.
    require(len(previous) == len(current) == 36000, "RGB grid size")
    return sum(1 for i in range(12000)
               if (not model_only or 40 <= i % 150 < 110)
               and (abs(previous[i] - current[i]) > 12
                    or abs(previous[i+12000] - current[i+12000]) > 12
                    or abs(previous[i+24000] - current[i+24000]) > 12))


def check_frames(web, surface, lines):
    frames = web["frames"]
    ids = list(range(1, len(frames) + 1))
    require(ids and web["acks"] == [[i, i] for i in ids], "Canvas ACK order")
    groups = defaultdict(list)
    for line in lines:
        key, *fields = line.split()
        groups[key].append(list(map(int, fields)))
    for label in ("SOURCE", "WRITE", "CREDIT", "MODE", "GDI", "RECEIPT", "FEEDBACK", "ACK"):
        require([r[0] for r in groups["PDE-" + label]] == ids, label + " order")
    require("PDE-RGB-STOP" not in groups, "stream stopped")
    require(all(row[1:] == [137, 1920, 1080] for row in groups["PDE-MODE"]), "format")
    require(all(row[1:] == [0] * 5 for row in groups["PDE-GDI"]), "GDI fallback")
    h = surface["counts"]
    require(surface["closed"] == 1 and h[0] == h[1] == h[3] and h[11] == 87 * h[0]
            and not any(h[k] for k in (2, 6, 7, 8, 10)), "publisher")
    grids = {}
    for i, (read, sample) in enumerate(zip(surface["reads"], surface["grids"], strict=True), 1):
        seq, issued, elapsed = read
        require(seq == i == sample[0] and seq <= issued <= h[0]
                and 0 <= elapsed < math.inf, "source sequence")
        grid = base64.b64decode(sample[1], validate=True)
        require(len(grid) == 36000, "RGB grid size")
        grids[i] = grid
    require(len(grids) == h[0], "source tail")
    submitted = {}
    previous = None
    last_t, last_seq = -math.inf, 0
    for (_, seq), (t, changes, visibility, cost, encoded) in zip(groups["PDE-SOURCE"], frames, strict=True):
        require(last_seq < seq <= h[0] and last_t < t < math.inf and visibility == "visible"
                and 0 <= cost < math.inf, "submission order/visibility")
        grid = grids[seq]
        require(grid == base64.b64decode(encoded, validate=True), "wrong source for Canvas")
        actual = 0 if previous is None else changed_pixels(previous, grid)
        require(actual == changes, "change count")
        submitted[seq] = t, changes
        previous, last_seq, last_t = grid, seq, t
    require(previous == grids[h[0]], "final grid")
    return grids, submitted


def check_readbacks(reads, submitted, grids, first_input):
    """Only count a grid actually read back from the page, not a worker ACK."""
    frames = list(submitted.items())  # check_frames verifies consecutive wire IDs.
    seen = {}
    last = 0
    previous = None
    for wire, begin, end, attempts, errors, full, encoded in reads:
        require(type(wire) is int and last < wire <= len(frames), "readback order")
        seq, (ack, _) = frames[wire - 1]
        deadline = frames[wire][1][0] if wire < len(frames) else math.inf
        require(ack <= begin <= end < deadline, "readback outside frame")
        require(type(attempts) is int and 1 <= attempts <= 8 and errors == 0, "readback failed")
        require(end < first_input or full is True, "readback geometry")
        grid = base64.b64decode(encoded, validate=True)
        require(grid == grids[seq], "readback pixels")
        # Two consecutive ACKs can collapse to one page update. Never infer
        # the missing image, or credit an unchanged result after such a gap.
        seen[seq] = end, 0 if previous is None else changed_pixels(previous, grid)
        last, previous = wire, grid
    require(seen and last == len(frames), "missing final readback")
    return seen


def check_action(kind, before, after, wheel, target):
    if kind == "rotate":
        require(before[0] != after[0], "camera did not rotate")
    elif kind == "zoom":
        require(wheel * (after[-2] - before[-2]) > 0, "wrong zoom")
    elif kind == "select":
        require(before[-1] == [] and after[-1] == [target], "wrong selection")
    elif kind == "clear":
        require(before[-1] == [target] and after[-1] == [], "selection not cleared")


def match_result(candidates, grids, submitted, low, start, until):
    # An earlier frame with the correct selection state can still contain the
    # old hover highlight. Require the settled model sample, never just an ACK.
    require(candidates, "missing event swap")
    wanted = grids[candidates[-1][0]]
    previous = grids[candidates[0][0] - 1]
    # Only a measurement gate: never crop the transmitted image. The task
    # panel at the right of the viewport can change before the model does.
    require(changed_pixels(previous, wanted, model_only=True) > 30, "unchanged model or panel-only update")
    for seq, swap in candidates:
        if seq not in submitted or grids[seq] != wanted:
            continue
        t, changes = submitted[seq]
        if changes > 30:
            require(start <= swap * 1000 - low <= t < until, "result outside action window")
            return t
    raise ValueError("no changed Canvas for this event and settled grid")


def audit_events(inputs, events, swaps, grids, submitted, bounds, mesh, count):
    low, _ = bounds
    require(swaps and inputs and events, "missing event timeline")
    by_event = defaultdict(list)
    last_seq, last_event, last_swap = swaps[0][0] - 1, 0, -math.inf
    for seq, idx, swap, state in swaps:
        require(seq == last_seq + 1 and last_event <= idx <= len(events)
                and last_swap <= swap < math.inf, "swap order")
        if idx:
            event = events[idx-1]
            require(event[1] <= swap and (idx == len(events) or swap <= events[idx][1])
                    and state == event[-1], "swap event/state mismatch")
        by_event[idx].append((seq, swap))
        last_seq, last_event, last_swap = seq, idx, swap
    require(last_seq == len(grids), "missing last swap")
    samples = defaultdict(list)
    pos, movement, last_input, last_end = 0, 0, -math.inf, -math.inf
    last_point = None
    for i, (row, plan) in enumerate(zip(inputs, input_plan(mesh, count), strict=True)):
        k, (x, y), button, buttons, wheel, action = plan
        t = row[1]
        require(last_input < t < math.inf and row == [k, t, x, y, button, buttons, wheel, True, "VIDEO"]
                and row[7] is True, "browser input order")
        last_input = t
        packets = []
        if k != "mouseup":
            packets.append(["m", str(movement), str(x), str(y)])
            movement += 1
        if k in ("mousedown", "mouseup"):
            packets.append(["b", str(button + 1), str(int(k == "mousedown"))])
        if k == "wheel":
            packets.append(["w", str(-wheel)])
        for packet in packets:
            require(pos < len(events), "missing packet")
            idx, arrival, data, ok, end, before, after = events[pos]
            require(idx == pos + 1 and packet == data and last_end <= arrival <= end < math.inf
                    and arrival * 1000 - low >= t, "misrouted or reordered input")
            require(ok is True or (ok == "same-position" and data[0] == "m" and k != "mousemove"
                    and last_point == (x, y) and before == after), "failed dispatch")
            if data[0] == "m":
                last_point = x, y
            require(not pos or events[pos-1][-1] == before, "unattributed scene change")
            last_end = end
            pos += 1
        if action == "press":
            press = t
        elif action:
            check_action(action, before, after, wheel, "BearingRing1" if mesh else "PerforatedPlate")
            until = inputs[i+1][1]
            try:
                result = match_result(by_event[idx], grids, submitted, low, t, until)
            except ValueError as exc:
                raise ValueError(f"{action} event {idx}: {exc}") from exc
            if action in ("select", "clear"):
                samples[action + "_from_up"].append(result - t)
                t = press
            samples[action].append(result - t)
    require(pos == len(events) and all(len(v) == count for v in samples.values()), "operation count")
    return samples


def summarize(samples):
    return {k: dict(n=len(v), p95_ms=round(sorted(v)[math.ceil(len(v)*.95)-1], 3),
                    within50=sum(t <= 50 for t in v)) for k, v in samples.items()}


def audit(folder, require_readback=False):
    def load(key):
        return json.loads((folder / (key + ".json")).read_text(encoding="utf-8"))

    require(not list(folder.glob("*error.json")), "worker or application error")
    require((folder.parent / (folder.name + ".log")).read_text(encoding="utf-8").splitlines()[-1]
            == "exit 0 socket True agent True", "unclean exit")
    web, ev, ready, base = map(load, ("browser", "events", "ready", "baseline"))
    layout = load("layout")
    require(len(layout) == 1 and layout[0]["kind"] == "Gui::MainWindow"
            and layout[0]["size"] == [1920, 1080], "window layout")
    mesh = not (folder / "brep-ready.json").exists()
    if not mesh:
        fixture = load("brep-ready")
        require(fixture["valid"] and fixture["solids"] == fixture["objects"] == 37
                and fixture["pid"] == ready["pid"], "fixture")
    require(ready["freecad"][:3] == ["1", "1", "1"]
            and ready["renderer"]["renderer"] == "D3D12 (Microsoft Basic Render Driver)"
            and ready["mesh_facets"] == (153600 if mesh else 21612), "model or renderer")
    require(load("roots") == [["SoFCSelectionRoot", "2", "1"]] * (15 if mesh else 37), "cache")
    require(base["window"] == [1920, 1080, 1] and base["viewport"] == [266, 148, 1654, 846]
            and base["camera"] and load("bounds") == [[0, 0, 1920, 1080, 1]] * 2, "geometry")
    require(web["inputs"] and not web["error"] and not web["video"] and not web["fallback"]
            and ["portal-rgb-v1", "portal-mask-br-v2"] in web["channels"]
            and web["checked"] >= sum(f[0] >= web["inputs"][0][1] for f in web["frames"]), "player")
    clocks = load("clocks")
    bounds = clock_bounds(clocks)
    require(clocks[14][1] <= web["inputs"][0][1] < web["inputs"][-1][1] <= clocks[15][1],
            "input outside clock samples")
    grids, submitted = check_frames(web, load("present"), (folder / "timing.txt").read_text().splitlines())
    samples = audit_events(web["inputs"], ev["events"], ev["swaps"], grids, submitted, bounds, mesh, 20)
    skipped = sum(event[3] == "same-position" for event in ev["events"])
    report = dict(model="mesh" if mesh else "brep", clock_bound_ms=round(bounds[1]-bounds[0], 3),
                  skipped_anchors=skipped, frames=len(submitted), publications=len(grids),
                  operations=summarize(samples))
    require(not require_readback or "reads" in web, "missing page readbacks")
    if "reads" in web:
        seen = check_readbacks(web["reads"], submitted, grids, web["inputs"][0][1])
        page = audit_events(web["inputs"], ev["events"], ev["swaps"], grids, seen, bounds, mesh, 20)
        report["page_readback"] = dict(frames=len(seen), operations=summarize(page))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    parser.add_argument("--require-readback", action="store_true", help="reject ACK-only traces")
    args = parser.parse_args()
    for folder in args.folders:
        print(folder.name, json.dumps(audit(folder, args.require_readback)))
