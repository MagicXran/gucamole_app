"""Summarize 30 s browser probes, not verified screen presentations."""
import argparse
import json
import math
from pathlib import Path

if __package__:
    from .webrtc_motion_report import motion
else:  # Also support python scripts/webrtc_frame_report.py FILE
    from webrtc_motion_report import motion


def summarize(data):
    # stats: ms, decoded, width, height, lost, bytes, [optional diagnostics...]
    # frames: ms, width, height, changed pixels (180x110, absolute green delta > 12)
    rows, frames = data["stats"], data["frames"]
    if len(rows) < 2 or not frames or data.get("rotated") is False or data.get("zoomed") is False:
        raise ValueError("missing samples or failed camera interaction")
    for samples in (rows, frames):
        if any(not math.isfinite(s[0]) for s in samples) or any(
            b[0] < a[0] for a, b in zip(samples, samples[1:])
        ):
            raise ValueError("non-monotonic probe timestamps")
    start = rows[0][0] + 2000
    span_ms = 26000  # Subtracting fractional absolute clocks can lose the final full bucket.
    stop = start + span_ms
    ended = data.get("ended")
    if rows[-1][0] < stop or (ended is not None and (not math.isfinite(ended) or ended < stop)):
        raise ValueError("incomplete 2-28 s measurement window")
    first, last = (min(rows, key=lambda row: abs(row[0] - t)) for t in (start, stop))
    elapsed = last[0] - first[0]
    if elapsed <= 0 or any(b[1] < a[1] or b[5] < a[5] for a, b in zip(rows, rows[1:])):
        raise ValueError("invalid WebRTC counters")
    changed = [t - start for t, _, _, pixels in frames if start <= t < stop and pixels > 30]
    timing = motion(changed, span_ms)
    sizes = [f[1:3] for f in frames]
    native = data.get("native") or rows[0][2:4]
    status, recovery = "not_applicable", None
    scaled = [f for f in frames if f[1] < native[0] or f[2] < native[1]]
    if scaled:
        if ended is None:
            status = "no_release_timestamp"
        else:
            restored = next((f[0] for f in frames if f[0] > scaled[-1][0] and f[1:3] == native), None)
            if restored is None:
                status = "not_observed"
            elif restored < ended:
                status = "already_native"
            else:
                status, recovery = "recovered", restored - ended
    return {
        "changed_fps": round(timing["rate"], 2),
        "min_fps": timing["fixed_min"], "max_fps": timing["fixed_max"],
        "below_60": timing["below_60"], "sliding_min": timing["sliding_min"],
        "p95_ms": timing["gap_p95_ms"], "max_gap_ms": timing["max_gap_ms"],
        "head_gap_ms": timing["head_gap_ms"], "tail_gap_ms": timing["tail_gap_ms"],
        "longest_unchanged_ms": timing["longest_pause_ms"],
        "native": native, "sizes": sorted(set(f"{w}x{h}" for w, h in sizes)),
        "switches": sum(a != b for a, b in zip(sizes, sizes[1:])),
        "recovery": status, "recovery_ms": recovery,
        "decoded_fps": round((last[1] - first[1]) * 1000 / elapsed, 2),
        "lost": last[4] - first[4],
        "mbps": round((last[5] - first[5]) * .008 / elapsed, 2),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="+")
    for path in parser.parse_args().files:
        try:
            print(json.dumps({"file": path.name, **summarize(json.loads(path.read_text(encoding="utf-8-sig")))}))
        except (KeyError, IndexError, TypeError, ValueError, OSError) as error:
            parser.error(f"{path}: {error}")
