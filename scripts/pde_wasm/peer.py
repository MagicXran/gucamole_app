"""Real local Agent peer and RGB renderer, with test-only stdio signaling."""
import argparse
import base64
import hashlib
from http.client import HTTPConnection
import io
import json
import math
import os
import queue
import subprocess
import time
from pathlib import Path
from threading import Thread
from PIL import Image, ImageChops

from bench import FILES, HERE, LAB, FixtureHandler, ThreadingHTTPServer, p95, sync_playwright
from live import verify_rgb_capture

WINDOW_TRANSITIONS = {"layers": "close_dialog", "restore": "restore", "delayed": "delayed"}
PLAYER_ASSETS = ("stream.html", "js/stream-client.js", "js/stream-rgb.js", "js/stream-rgb-worker.js",
                 "js/rgb-lz4.js", "js/rgb-lz4.wasm")


def verify_player(port, web):
    hashes = {}
    for name in PLAYER_ASSETS:
        expected = (web / name).read_bytes()
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request("GET", "/" + name)
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError(f"{name}: HTTP {response.status}")
            mime = response.getheader("Content-Type", "").split(";")[0].strip().lower()
            allowed = {".js": ("text/javascript", "application/javascript"), ".wasm": ("application/wasm",),
                       ".html": ("text/html",)}
            if mime not in allowed[Path(name).suffix]:
                raise RuntimeError(f"{name}: unexpected content type {mime}")
            if not expected or response.read(len(expected) + 1) != expected:
                raise RuntimeError(f"{name}: served file differs from local build")
            hashes[name] = hashlib.sha256(expected).hexdigest()
        finally:
            conn.close()
    return hashes


def measure_rotation(motion, seconds):
    return measure_timestamps((t for t, _ in motion), seconds)


def motion_quality(motion, frame_ids, images, directory, seconds):
    visible = [frame for (t, changed), frame in zip(motion, frame_ids)
               if changed >= 32 and 1000 <= t < (seconds+1)*1000 and frame and frame <= 800 and frame % 50 == 0]
    valid = (len(motion) == len(frame_ids) and visible == sorted(set(visible))
             and visible == [i for i, _ in images] and len(visible) >= 4)
    checks = []
    size = (1920, 1080)
    for seq, uri in images:
        if not isinstance(seq, int) or not 0 < seq <= 800 or seq % 50 or not uri.startswith("data:image/png;base64,"):
            raise ValueError("Invalid motion sample")
        raw = (directory / f"source-{seq}.bgra").read_bytes()
        if len(raw) != 1920 * 1080 * 4:
            raise ValueError(f"Wrong source size for frame {seq}")
        source = Image.frombytes("RGB", size, raw, "raw", "BGRX")
        with Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1], validate=True))) as canvas:
            if canvas.size != size or canvas.format != "PNG":
                raise ValueError(f"Wrong canvas format for frame {seq}")
            diff = ImageChops.difference(source, canvas.convert("RGB"))
        peak = max(hi for _, hi in diff.getextrema())
        checks.append(dict(frame=seq, peak=peak, bbox=diff.getbbox()))
        valid &= peak <= 2
    return checks, dict(qualitySamples=len(checks), qualityPeak=max((c["peak"] for c in checks), default=None),
                        qualityPass=valid)


def measure_timestamps(timestamps, seconds):
    # Exclude one second at each end; use wall time, never first-to-last frame time.
    changes = [t - 1000 for t in timestamps if 1000 <= t < (seconds + 1) * 1000]
    intervals = [b - a for a, b in zip(changes, changes[1:])]
    if any(gap <= 0 for gap in intervals):
        raise ValueError("Non-monotonic movement trace")
    windows = []
    cursor = 0
    for start in range(0, seconds, 30):
        end = min(start + 30, seconds)
        first = cursor
        while cursor < len(changes) and changes[cursor] < 1000 * end:
            cursor += 1
        # Charge a gap across a boundary to the window containing the later frame.
        gaps = intervals[max(0, first - 1):max(0, cursor - 1)]
        windows.append(dict(start=start, seconds=end-start, fps=(cursor-first)/(end-start),
                            gap95=p95(gaps) if gaps else None))
    gap95 = p95(intervals) if intervals else None
    failures = [w["start"] for w in windows
                if w["fps"] < 60 or w["gap95"] is None or w["gap95"] > 20]
    # Boundary silence is real lost display time, not an observed frame interval.
    # Keep the frame-to-frame percentile unchanged and report both separately.
    head = changes[0] if changes else seconds * 1000
    tail = seconds * 1000 - changes[-1] if changes else seconds * 1000
    longest = max(head, tail, max(intervals, default=0))
    summary = dict(measuredSeconds=seconds, visualFps=len(changes)/seconds, changes=len(changes),
                   visualGap95=gap95, longestMs=longest, leadingMs=head, trailingMs=tail, failedWindows=failures,
                   rotationPass=not failures and gap95 is not None and gap95 <= 20 and longest < 750)
    return summary, windows


def recovery_stats(motion, frame_ids, events):
    result = {"recoveryPass": False}
    if ([item[0] for item in events] != ["interrupt", "reopen", "resume"]
            or len(frame_ids) != len(motion) or not frame_ids
            or any(not isinstance(i, int) for i in frame_ids)
            or any(a >= b for a, b in zip(frame_ids, frame_ids[1:]))):
        return result
    (_, last, _), (_, closed, silence), (_, resumed, elapsed) = events
    if not (0 < last <= closed <= resumed and 250 <= silence <= elapsed):
        return result
    # The last confirmed ID before the replacement produced its first frame
    # separates old submissions from images following the controlled outage.
    after = next((i for i, n in enumerate(frame_ids) if n > resumed), None)
    if not after or frame_ids[after-1] < last:
        return result
    gap = motion[after][0] - motion[after-1][0]
    result.update(recoveredFrame=frame_ids[after], recoveryGapMs=round(gap, 3),
                  changesAfterRecovery=len(frame_ids) - after,
                  recoveryPass=200 <= gap < 750 and elapsed < 750 and len(frame_ids) - after >= 60)
    return result


def viewport_stats(run, events, paced):
    swaps = events["swaps_ms"]
    counts = events["draw_counts"]
    duration = run["elapsed_s"]
    if not swaps or events["swap_paced"] != paced:
        raise RuntimeError("Missing viewport swaps or wrong pacing mode")
    if (len(counts) != len(swaps) or not math.isfinite(duration) or duration <= 0
            or any(not (0 <= t <= 1000 * duration) for t in swaps)
            or any(b <= a for a, b in zip(swaps, swaps[1:]))):
        raise RuntimeError("Invalid viewport timeline")
    traversals = [b - a for a, b in zip([0] + counts, counts)]
    # A traversal may still be waiting for a swap when the test timer stops.
    if (min(traversals) < 0 or counts[-1] > run["draws"]
            or sum(events["actions"].values()) != run["draws"]):
        raise RuntimeError("Inconsistent traversal counts")
    phases = events["swap_phases_ms"]
    if len(phases) >= len(swaps) or any(
            len(row) != 3 or any(not math.isfinite(t) or t < 0 for t in row) for row in phases):
        raise RuntimeError("Invalid viewport phases")
    result = dict(TraversalHz=round(run["draws"] / duration, 2), Actions=events["actions"],
                  PhaseSamples=len(phases), SwapTimeouts=events["swap_timeouts"],
                  SwapHz=round(len(swaps) / duration, 2),
                  DrawsPerSwap={str(n): traversals.count(n) for n in sorted(set(traversals))})
    if phases:
        result["PhaseMeanMs"] = [round(sum(series) / len(series), 3) for series in zip(*phases)]
        result["Phase95Ms"] = [p95(series) for series in zip(*phases)]
    return result


