"""Report rotation swaps or model-region changes, never certified displayed FPS.

For *-swaps.json supply --seconds from the command and the matching *.json
elapsed time via the adjacent file. RGB logs use their full [start,end) span.
"""
import argparse
import json
import math
from pathlib import Path


def motion(times, duration_ms):
    """Times are nondecreasing, relative to the start of continuous motion."""
    if not math.isfinite(duration_ms) or duration_ms < 1000:
        raise ValueError("no complete movement second")
    if any(not 0 <= t < duration_ms for t in times) or any(
        a > b for a, b in zip(times, times[1:])
    ):
        raise ValueError("invalid motion timestamps")

    counts = [0] * int(duration_ms // 1000)
    for t in times:
        index = int(t // 1000)
        if index < len(counts):
            counts[index] += 1

    # On [s, s+1000), the count can only decrease just AFTER a frame
    # leaves the left edge. Include arrivals exactly 1000 ms later.
    worst = counts[0]
    right = 0
    for left, t in enumerate(times):
        if t >= duration_ms - 1000:
            break
        while right < len(times) and times[right] - t <= 1000:
            right += 1
        worst = min(worst, right - left - 1)

    gaps = sorted(b - a for a, b in zip(times, times[1:]))
    first = times[0] if times else duration_ms
    tail = duration_ms - times[-1] if times else duration_ms
    return dict(
        seconds=duration_ms / 1000,
        count=len(times),
        rate=len(times) * 1000 / duration_ms,
        full_seconds=len(counts),
        below_60=sum(n < 60 for n in counts),
        fixed_min=min(counts),
        fixed_max=max(counts),
        sliding_min=worst,
        gap_p95_ms=gaps[math.ceil(0.95 * len(gaps)) - 1] if gaps else None,
        max_gap_ms=gaps[-1] if gaps else None,
        head_gap_ms=first,
        tail_gap_ms=tail,
        stalled=worst == 0,
        longest_pause_ms=max(first, tail, max(gaps, default=0)),
    )


def swaps(data, seconds, elapsed_s):
    if not math.isfinite(elapsed_s) or not 0 < seconds <= elapsed_s:
        raise ValueError("incomplete rotation")
    last, previous = 0, 0
    times = []
    for seq, t in zip(data["frame_ids"], data["swaps_ms"], strict=True):
        if not isinstance(seq, int) or seq < last or not previous <= t <= elapsed_s * 1000:
            raise ValueError("invalid swap sequence or time")
        if seq > last and t < seconds * 1000:
            times.append(t)
        last, previous = seq, t
    return dict(metric="rotation_swaps", **motion(times, seconds * 1000))


def rgb(data):
    start, end = data["start"], data["end"]
    times = []
    previous = -math.inf
    for t, _, changed, _, _, visibility in data["frames"]:
        if not math.isfinite(t) or t < previous:
            raise ValueError("invalid RGB timestamps")
        previous = t
        if start <= t < end:
            if visibility != "visible":
                raise ValueError("browser not visible")
            if changed > 30:
                times.append(t - start)
    return dict(metric="canvas_region_changes", **motion(times, end - start))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int)
    parser.add_argument("files", type=Path, nargs="+")
    args = parser.parse_args()
    for path in args.files:
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if path.name.endswith("-swaps.json"):
                if args.seconds is None:
                    parser.error("supply --seconds for swap measurements")
                meta = path.with_name(path.name.removesuffix("-swaps.json") + ".json")
                elapsed = json.loads(meta.read_text(encoding="utf-8-sig"))["elapsed_s"]
                result = swaps(data, args.seconds, elapsed)
            else:
                result = rgb(data)
            print(json.dumps({"file": path.name, **result}))
        except (KeyError, IndexError, TypeError, ValueError, OSError) as exc:
            parser.error(f"{path}: {exc}")
