"""Read a 14 s RAIL rotation trial offline. Pixel changes are NOT complete frames."""

import argparse
import csv
import itertools
import json
import math
from pathlib import Path
from statistics import median

SECONDS = 12
SOURCE_START = 1000
WINDOW_START = 750
KEYS = 12


def p95(values):
    return (
        round(sorted(values)[math.ceil(0.95 * len(values)) - 1], 2) if values else None
    )


def check_clock(times):
    if (
        not times
        or any(not math.isfinite(t) or t < 0 for t in times)
        or any(b <= a for a, b in itertools.pairwise(times))
    ):
        raise ValueError("empty or invalid clock")


def events(times, start):
    # Do not shorten the denominator on a slow start, freeze, or early stop.
    end = start + SECONDS * 1000
    ticks = [t for t in times if start <= t < end]
    gaps = [b - a for a, b in itertools.pairwise(ticks)]
    head = (ticks[0] if ticks else end) - start
    tail = end - (ticks[-1] if ticks else start)
    counts = [0] * SECONDS
    for t in ticks:
        counts[int((t - start) // 1000)] += 1
    return {
        "count": len(ticks),
        "per_s": round(len(ticks) / SECONDS, 2),
        "min_per_s": min(counts),
        "gap_p95_ms": p95(gaps),
        "longest_ms": round(max([head, tail] + gaps), 2),
        "leading_ms": round(head, 2),
        "trailing_ms": round(tail, 2),
    }


def durations(values):
    return (
        {"median_ms": round(median(values), 2), "p95_ms": p95(values)}
        if values
        else None
    )


def phases(swaps, starts):
    if len(starts) != len(swaps):
        raise ValueError("compose and swap records do not match")
    before, after = [], []
    skipped = 0
    for prev, now, group in zip(swaps, swaps[1:], starts[1:]):
        if not SOURCE_START <= now < SOURCE_START + SECONDS * 1000:
            continue
        if len(group) != 1 or not prev <= group[0] <= now:
            skipped += 1
            continue
        before.append(group[0] - prev)
        after.append(now - group[0])
    return {
        "pairs": len(before),
        "skipped": skipped,
        "before_compose": durations(before),
        "compose_to_swap": durations(after),
    }


def keyboard(rows, tabs):
    if "marker" not in rows[0] or all(
        int(r["marker"]) == -1 and int(r["issued"]) == 0 for r in rows
    ):
        return {"status": "not_sampled"}
    base = int(rows[0]["marker"])
    invalid = {"status": "invalid_marker_or_event_order"}
    if not 0 <= base <= 127 - KEYS or int(rows[0]["issued"]) != 0:
        return invalid
    sent, echoes = [], []
    for row in rows:
        number = int(row["marker"]) - base
        issued, stamp = int(row["issued"]), float(row["issued_ms"])
        at = float(row["at_ms"])
        # X11 reads the marker before sending any key recorded in this row.
        if number == len(echoes) + 1 and number <= len(sent) and at >= sent[-1]:
            echoes.append(at - sent[-1])
        elif number != len(echoes):
            return invalid
        if (
            issued == len(sent) + 1
            and len(echoes) == len(sent)
            and math.isfinite(stamp)
            and stamp >= at
        ):
            sent.append(stamp)
        elif issued != len(sent) or stamp != (sent[-1] if sent else 0):
            return invalid
    if len(sent) != KEYS or len(echoes) != KEYS:
        return invalid
    if (
        not tabs
        or tabs["received"] != base + KEYS
        or len(tabs["timings"]) != base + KEYS
    ):
        return {"status": "unconfirmed_server_count"}
    paint = []
    for pair in tabs["timings"][base:]:
        if len(pair) != 2 or not 0 <= pair[0] <= pair[1] or not math.isfinite(pair[1]):
            return {"status": "invalid_server_timing"}
        paint.append((pair[1] - pair[0]) / 1000)
    return {
        "status": "matched",
        "count": len(echoes),
        "echo": durations(echoes),
        "app_event_to_marker_paint": durations(paint),
    }


def measure(path):
    def load(suffix):
        return json.loads(
            path.with_name(path.stem + suffix + ".json").read_text(encoding="utf-8-sig")
        )

    info, run, trace, compose = (load(s) for s in ("-info", "", "-swaps", "-compose"))
    if not (
        info["active"] is True
        and run["active"] is True
        and info["sample_rc"] == 0
        and info["pid"] == trace["pid"] == compose["pid"]
        and info["model"] == run["model"]
        and info["window"] == trace["client"]
        and info["view"] == trace["size"]
        and all(
            len(size) == 2 and all(type(n) is int and n > 0 for n in size)
            for size in (info["window"], info["view"])
        )
        and math.isfinite(run["elapsed_s"])
        and run["elapsed_s"] >= SECONDS + 1
    ):
        raise ValueError("inactive, failed, truncated or inconsistent trial")
    swaps = trace["swaps_ms"]
    check_clock(swaps)
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    times = [float(row["at_ms"]) for row in rows]
    check_clock(times)
    if times[0] > WINDOW_START or times[-1] < WINDOW_START + SECONDS * 1000:
        raise ValueError("window samples do not cover the measurement interval")
    changes = []
    for row, at in zip(rows, times):
        changed = int(row["changed"])
        if not 0 <= changed <= (1200 // 5) * (660 // 5):
            raise ValueError("invalid pixel sample count")
        if changed >= 32:
            changes.append(at)
    tabs = load("-tabs") if path.with_name(path.stem + "-tabs.json").is_file() else None
    return {
        "trial": path.stem,
        "model": info["model"],
        "client": info["window"],
        "viewport": info["view"],
        "seconds": SECONDS,
        "swaps": events(swaps, SOURCE_START),
        "pixel_changes": events(changes, WINDOW_START),
        "poll_gap_p95_ms": p95([b - a for a, b in itertools.pairwise(times)]),
        "phases": phases(swaps, compose["starts_ms"]),
        "keyboard": keyboard(rows, tabs),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "traces", type=Path, nargs="+", help="one or more trial CSV files"
    )
    args = parser.parse_args()
    for trace_path in args.traces:
        try:
            print(json.dumps(measure(trace_path), allow_nan=False))
        except (OSError, KeyError, TypeError, ValueError, csv.Error) as error:
            parser.error(f"{trace_path.name}: {error}")
