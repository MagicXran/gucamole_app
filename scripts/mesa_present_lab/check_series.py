"""Compare live single-window lab runs, not displayed FPS or input latency.

Run from the repository root with python -m scripts.mesa_present_lab.check_series DIR ...
"""
import argparse
import json
import math
from pathlib import Path

from scripts.webrtc_motion_report import motion, swaps


def read_run(folder):
    def load(name):
        return json.loads((folder / f"{name}.json").read_text(encoding="utf-8-sig"))

    def require(ok, reason):
        if not ok:
            raise ValueError(f"{folder.name}: {reason}")

    for name in ("error.json", "worker-error.json"):
        require(not (folder / name).exists(), name)
    app, trace, cam = load("app"), load("app-swaps"), load("app-camera")
    web, layout, present = load("browser"), load("layout"), load("present")
    require(app["renderer"]["renderer"] == "D3D12 (Microsoft Basic Render Driver)", "renderer")
    require(app["active"] is True, "inactive at sample end")
    require(cam["window"] == [1920, 1080, 1] and cam["camera"], "window/camera")
    width, height = trace["size"]
    require(0 < width <= 1920 and 0 < height <= 1080, "viewport")
    require(len(layout) == 1 and layout[0]["kind"] == "Gui::MainWindow"
            and layout[0]["size"] == [1920, 1080], "window layout")
    require(trace["swap_paced"] and not trace["swap_timeouts"], "swap pacing")
    require(not web["error"] and not web["video"] and not web["fallback"]
            and ["portal-rgb-v1", "portal-mask-br-v2"] in web["channels"], "RGB channel")
    modes = [line for line in (folder / "timing.txt").read_text().splitlines()
             if line.startswith("PDE-MODE ")]
    require(modes and all(line.endswith(" 137 1920 1080") for line in modes), "frame format")
    h, reads = present["counts"], present["reads"]
    require(present["closed"] == 1 and reads and h[0] == h[1] == h[3] == reads[-1][0]
            and h[11] == 87 * h[0] and not any(h[k] for k in (2, 6, 7, 8, 10)), "present/close")
    seq = 0
    for current, issued, elapsed in reads:
        require(seq < current <= issued <= h[0], "read sequence")
        require(math.isfinite(elapsed) and elapsed >= 0, "read duration")
        seq = current

    start, seconds = web["start"], web["seconds"]
    require(math.isfinite(start) and math.isfinite(seconds) and seconds >= 1, "clock")
    changes = []
    last = -math.inf
    for t, changed, visibility, *_ in web["frames"]:
        require(math.isfinite(t) and t >= last and visibility == "visible"
                and math.isfinite(changed) and changed >= 0, "browser timeline")
        last = t
        if start <= t < start + 1000 * seconds and changed > 30:
            changes.append(t - start)
    rates = {"app": swaps(trace, seconds, app["elapsed_s"]),
             "canvas": motion(changes, 1000 * seconds)}
    signature = dict(camera=cam["camera"], viewport=trace["size"], widget=trace["widget"],
                     discrete=(folder / "moments.json").is_file(),
                     model=app["model"], facets=app["mesh_facets"], renderer=app["renderer"],
                     seconds=seconds, interval=app["target_interval_ms"], probe=trace["tail_probe"])
    return signature, rates


def compare(folders):
    reference = None
    result = {}
    for folder in folders:
        if folder.name in result:
            raise ValueError(f"duplicate run: {folder.name}")
        signature, rates = read_run(folder)
        if reference is None:
            reference = signature
        for key, val in signature.items():
            if val != reference[key]:
                raise ValueError(f"{folder.name}: different {key}")
        result[folder.name] = rates
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    try:
        print(json.dumps(compare(parser.parse_args().folders), indent=2))
    except (ValueError, TypeError, KeyError, IndexError, OSError) as exc:
        parser.error(str(exc))