def verify_window_resize(page, out):
    sizes = []
    for width, height in ((1440, 900), (390, 844), (1920, 1120)):
        page.set_viewport_size({"width": width, "height": height})
        result = page.evaluate("""async () => {
            await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
            const canvas = document.querySelector('#remote-rgb');
            const input = document.querySelector('#remote-video');
            const a = canvas.getBoundingClientRect(), b = input.getBoundingClientRect();
            const stage = document.querySelector('#stage').getBoundingClientRect();
            const native = stage.width >= canvas.width && stage.height >= canvas.height;
            if (['left','top','right','bottom'].some(k => Math.abs(a[k]-b[k]) > .01))
                throw Error('Input and RGB surface diverged');
            if (native && (a.width !== canvas.width || a.height !== canvas.height ||
                           !Number.isInteger(a.left) || !Number.isInteger(a.top)))
                throw Error('Fractional native image bounds');
            if (!native && (a.width !== stage.width || a.height !== stage.height))
                throw Error('Window did not fit the available display');
            const scale = Math.min(a.width/canvas.width, a.height/canvas.height);
            for (const f of [-.48, 0, .48]) {
                const x = a.x + a.width/2 + f*scale*canvas.width;
                const y = a.y + a.height/2 + f*scale*canvas.height;
                if (document.elementFromPoint(x,y) !== input) throw Error('Input obscured');
            }
            return {viewport:[innerWidth,innerHeight], native, rect:[a.x,a.y,a.width,a.height]};
        }""")
        sizes.append(result)
        page.screenshot(path=str(out.with_suffix(f".{width}.png")))
    if [s["native"] for s in sizes] != [True, False, True]:
        raise ValueError(f"Missing native to fit transition: {sizes}")
    return sizes


def tab_stats(replies, received, numbered):
    valid = received == len(replies) == 60
    last = 0
    for index, row in enumerate(replies, 1):
        valid &= (row["frame"] > last and 0 <= row["toPacketMs"] <= row["toSubmitMs"] <= row["latencyMs"]
                  and (row["marker"] == index if numbered else row["changed"] >= 32))
        last = row["frame"]
    latency = p95([entry["latencyMs"] for entry in replies]) if replies else None
    return dict(tabSamples=len(replies), appTabs=received, tab95=latency, tabPass=valid and latency <= 50)


def tab_phases(replies, inputs, paints, pictures):
    if not (len(replies) == len(inputs) == len(paints) == 60):
        return []
    rows = []
    for reply, received, paint in zip(replies, inputs, paints):
        if len(paint) != 2 or reply["frame"] not in pictures:
            return []
        app, painted = paint
        captured, sent = pictures[reply["frame"]]
        if not received <= app <= painted <= captured <= sent:
            return []
        rows.append([(app-received)/1000, (painted-app)/1000, (captured-painted)/1000, (sent-captured)/1000])
    return rows


def wgc_tab_phases(replies, paints, pictures, samples, swaps=()):
    """Split paint-to-capture on the same host. The source time is a QPC estimate."""
    rows, missing, reversed_ids = [], [], []
    swap_rows = []
    last = 0
    for index, reply in enumerate(replies):
        frame = reply["frame"]
        if (frame <= last or reply["marker"] != index + 1 or index >= len(paints)
                or len(paints[index]) != 2 or frame not in pictures or not samples.get(frame)):
            missing.append(frame)
        else:
            age, copied = samples[frame]
            # Subtract epoch times before converting to 100 ns to avoid rounding.
            elapsed = pictures[frame][0] - paints[index][1]
            parts = [((elapsed - copied) * 10 - age) / 10000, age / 10000, copied / 1000]
            rows.append([frame, *parts])
            if index < len(swaps) and swaps[index] is not None:
                to_swap = (swaps[index] - paints[index][1]) / 1000
                swap_rows.append([frame, to_swap, round(parts[0] - to_swap, 4)])
            if min(parts) < 0:
                reversed_ids.append(frame)
        last = max(last, frame)
    p95s = [p95(column) for column in list(zip(*rows))[1:]]
    return rows, swap_rows, dict(tabWgcSamples=len(rows), tabWgcMissing=missing, tabWgcReversed=reversed_ids,
                                 tabWgcPhase95=p95s, tabSwapSamples=len(swap_rows),
                                 tabSwap95=[p95(column) for column in list(zip(*swap_rows))[1:]],
                                 tabSwapReversed=[i for i, a, b in swap_rows if min(a, b) < 0])


def verify_focus(page, out, send, focus, samples):
    canvas = page.locator("#remote-rgb")
    previous = None
    differences = []
    for step in range(samples + 1):
        if step:
            send({"type": "check_focus"})
            before = focus.get(timeout=2)
            if not before:
                raise RuntimeError("Character Map is not in the foreground; no test keys sent")
            reply = page.evaluate("() => window.measureTab()")
            send({"type": "check_focus"})
            after = focus.get(timeout=2)
            if not after or before == after:
                raise RuntimeError("No verified focus transition in the test application")
            page.wait_for_timeout(250)
        path = out.with_suffix(f".focus{step}.png")
        canvas.screenshot(path=str(path), timeout=3000)
        with Image.open(path) as shot:
            current = shot.convert("RGB")
        if previous is not None:
            # The player already excludes the non-client border and title bar.
            changed = ImageChops.difference(previous, current).getbbox()
            if not changed:
                raise ValueError("No visible keyboard response inside Character Map")
            differences.append(dict(box=changed, **reply))
        previous = current
    return differences


def check_local_fixture(args):
    if args.mode == "freecad" and not getattr(args, "allow_local_freecad", False):
        raise ValueError("--mode freecad starts local FreeCAD, not a remote application. "
                         "--portal only selects the player. Local lab only: --allow-local-freecad.")


def test_peer(args, page):
    check_local_fixture(args)
    out = LAB / "wasm" / f"peer-{time.time_ns()}"
    env = {**os.environ, "PDE_TEST_PEER": "local", "PDE_LIVE_BACKGROUND": "1",
           "PDE_FRAGMENT_KIB": str(args.fragment),
           "PDE_PEER_PATHS": str(args.paths),
           "PDE_SAMPLE_TWICE": str(int(args.sample_twice)),
           "PORTAL_STREAM_RGB": "0" if args.mode == "legacy" else "1"}
    command = [str(args.binary.resolve(strict=True)), "--ignored", "--nocapture", "--exact",
               "capture::window_capture_test::rgb_peer"]
    env.pop("PDE_TEST_LAYERS", None)
    env.pop("PDE_TEST_CHARMAP", None)
    env.pop("PDE_FREECAD_TEST", None)
    env.pop("PDE_CAD_BASELINE", None)
    env.pop("PDE_CAD_FAST_TIMER", None)
    env.pop("PDE_CAD_REDRAW", None)
    env.pop("PDE_CAD_TRACE", None)
    env.pop("PDE_CAD_TABS", None)
    env.pop("PDE_CAD_QUALITY", None)
    if args.cad_quality:
        env["PDE_CAD_QUALITY"] = "1"
    if args.cad_tabs:
        env["PDE_CAD_TABS"] = "1"
    env.pop("PDE_CAD_SWAP_PACED", None)
    env["PORTAL_STREAM_RGB_REFERENCE"] = "1" if args.reference else "0"
    env["PORTAL_STREAM_RGB_PATHS"] = "2" if args.dual else "1"
    env.pop("PDE_STABLE_DC", None)
    env.pop("PDE_PRINT_FULL", None)
    env["PORTAL_STREAM_PRINT_FULL"] = "1" if args.full_capture else "0"
    if args.full_reference:
        env["PDE_PRINT_FULL"] = "1"
    env["PORTAL_STREAM_RGB_CAPTURE"] = "wgc" if args.wgc else "window"
    env.pop("PDE_WGC", None)
    env.pop("PDE_WGC_ONE_BUFFER", None)
    if args.wgc_one_buffer:
        env["PDE_WGC_ONE_BUFFER"] = "1"
    env.pop("PDE_INTERRUPT_WGC", None)
    if args.interrupt_wgc:
        env["PDE_INTERRUPT_WGC"] = "1"
    env.pop("PDE_PERFORMANCE_CORES", None)
    env.pop("PDE_HIGH_QOS", None)
    if args.high_qos:
        env["PDE_HIGH_QOS"] = "1"
    env.pop("PDE_AGENT_QOS", None)
    if args.agent_qos:
        env["PDE_AGENT_QOS"] = "1"
    if args.performance_cores:
        env["PDE_PERFORMANCE_CORES"] = "1"
    timing_override = args.wgc and not (args.wgc_events and args.wgc_immediate)
    for flag, active in (("PDE_WGC_EVENTS", args.wgc_events), ("PDE_WGC_IMMEDIATE", args.wgc_immediate)):
        env.pop(flag, None)
        if timing_override and active:
            env[flag] = "1"
    env.pop("PDE_SQUARE_FIXTURE", None)
    env["PORTAL_STREAM_RECTANGULAR_CLIENT"] = "1" if args.rectangular_client else "0"
    if args.square_fixture:
        env["PDE_SQUARE_FIXTURE"] = "1"
    if timing_override:
        env["PDE_WGC"] = "1"
    if args.stable_dc:
        env["PDE_STABLE_DC"] = "1"
    if args.mode == "freecad":
        cad = out.with_suffix(".cad").resolve()
        cad.mkdir()
        env.update(PDE_FREECAD_TEST="1", PORTAL_CPU_TEST_DIR=str(cad), PDE_CAD_MODEL=args.cad_model,
                   PDE_CAD_REFERENCE=str(out.with_suffix(".bgra")),
                   LIBGL_ALWAYS_SOFTWARE="1", GALLIUM_DRIVER="d3d12" if args.warp else "llvmpipe")
        if args.warp:
            env["D3D_ALWAYS_SOFTWARE"] = "1"
            env.pop("LP_NUM_THREADS", None)
        else:
            env["LP_NUM_THREADS"] = str(args.mesa_threads)
        if args.baseline:
            env["PDE_CAD_BASELINE"] = "1"
        if args.fast_timer:
            env["PDE_CAD_FAST_TIMER"] = "1"
        if args.redraw:
            env["PDE_CAD_REDRAW"] = "1"
        if args.trace_draws:
            env["PDE_CAD_TRACE"] = "1"
        if args.swap_paced:
            env["PDE_CAD_SWAP_PACED"] = "1"
    elif args.mode == "charmap":
        env["PDE_TEST_CHARMAP"] = str(out.with_suffix(".bgra"))
    elif args.mode in WINDOW_TRANSITIONS or args.mode == "idle-switch":
        env["PDE_TEST_LAYERS"] = "1"
    else:
        env["PDE_LIVE_SCENE"] = str((LAB / (args.scene + ".rgb")).resolve(strict=True))
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env) as process:
        inbox = queue.Queue()
        focus = queue.Queue()
        writes, acks = [], {}
        draws, captures, encoded, echo_draws = [], [], {}, []
        app_pids = []
        counts = {"duplicates": 0, "queueFull": 0}
        negotiation = []
        rgb_stop = []
        wgc = []
        clocks, wgc_gaps, layouts, frame_ages = [], [], [], []
        interruptions, reopen_ms, recovery_events = [], [], []
        tab_inputs, tab_pictures, wgc_frames = [], {}, {}
        cpu_sets = []
        power = []
        agent_power = []
        bounds = []

        def read():
            for line in process.stdout:
                if line.startswith("PDE-SIGNAL "):
                    inbox.put(json.loads(line[len("PDE-SIGNAL "):]))
                elif line.startswith("PDE-FOCUS "):
                    focus.put(int(line.split()[1]))
                elif line.startswith("PDE-CAD "):
                    app_pids.append(int(line.split()[1]))
                elif line.startswith("PDE-REFERENCE "):
                    negotiation.append(line.split()[1] == "true")
                elif line.startswith("PDE-RGB-STOP "):
                    rgb_stop.append(line[len("PDE-RGB-STOP "):].strip())
                    print("RGB stop:", rgb_stop[-1], flush=True)
                elif line.startswith("PDE-POWER "):
                    _, role, mask, status = line.split()
                    (agent_power if role == "AGENT" else power).append([int(mask), int(status)])
                elif line.startswith("PDE-CPU-SETS "):
                    cpu_sets.append([int(x) for x in line.split()[1:]])
                    print("Application CPU sets: selected, total, class", cpu_sets[-1], flush=True)
                elif line.startswith("PDE-WGC-INTERRUPT"):
                    interruptions.append(len(acks))
                    recovery_events.append(("interrupt", next(reversed(acks), 0), 0))
                elif line.startswith("PDE-WGC-REOPEN "):
                    reopen_ms.append(int(line.split()[1]))
                    if line.split()[2] == "1":
                        recovery_events.append(("reopen", next(reversed(acks), 0), reopen_ms[-1]))
                elif line.startswith("PDE-WGC-RESUME "):
                    recovery_events.append(("resume", next(reversed(acks), 0), int(line.split()[1])))
                elif line.startswith("PDE-WGC "):
                    wgc.append(line.strip())
                    print(wgc[-1], flush=True)
                elif line.startswith("PDE-WGC-CLOCK "):
                    clocks.append([int(x) for x in line.split()[1:]])
                elif line.startswith("PDE-WGC-GAP "):
                    wgc_gaps.append(int(line.split()[1]) / 10000)
                elif line.startswith("PDE-WGC-AGE "):
                    frame_ages.append(int(line.split()[1]) / 10000)
                elif line.startswith("PDE-WGC-FRAME ") and args.cad_tabs:
                    seq, age, copied = map(int, line.split()[1:])
                    wgc_frames[seq] = None if seq in wgc_frames else (age, copied)
                elif line.startswith("PDE-WGC-LAYOUT "):
                    layouts.append([int(x) for x in line.split()[1:]])
                elif line.startswith("PDE-BOUNDS "):
                    bounds.append([int(x) for x in line.split()[1:]])
                elif line.startswith("PDE-FULL"):
                    counts["queueFull"] += 1
                elif line.startswith("PDE-DUPLICATE"):
                    counts["duplicates"] += 1
                elif line.startswith("PDE-WRITE "):
                    writes.append([int(x) for x in line.split()[1:]])
                elif line.startswith("PDE-TAB "):
                    tab_inputs.append(int(line.split()[1]))
                elif line.startswith("PDE-TAB-FRAME "):
                    seq, captured, sent = map(int, line.split()[1:])
                    if seq in tab_pictures:
                        wgc_frames[seq] = None
                    tab_pictures[seq] = (captured, sent)
                elif line.startswith("PDE-ACK "):
                    _, seq, duration = line.split()
                    acks[int(seq)] = int(duration)
                elif line.startswith("PDE-DRAW "):
                    draws.extend(json.loads(line[len("PDE-DRAW "):]))
                elif line.startswith("PDE-ECHO "):
                    echo_draws.extend(json.loads(line[len("PDE-ECHO "):]))
                elif line.startswith("PDE-READ "):
                    captures.append(int(line.split()[1]))
                elif line.startswith("PDE-ENCODE "):
                    _, seq, marker = line.split()
                    encoded[int(seq)] = int(marker)
            inbox.put(None)

        def send(msg):
            process.stdin.write(json.dumps(msg) + "\n")
            process.stdin.flush()

        reader = Thread(target=read, daemon=True)
        reader.start()
        try:
            end = time.monotonic() + (90 if args.mode == "freecad" else 10)
            candidates = []
            while True:
                msg = inbox.get(timeout=max(.1, end - time.monotonic()))
                if msg is None:
                    raise RuntimeError("peer stopped before offer")
                if msg["type"] == "offer":
                    break
                if msg["type"] == "ice_candidate":
                    candidates.append(msg["candidate"])
            runner = "offerTestSession" if args.portal else (HERE / "peer.js").read_text(encoding="utf-8")
            answer = page.evaluate(runner,
                                   {"sdp": msg["sdp"], "mode": args.mode, "echo": args.echo,
                                    "cadSeconds": args.cad_seconds, "onSubmission": args.on_submission,
                                    "gridProbe": args.grid_probe, "dropSecondary": args.drop_secondary,
                                    "quality": args.cad_quality})
            send({"type": "answer", "sdp": answer})
            for c in candidates:
                page.evaluate("candidate => peer.addIceCandidate(candidate)", c)
            deadline = time.monotonic() + 17
            dialog_closed = False
            rotating = False
            tab_replies = []
            tab_error = None
            while time.monotonic() < deadline:
                while not inbox.empty():
                    msg = inbox.get_nowait()
                    if msg is None:
                        raise RuntimeError("peer stopped during stream")
                    if msg["type"] == "ice_candidate":
                        page.evaluate("candidate => peer.addIceCandidate(candidate)", msg["candidate"])
                if page.evaluate("monitor.done || !!monitor.error"):
                    break
                if args.mode == "freecad" and not rotating and page.evaluate("!!monitor.nativeSize"):
                    ready = json.loads((cad / "ready.json").read_text(encoding="utf-8"))
                    renderer = ready["renderer"].get("renderer", "").lower()
                    correct = renderer == "d3d12 (microsoft basic render driver)" if args.warp else renderer.startswith("llvmpipe")
                    expected_facets = 21612 if args.cad_model == "brep" else 153600
                    if app_pids != [ready["pid"]] or not correct or ready["mesh_facets"] != expected_facets:
                        raise RuntimeError(f"Unexpected renderer, PID or mesh: {ready['renderer']}")
                    if args.cad_model == "brep":
                        model = json.loads((cad / "brep-ready.json").read_text(encoding="utf-8"))
                        if not (model["pid"] == ready["pid"] and model["valid"] and model["step_valid"]
                                and model["step_solids"] == model["solids"] == 37
                                and abs(model["volume"] - model["step_volume"]) < 1e-5 * model["volume"]):
                            raise RuntimeError("STEP round-trip failed")
                        ready["brep"] = model
                    print(out.name, "FreeCAD", ready["renderer"], flush=True)
                    page.screenshot(path=str(out.with_suffix(".before.png")))
                    command = cad / "start.tmp"
                    command.write_text(json.dumps({"id": "rotate", "seconds": args.cad_seconds + 2,
                                                   "interval_ms": 0 if args.fast_timer else 1}), encoding="utf-8")
                    command.replace(cad / "command.json")
                    for _ in range(250):
                        if (cad / "rotate-started.json").is_file():
                            break
                        page.wait_for_timeout(20)
                    else:
                        raise RuntimeError("No rotation start acknowledgement")
                    page.evaluate("monitor.rotating = true")
                    deadline = time.monotonic() + args.cad_seconds + 7
                    rotating = True
                    tab_start = time.monotonic() + 1
                if (rotating and args.cad_tabs and not tab_error and len(tab_replies) < 60
                        and time.monotonic() >= tab_start + (len(tab_replies) + 0.5) * args.cad_seconds / 60):
                    send({"type": "check_focus"})
                    if not focus.get(timeout=2):
                        tab_error = "Test window lost focus; no further keys sent"
                        print(out.name, tab_error, "completed:", len(tab_replies), flush=True)
                    else:
                        marker = {"scale": ready["markerScale"], "id": len(tab_replies) + 1}
                        tab_replies.append(page.evaluate("marker => window.measureTab(marker)", marker))
                if args.mode in WINDOW_TRANSITIONS and not dialog_closed and page.evaluate("monitor.popup"):
                    send({"type": WINDOW_TRANSITIONS[args.mode]})
                    dialog_closed = True
                page.wait_for_timeout(20 if args.cad_tabs and args.cad_seconds < 20 else 100)
            # Avoid wrapping each trace sample as a separate Playwright value on long runs.
            data = json.loads(page.evaluate("JSON.stringify(monitor)")) if rotating else page.evaluate("monitor")
            if data["error"]:
                data["browserFailure"] = page.evaluate("""() => ({
                    connection: peer.connectionState, ice: peer.iceConnectionState,
                    lastSubmit: monitor.submissions.at(-1), lastObservation: monitor.motion.at(-1),
                    videoWidth: document.querySelector('video')?.videoWidth, now: performance.now()
                })""")
            page.screenshot(path=str(out.with_suffix(".png")))
            if rotating:
                for _ in range(30):
                    if (cad / "rotate.json").is_file() or (cad / "error.json").is_file():
                        break
                    page.wait_for_timeout(100)
                if data["done"] and not data["error"]:
                    page.wait_for_timeout(500)
                    page.locator("#remote-rgb").screenshot(path=str(out.with_suffix(".canvas.png")), timeout=3000)
            if args.mode == "charmap" and data["done"]:
                data["resize"] = verify_window_resize(page, out)
                if args.focus_test:
                    data["focusChanges"] = verify_focus(page, out, send, focus, args.focus_samples)
                    for key in ("submissions", "rgbTiming"):
                        data[key] = page.evaluate("key => monitor[key]", key)
                page.locator("#remote-rgb").screenshot(path=str(out.with_suffix(".canvas.png")), timeout=3000)
            data.update(mode=args.mode, scene=args.scene, portal=args.portal, fragmentKiB=args.fragment, reference=args.reference,
                        paths=args.paths, sampleTwice=args.sample_twice)
            if args.portal_port:
                data["loopbackPlayerSha256"] = args.player_hashes
            if args.mode == "rgb" and data["done"] and not data["error"]:
                shot = out.with_suffix(".png")
                if args.portal:
                    shot = out.with_suffix(".canvas.png")
                    page.locator("#remote-rgb").screenshot(path=str(shot), timeout=3000)
                with Image.open(shot) as image:
                    marker = sum(int(image.getpixel((24+16*i, 24))[0] > 127) << i for i in range(16))
                data["screenshotMaxError"] = verify_rgb_capture(
                    shot, args.scene, {"changes": [[marker, 0]], "replies": data.get("replies", [])})
                data["screenshotFrame"] = marker
            rows = data["observations"]
            if len(rows) >= 2:
                start = rows[0][1] + 1000
                rows = [(i, t) for i, t in rows if start <= t < start + 8000]
            gaps = [t - a for (_, a), (_, t) in zip(rows, rows[1:])]
            data["summary"] = dict(mode=args.mode, scene=args.scene, paths=args.paths, done=data["done"],
                                   error=data["error"], fps=len(rows) / 8 if args.mode == "rgb" else None,
                                   gap95=p95(gaps) if gaps else None, screenshotMaxError=data.get("screenshotMaxError"),
                                   fallback=data["fallback"], channels=data["channels"])
            if args.mode == "rgb" and gaps:
                if args.echo:
                    probes = dict(data["probes"])
                    replies = data["replies"]
                    complete = list(probes) == [i for i, _ in replies] == list(range(1, 61))
                    latency = [t - probes[i] for i, t in replies if i in probes]
                    data["summary"].update(echoes=len(replies), echo95=p95(latency) if latency else None,
                                           echoPass=complete and min(latency) >= 0 and p95(latency) <= 50)
                data["summary"].update(firstId=rows[0][0], lastId=rows[-1][0],
                                       missing=rows[-1][0]-rows[0][0]+1-len(rows), maxGap=max(gaps))
                if args.portal:
                    ticks = [t for t in data["vsync"] if start <= t < start + 8000]
                    puts = [(a, b) for a, b in data["submissions"] if start <= b < start + 8000]
                    if len(puts) > 1 and len(ticks) > 1:
                        data["summary"].update(
                            refreshHz=len(ticks)/8, raf95=p95([b-a for a, b in zip(ticks, ticks[1:])]),
                            put95=p95([b-a for a, b in puts]),
                            submitGap95=p95([d-b for (_, b), (_, d) in zip(puts, puts[1:])]))
            if args.portal and args.mode in ("freecad", "rgb", "charmap"):
                if data.get("focusChanges"):
                    changes = data["focusChanges"]
                    data["summary"].update(tab_stats(changes, len(changes), False))
                attrs = page.evaluate("""() => document.getElementById('remote-rgb')
                    ?.getContext('2d')?.getContextAttributes?.() ?? null""")
                data["summary"]["canvasAttributes"] = attrs
                if args.cpu_canvas and not (attrs and attrs["willReadFrequently"] and not attrs["alpha"]):
                    data["error"] = data["summary"]["error"] = data["error"] or "Software canvas request not applied"
            data["summary"]["rgbStopBeforeClose"] = rgb_stop.copy()
            page.evaluate("peer.close()")
            send({"type": "stop"})
            code = process.wait(timeout=6)
            reader.join(timeout=2)
            data["summary"]["rgbStop"] = rgb_stop
            data["summary"]["wgcReopenMs"] = reopen_ms
            data["summary"]["interruptedAtAck"] = interruptions
            if args.mode == "freecad":
                data["summary"].update(nativeSize=data.get("nativeSize"), fullReference=args.full_reference or args.full_capture,
                                       fullCapture=args.full_capture,
                                       rectangularClient=args.rectangular_client,
                                       mesaThreads=None if args.warp else args.mesa_threads,
                                       cadRenderer="d3d12-warp" if args.warp else "llvmpipe", model=args.cad_model,
                                       redraw=args.redraw, fastTimer=args.fast_timer)
                data["totals"] = dict(captures=len(captures), encoded=len(encoded), sent=len(writes),
                                      acknowledgements=len(acks), unconfirmed=len(writes)-len(acks), **counts)
                print("Whole session counts", data["totals"], flush=True)
                if rotating:
                    data["ready"] = ready
                    report = cad / "rotate.json"
                    if report.exists():
                        data["rotation"] = json.loads(report.read_text(encoding="utf-8"))
                        data["summary"]["commandsHz"] = round(data["rotation"]["effective_fps"], 2)
                    if args.baseline:
                        data["baseline"] = json.loads((cad / "baseline.json").read_text(encoding="utf-8"))
                        data["summary"]["baselineHz"] = round(data["baseline"]["effective_fps"], 2)
                    if args.trace_draws:
                        for name in ("baseline", "rotation"):
                            if name in data:
                                run = data[name]
                                swaps = cad / (run["id"] + "-swaps.json")
                                events = json.loads(swaps.read_text(encoding="utf-8"))
                                stats = viewport_stats(run, events, args.swap_paced)
                                data["summary"].update({name + key: v for key, v in stats.items()})
                                if name == "rotation":
                                    source, data["viewportWindows"] = measure_timestamps(events["swaps_ms"], args.cad_seconds)
                                    data["summary"].update(viewportFps=source["visualFps"],
                                                           viewportGap95=source["visualGap95"],
                                                           viewportFailedWindows=source["failedWindows"])
                    data["summary"]["swapPaced"] = args.swap_paced
                    metrics, data["motionWindows"] = measure_rotation(data["motion"], args.cad_seconds)
                    samples = data["readbackMs"]
                    data["summary"].update(onSubmission=args.on_submission, readbacks=len(samples),
                                           gridChecks=data["gridChecks"], gridProbe=args.grid_probe,
                                           idlePolls=data["unchangedPolls"], readbackTotalMs=round(sum(samples), 2),
                                           readback95=p95(samples) if samples else None)
                    data["summary"].update(metrics)
                    if args.cad_quality:
                        checks, quality = motion_quality(data["motion"], data["motionFrames"],
                                                         data.pop("motionImages", []), cad, args.cad_seconds)
                        data["motionQuality"] = checks
                        data["summary"].update(quality, rotationPass=False)
                    if args.cad_tabs:
                        report = cad / "rotate-tabs.json"
                        report = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else {}
                        data["tabReplies"] = tab_replies
                        data["summary"]["tabError"] = tab_error
                        data["summary"].update(tab_stats(tab_replies, report.get("received", 0), True))
                        phases = tab_phases(tab_replies, tab_inputs, report.get("timings", []), tab_pictures)
                        data["tabPhasesMs"] = phases
                        data["summary"]["tabPhase95"] = [p95(column) for column in zip(*phases)]
                        if phases:
                            data["summary"]["tabToCapture95"] = p95([sum(row[:3]) for row in phases])
                            data["summary"]["tabToSend95"] = p95([sum(row) for row in phases])
                        if args.wgc:
                            detail, swaps, stats = wgc_tab_phases(
                                tab_replies, report.get("timings", []), tab_pictures, wgc_frames,
                                report.get("next_swap_us", []))
                            data["tabWgcPhasesMs"] = detail
                            data["tabSwapPhasesMs"] = swaps
                            data["summary"].update(stats)
                            if stats["tabWgcSamples"] != 60 or stats["tabWgcReversed"]:
                                data["summary"]["tabPass"] = False
                        if not phases or tab_error:
                            data["summary"]["tabPass"] = False
                    if args.interrupt_wgc:
                        data["summary"]["rotationPass"] = False
                        data["recoveryEvents"] = recovery_events
                        result = recovery_stats(data["motion"], data["motionFrames"], recovery_events)
                        result["recoveryPass"] = (result["recoveryPass"] and metrics["trailingMs"] < 100
                                                  and not data["summary"]["rgbStopBeforeClose"])
                        data["summary"].update(result)
                    if (not metrics["visualGap95"] or not data["done"] or data["error"] or data["summary"]["rgbStopBeforeClose"]
                            or (args.grid_probe and data["gridChecks"] < 4)
                            or data.get("rotation", {}).get("elapsed_s", 0) < args.cad_seconds + 2):
                        data["summary"]["rotationPass"] = False
                        data["error"] = data["summary"]["error"] = data["error"] or "No verified FreeCAD rotation"
                        if args.cad_quality:
                            data["summary"]["qualityPass"] = False
            if args.mode in ("charmap", "freecad") and data["done"] and not code and not data["error"]:
                raw = out.with_suffix(".bgra").read_bytes()
                size = (int.from_bytes(raw[:4], "little"), int.from_bytes(raw[4:8], "little"))
                source = Image.frombytes("RGB", size, raw[8:], "raw", "BGRX")
                with Image.open(out.with_suffix(".canvas.png")) as shot:
                    if size != shot.size or list(size) != data["nativeSize"]:
                        raise ValueError(f"Source {size}, canvas {data['nativeSize']}, screenshot {shot.size}")
                    error = ImageChops.difference(shot.convert("RGB"), source)
                peak = max(hi for _, hi in error.getextrema())
                data["summary"].update(nativeSize=size, screenshotMaxError=peak)
                if peak > 2 or source.convert("L").getextrema()[1] - source.convert("L").getextrema()[0] < 128:
                    data["error"] = data["summary"]["error"] = "Incorrect or blank application image"
                    if args.cad_quality:
                        data["summary"]["qualityPass"] = False
            if args.mode == "rgb" and gaps:
                span = set(range(rows[0][0], rows[-1][0]+1))
                drawn = {i for i, _ in draws} & span
                read_ids = set(captures) & span
                encoded_ids = set(encoded.values()) & span
                sent = {encoded.get(r[0]) for r in writes} & span
                seen = {i for i, _ in rows}
                data.update(draws=draws, captures=captures, encoded=encoded)
                data["summary"].update(sourceSkipped=len(span-drawn), missedRead=len(drawn-read_ids),
                                       missedEncode=len(read_ids-encoded_ids), missedSend=len(encoded_ids-sent),
                                       missedCanvas=len(sent-seen))
                if not seen <= sent <= encoded_ids <= read_ids <= drawn:
                    data["error"] = data["summary"]["error"] = "Inconsistent marker trace"
                if args.echo:
                    data["echoDraws"] = echo_draws
                    displayed = dict(data["replies"])
                    browser = []
                    for number, marker, index in data["replyFrames"]:
                        if not 0 <= index < len(data["rgbTiming"]):
                            raise RuntimeError("Missing echo submission")
                        row = data["rgbTiming"][index]
                        if encoded.get(row[0]) != marker:
                            raise RuntimeError("Echo marker and canvas submission disagree")
                        browser.append((row[7] - row[1], displayed[number] - row[7]))
                    if [r[0] for r in echo_draws] != list(range(1, 61)) or len(browser) != 60:
                        data["summary"]["echoPass"] = False
                    else:
                        data["summary"].update(echoApp95=p95([r[2] for r in echo_draws]),
                                               echoBrowser95=p95([r[0] for r in browser]),
                                               echoObserve95=p95([r[1] for r in browser]))
            if writes:
                measured = [row + [acks[row[0]]] for row in writes if row[0] in acks]
                data["confirmedFramesUs"] = measured
                if measured:
                    data["summary"]["payloadMedian"] = sorted(r[1] for r in measured)[len(measured)//2]
                    labels = ["capture", "rawQueue", "encode", "sendQueue", "write", "writeToAck"]
                    data["summary"].update({label + "95": p95([r[i]/1000 for r in measured])
                                            for i, label in enumerate(labels, start=2)})
                    data["summary"]["confirmed"] = len(measured)
            data["summary"]["referenceAccepted"] = negotiation
            data["summary"].update(dualOffered=args.dual, paths=data.get("openedPaths", 1),
                                   extraMessages=data.get("extraMessages", 0))
            if args.mode == "idle-switch":
                data["summary"].update(secondaryDropped=data.get("secondaryDropped", False),
                                       fallbackMs=data.get("fallbackMs"))
            data["summary"]["stableDcExperiment"] = args.stable_dc
            data["summary"]["appCpuSets"] = cpu_sets
            data["summary"]["appPower"] = power
            data["summary"]["agentPower"] = agent_power
            data["summary"]["wgc"] = wgc
            if args.wgc:
                data["summary"]["wgcClocks"] = [c[:2] for c in clocks]
                data["summary"]["wgcBuffers"] = [c[2] for c in clocks]
                data["summary"]["wgcLayouts"] = layouts
                data["wgcIntervalsMs"] = wgc_gaps
                if frame_ages:
                    data["wgcAgeMs"] = frame_ages
                    data["summary"]["wgcAge95"] = p95(frame_ages)
                data["summary"]["wgcGap95"] = p95(wgc_gaps) if wgc_gaps else None
                data["summary"]["wgcGapSamples"] = len(wgc_gaps)
                data["summary"]["sampleTwice"] = args.sample_twice
            data["summary"]["squareFixture"] = args.square_fixture
            data["summary"]["captureSetting"] = env["PORTAL_STREAM_RGB_CAPTURE"]
            data["summary"]["timingOverride"] = timing_override
            immediate = page.evaluate("window.testImmediatePaint === true") if args.portal else False
            if immediate != args.immediate_paint:
                raise RuntimeError("Playback experiment did not load")
            data["summary"]["immediatePaint"] = immediate
            direct = page.evaluate("window.testDirectRgb === true") if args.portal else False
            if direct != args.direct_rgb:
                raise RuntimeError("Direct RGB experiment did not load")
            data["summary"]["directRgb"] = direct
            bitmaps = data.get("bitmapFrames", 0)
            if args.bitmap_rgb and (not bitmaps or bitmaps != len(data["submissions"])):
                raise RuntimeError("Bitmap path did not present every submitted frame")
            data["summary"]["bitmapFrames"] = bitmaps
            timings = data.get("rgbTiming", [])
            if timings:
                for label, a, b in (("direct" if direct else "worker", 1, 2), ("paintWait", 2, 6),
                                    ("paint", 6, 7), ("browser", 1, 7)):
                    data["summary"][label + "95"] = p95([t[b] - t[a] for t in timings])
                for i, label in enumerate(("unpack", "decode", "bitmap" if bitmaps else "pixelCopy"), 3):
                    data["summary"][label + "95"] = p95([t[i] for t in timings])
                data["summary"]["surfaceWait95" if direct else "dispatch95"] = p95(
                    [t[2]-t[1]-sum(t[3:6]) for t in timings])
                if len(timings) != len(data["submissions"]) or any(
                        b[0] <= a[0] for a, b in zip(timings, timings[1:])):
                    raise RuntimeError("RGB timing trace does not match submitted frames")
            if bounds:
                data["windowTrace"] = bounds
                print("Last window samples", bounds[-6:], flush=True)
            out.with_suffix(".json").write_text(json.dumps(data), encoding="utf-8")
            print(out.name, data["summary"], flush=True)
            if code != 0 or reader.is_alive() or data["error"] or not data["done"]:
                raise RuntimeError("local WebRTC peer test failed")
            if not {"input-reliable", "input-unreliable"} <= set(data["channels"]):
                raise RuntimeError("Missing input channels")
            dual_expected = args.dual and not args.old_decoder and args.mode != "decline"
            if data.get("openedPaths", 1) != (2 if dual_expected else args.paths):
                raise RuntimeError("Missing WebRTC paths")
            if dual_expected and not data.get("extraMessages"):
                raise RuntimeError("No media on the negotiated second path")
            if args.drop_secondary != data.get("secondaryDropped", False):
                raise RuntimeError("Secondary path disconnect not exercised")
            if ("portal-rgb-v1" in data["channels"]) != (args.mode != "legacy"):
                raise RuntimeError("Unexpected RGB channel negotiation")
            if args.mode not in ("legacy", "decline") and negotiation != [args.reference and not args.old_decoder]:
                raise RuntimeError("Unexpected reference negotiation")
            if args.wgc != bool(wgc):
                raise RuntimeError("WGC path not exercised as requested")
            if args.performance_cores != bool(cpu_sets):
                raise RuntimeError("Application CPU sets not verified")
            if args.high_qos and (len(power) != 3 or any(not (c & 1) or (s & 1) for c,s in power[1:])):
                raise RuntimeError("Fixture execution speed setting not verified")
            if args.agent_qos and (len(agent_power) != 3 or any(not (c & 1) or (s & 1) for c,s in agent_power[1:])):
                raise RuntimeError("Agent execution speed setting not verified")
            if args.wgc and (not clocks or any(bool(e) != args.wgc_events or buffers != (1 if args.wgc_one_buffer else 2)
                             or (args.wgc_immediate and interval != 0) for e, interval, buffers in clocks)):
                raise RuntimeError("WGC timing mode not applied")
            if data["fallback"] != (args.mode in ("switch", "decline", "delayed", "idle-switch")):
                raise RuntimeError("Unexpected H.264 fallback state")
            gate = "qualityPass" if args.cad_quality else "recoveryPass" if args.interrupt_wgc else "rotationPass"
            if args.mode == "freecad" and (not rotating or not data["summary"].get(gate, False)):
                raise SystemExit(2)
            if args.focus_test and args.focus_samples == 60 and not data["summary"].get("tabPass"):
                raise SystemExit(2)
            if args.cad_tabs and not data["summary"].get("tabPass"):
                raise SystemExit(2)
            if args.mode in ("layers", "restore") and not (dialog_closed and data["popup"] and data["restored"]):
                raise RuntimeError("Missing popup lifecycle")
            if args.mode == "rgb" and (len(rows) < 480 or not gaps or p95(gaps) > 20
                                       or data["summary"]["missing"] or not data["summary"].get("echoPass", True)):
                raise SystemExit(2)
        finally:
            if process.poll() is None:
                # EOF lets the fixture release its own application even on a failed assertion.
                process.stdin.close()
                try:
                    process.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("--mode", choices=("rgb", "legacy", "decline", "switch", "idle-switch", *WINDOW_TRANSITIONS, "charmap", "freecad"), default="rgb")
    renderer = parser.add_mutually_exclusive_group()
    renderer.add_argument("--mesa-threads", type=int, choices=range(1, 33), default=4)
    renderer.add_argument("--warp", action="store_true", help="Request software D3D12 for the test application")
    parser.add_argument("--full-reference", action="store_true", help="Use PrintWindow full content for the still reference only")
    parser.add_argument("--full-capture", action="store_true", help="Test full content PrintWindow for GDI streaming and reference")
    parser.add_argument("--rectangular-client", action="store_true", help="Use the Agent's reversible WGC corner preference")
    parser.add_argument("--cad-model", choices=("mesh", "brep"), default="mesh")
    parser.add_argument("--cad-seconds", type=int, default=8, help="Measured movement, 8 to 1800 seconds")
    parser.add_argument("--on-submission", action="store_true", help="Skip repeated reads of an untouched CAD canvas")
    parser.add_argument("--grid-probe", action="store_true", help="Read the existing CAD sample grid with periodic exact verification")
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--fast-timer", action="store_true")
    parser.add_argument("--redraw", action="store_true")
    parser.add_argument("--trace-draws", action="store_true")
    parser.add_argument("--swap-paced", action="store_true", help="Wait for actual viewport swaps between CAD requests")
    parser.add_argument("--reference", action="store_true")
    parser.add_argument("--old-decoder", action="store_true")
    parser.add_argument("--stable-dc", action="store_true")
    parser.add_argument("--wgc", action="store_true")
    parser.add_argument("--interrupt-wgc", action="store_true", help="Close one active WGC session to test recovery, not performance")
    parser.add_argument("--wgc-events", action="store_true")
    parser.add_argument("--wgc-one-buffer", action="store_true", help="Test one WGC surface instead of two")
    parser.add_argument("--performance-cores", action="store_true")
    parser.add_argument("--high-qos", action="store_true")
    parser.add_argument("--agent-qos", action="store_true")
    parser.add_argument("--immediate-paint", action="store_true")
    parser.add_argument("--direct-rgb", action="store_true")
    parser.add_argument("--cpu-canvas", action="store_true", help="Request CPU-friendly 2D canvas storage for the comparison")
    parser.add_argument("--bitmap-rgb", action="store_true")
    parser.add_argument("--wgc-immediate", action="store_true")
    parser.add_argument("--square-fixture", action="store_true")
    parser.add_argument("--check-reference", action="store_true")
    parser.add_argument("--scene", choices=("gui", "field"), default="gui")
    parser.add_argument("--portal", action="store_true",
                        help="Use the portal player with a local test peer, not a remote session")
    parser.add_argument("--allow-local-freecad", action="store_true",
                        help="Explicitly allow the test peer to launch FreeCAD on this computer")
    parser.add_argument("--echo", action="store_true")
    parser.add_argument("--sample-twice", action="store_true")
    parser.add_argument("--focus-test", action="store_true")
    parser.add_argument("--focus-samples", choices=(2, 60), type=int, default=2)
    parser.add_argument("--cad-tabs", action="store_true", help="Send 60 guarded Tab events to the isolated rotating CAD fixture")
    parser.add_argument("--fragment", type=int, choices=(16, 60), default=16)
    parser.add_argument("--paths", type=int, choices=(1, 2, 4), default=1)
    parser.add_argument("--dual", action="store_true", help="Negotiate the portal dual-path transport")
    parser.add_argument("--drop-secondary", action="store_true", help="Close the second path while the app is idle")
    parser.add_argument("--cad-quality", action="store_true", help="Compare moving RGB images, separate from FPS tests")
    parser.add_argument("--portal-port", type=int, help="Load the unmodified player bundle from an isolated loopback server")
    args = parser.parse_args()
    try:
        check_local_fixture(args)
    except ValueError as error:
        parser.error(str(error))
    if args.portal_port is not None and (not args.portal or not 1 <= args.portal_port <= 65535 or
            args.check_reference or args.old_decoder or args.immediate_paint or args.direct_rgb or
            args.bitmap_rgb or args.cpu_canvas or args.mode == "decline"):
        parser.error("--portal-port requires --portal without player replacements")
    if args.cad_quality and (not args.portal or args.mode != "freecad" or args.cad_seconds != 8 or
                             args.interrupt_wgc or args.cad_tabs or args.baseline):
        parser.error("--cad-quality requires an isolated 8 second portal FreeCAD run")
    if args.cad_tabs and (args.mode != "freecad" or args.interrupt_wgc or args.baseline):
        parser.error("--cad-tabs requires an uninterrupted FreeCAD test without a baseline")
    if args.focus_samples != 2 and not args.focus_test:
        parser.error("--focus-samples requires --focus-test")
    if args.interrupt_wgc and (not args.wgc or args.mode != "freecad" or not args.wgc_events):
        parser.error("--interrupt-wgc requires event-driven WGC in a FreeCAD test")
    if args.rectangular_client and (not args.wgc or args.square_fixture or args.mode not in ("freecad", "charmap")):
        parser.error("--rectangular-client needs a WGC application without --square-fixture")
    if args.full_reference and (args.mode != "freecad" or not args.wgc):
        parser.error("--full-reference requires a FreeCAD WGC test")
    if args.full_capture and (args.wgc or args.mode != "freecad"):
        parser.error("--full-capture requires a FreeCAD GDI test")
    if args.warp and args.mode != "freecad":
        parser.error("--warp requires --mode freecad")
    if args.swap_paced and (args.mode != "freecad" or not args.trace_draws or not args.fast_timer or args.redraw):
        parser.error("--swap-paced requires --mode freecad --trace-draws --fast-timer without --redraw")
    if args.dual and (not args.portal or args.paths != 1 or not args.reference or args.mode == "legacy"):
        parser.error("--dual requires --portal --reference and no lab path override")
    if args.drop_secondary and (not args.dual or args.mode != "idle-switch" or args.old_decoder):
        parser.error("--drop-secondary requires --dual --mode idle-switch and a current decoder")
    if args.on_submission and args.mode != "freecad":
        parser.error("--on-submission is only for FreeCAD canvas observation")
    if args.grid_probe and args.mode != "freecad":
        parser.error("--grid-probe is only for FreeCAD canvas observation")
    if not 8 <= args.cad_seconds <= 1800 or (args.cad_seconds != 8 and args.mode != "freecad"):
        parser.error("--cad-seconds requires FreeCAD and 8 to 1800 seconds")
    if args.cpu_canvas and (not args.portal or args.mode not in ("freecad", "rgb", "charmap")):
        parser.error("--cpu-canvas requires a portal drawing or application test")
    if args.immediate_paint and not args.portal:
        parser.error("--immediate-paint requires --portal")
    if args.direct_rgb and (not args.portal or args.old_decoder or args.mode in ("legacy", "decline")):
        parser.error("--direct-rgb requires portal RGB with the current decoder")
    if args.bitmap_rgb and (not args.portal or args.direct_rgb or args.old_decoder or args.mode in ("legacy", "decline")):
        parser.error("--bitmap-rgb requires the current portal RGB worker")
    if args.high_qos and args.mode != "freecad":
        parser.error("--high-qos requires a disposable application fixture")
    if (args.wgc_events or args.wgc_immediate or args.wgc_one_buffer) and not args.wgc:
        parser.error("WGC timing flags require --wgc")
    if args.wgc_events and args.sample_twice:
        parser.error("Event-driven capture does not use timed sampling")
    if args.square_fixture and (not args.wgc or args.mode not in ("freecad", "charmap")):
        parser.error("--square-fixture requires a disposable WGC application")
    if args.wgc and (args.stable_dc or args.mode not in ("freecad", "rgb", "charmap", "idle-switch", *WINDOW_TRANSITIONS)):
        parser.error("--wgc requires a supported window fixture without --stable-dc")
    if args.old_decoder and not (args.portal and args.reference):
        parser.error("--old-decoder requires --portal --reference")
    if args.focus_test and args.mode != "charmap":
        parser.error("--focus-test is limited to the disposable Character Map instance")
    if args.echo and (not args.portal or args.mode != "rgb"):
        parser.error("--echo requires --portal --mode rgb")
    if args.paths > 1 and (not args.portal or args.mode not in ("rgb", "layers", "switch", "freecad")):
        parser.error("Multi-peer experiment requires --portal and RGB playback")
    if args.mode in (*WINDOW_TRANSITIONS, "charmap", "freecad", "idle-switch") and not args.portal:
        parser.error("Window tests require --portal")
    if args.portal_port:
        args.player_hashes = verify_player(args.portal_port, HERE.parents[1] / "frontend")
    else:
        for name in ("stream-rgb.js", "stream-rgb-worker.js", "rgb-lz4.js", "rgb-lz4.wasm"):
            FILES["/js/" + name] = (HERE.parents[1] / "frontend/js" / name).resolve(strict=True)
    with ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler) as server, sync_playwright() as pw:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            browser = pw.chromium.launch(channel="msedge", headless=False, args=["--force-device-scale-factor=1"])
            page = browser.new_page(viewport={"width": 1920, "height": 1080})
            page.on("pageerror", lambda e: print("page error:", e))
            origin = f"http://127.0.0.1:{args.portal_port or server.server_port}"
            if args.check_reference:
                for name in ("key", "delta", "wrong", "refresh", "refreshed"):
                    file = name + ".rgbpkt"
                    FILES["/" + file] = (LAB / "wasm" / file).resolve(strict=True)
                page.goto(origin + "/")
                result = page.evaluate((HERE / "reference-check.js").read_text(encoding="utf-8"))
                print(result, flush=True)
                return
            if args.portal:
                web = HERE.parents[1] / "frontend"
                if not args.portal_port:
                    page.route(origin + "/stream.html?*", lambda r: r.fulfill(
                        path=web / "stream.html", content_type="text/html; charset=utf-8"))
                    page.route(origin + "/js/stream-client.js?*", lambda r: r.fulfill(
                        path=web / "js/stream-client.js", content_type="text/javascript"))
                    FILES["/js/portal-session-control.js"] = web / "js/portal-session-control.js"
                page.route(origin + "/api/webrtc/sessions/synthetic/bootstrap", lambda r: r.fulfill(json={
                    "tier": "CPU_WARP_SOFT", "ice_servers": [], "ice_timeout_seconds": 8,
                    "app_launch": {"app_name": "RGB Test", "allow_guac_fallback": False}}))
                if args.mode == "decline":
                    page.route(origin + "/js/rgb-lz4.wasm", lambda r: r.fulfill(status=404))
                if args.immediate_paint or args.direct_rgb or args.bitmap_rgb or args.cpu_canvas:
                    player = (web / "js/stream-rgb.js").read_text(encoding="utf-8")
                    edits = {}
                    if args.cpu_canvas:
                        edits["canvas.getContext('2d', {alpha: false})"] = (
                            "canvas.getContext('2d', {alpha: false, willReadFrequently: true})")
                    if args.immediate_paint:
                        edits["const due = playbackClock();"] = "const due = now => now; window.testImmediatePaint = true;"
                    if args.bitmap_rgb:
                        edits.update({
                            "new ArrayBuffer(1920 * 1080 * 4), new ArrayBuffer(1920 * 1080 * 4)": "null, null",
                            "worker.postMessage({packet, buffer}, [packet, buffer]);": "worker.postMessage({packet}, [packet]);",
                            "ctx.putImageData(new ImageData(new Uint8ClampedArray(data.buffer), 1920, 1080), 0, 0);":
                                "try { ctx.drawImage(data.bitmap, 0, 0); } finally { data.bitmap.close(); }",
                            "decoded.length = 0;": "for (const item of decoded) item.data.bitmap.close(); decoded.length = 0;",
                        })
                        original = (web / "js/stream-rgb-worker.js").read_text(encoding="utf-8")
                        start = original.index("new Uint8Array(buffer).set(rgba);")
                        end = original.index("    } catch (e)", start)
                        variant = (original[:start] + "await deliverBitmap(id, started, unpacked, decoded);\n" +
                                   original[end:] + "\n" + (HERE / "bitmap-rgb.js").read_text(encoding="utf-8"))
                        page.route(origin + "/js/stream-rgb-worker.js", lambda r: r.fulfill(
                            body=variant, content_type="text/javascript"))
                    if args.direct_rgb:
                        edits.update({
                            "new Worker('/js/stream-rgb-worker.js')": "window.createDirectRgb(window.testDecoded)",
                            "new ArrayBuffer(1920 * 1080 * 4), new ArrayBuffer(1920 * 1080 * 4)": "null, null",
                            "new ImageData(new Uint8ClampedArray(data.buffer), 1920, 1080)": "data.image",
                            "free.push(data.buffer);": "free.push(null); worker.release();",
                        })
                    for marker, replacement in edits.items():
                        if player.count(marker) != 1:
                            raise RuntimeError(f"Player control not found: {marker}")
                        player = player.replace(marker, replacement)
                    page.route(origin + "/js/stream-rgb.js", lambda r: r.fulfill(
                        body=player, content_type="text/javascript"))
                if args.old_decoder:
                    worker = (web / "js/stream-rgb-worker.js").read_text(encoding="utf-8")
                    # Simulate a cached worker which can only advertise the original ready message.
                    legacy = worker.replace("reference: typeof wasm._rgb_read_reference === 'function'", "reference: false")
                    if worker == legacy:
                        raise RuntimeError("Cannot emulate the legacy ready message")
                    page.route(origin + "/js/stream-rgb-worker.js", lambda r: r.fulfill(
                        body=legacy, content_type="text/javascript"))
                script = (HERE / "portal-peer.js").read_text(encoding="utf-8")
                if args.direct_rgb:
                    script = (HERE / "direct-rgb.js").read_text(encoding="utf-8") + "\n" + script
                if args.paths > 1:
                    script = (HERE / "parallel-peer.js").read_text(encoding="utf-8") + "\n" + script
                page.add_init_script(script=script)
                page.goto(origin + "/stream.html?session_id=synthetic")
                page.wait_for_function("!!window.peer", timeout=5000)
                # Leave the original toolbar in place above the unscaled application.
                bar = page.evaluate("innerHeight - document.querySelector('#stage').clientHeight")
                page.set_viewport_size({"width": 1920, "height": 1080 + bar})
            else:
                page.goto(origin + "/")
            test_peer(args, page)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
