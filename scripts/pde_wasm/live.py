"""Measure live capture -> JPEG XS -> loopback WebSocket/WebTransport -> visible Edge canvas."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from threading import Event, Thread, Timer
from PIL import Image, ImageChops
import bench
from bench import FILES, HERE, LAB, FixtureHandler, ThreadingHTTPServer, p95, sync_playwright

FILES["/receive.js"] = HERE / "receive.js"
FILES["/rgb-worker.js"] = HERE / "rgb-worker.js"


class LiveHandler(FixtureHandler):
    def do_POST(self):
        size = int(self.headers.get("Content-Length", "0"))
        if (self.path != "/results" or self.headers.get("Origin") != self.server.origin
                or not 0 < size <= 2_000_000):
            return self.send_error(400)
        self.server.result = json.loads(self.rfile.read(size))
        self.send_response(204)
        self.end_headers()
        self.server.received.set()


def standalone(server, opts):
    source = (HERE / "live.js").read_text(encoding="utf-8")
    script = f"""<script>
    ({source})({json.dumps(opts)})
       .then(r => ({{...r, ua:navigator.userAgent, viewport:[innerWidth,innerHeight,devicePixelRatio]}}))
       .catch(e => ({{error:String(e)}}))
       .then(r => fetch('/results', {{method:'POST',body:JSON.stringify(r)}}))
       .then(() => window.close());
    </script>"""
    bench.PAGE += script.encode()
    exe = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft/Edge/Application/msedge.exe"
    with tempfile.TemporaryDirectory(prefix="pde-edge-", ignore_cleanup_errors=True) as tmp:
        browser = subprocess.Popen([str(exe), "--no-first-run", "--no-default-browser-check",
                                    f"--user-data-dir={tmp}", f"--app={server.origin}/",
                                    "--force-device-scale-factor=1", "--window-position=0,0",
                                    "--window-size=2000,1200"])
        try:
            if not server.received.wait(55):
                raise TimeoutError("No Edge results")
            if "error" in server.result:
                raise RuntimeError(server.result["error"])
            return server.result
        finally:
            try:
                browser.wait(timeout=4)
            except subprocess.TimeoutExpired:
                browser.terminate()
                browser.wait(timeout=5)


def verify_rgb_capture(path, scene, data):
    frame = data["changes"][-1][0]
    reply = data["replies"][-1][0] if data["replies"] else 0
    width, height = 1920, 1080
    plane = width * height
    with (LAB / f"{scene}.rgb").open("rb") as f:
        f.seek((frame % 4) * 3 * plane)
        expected = Image.merge("RGB", [Image.frombytes("L", (width, height), f.read(plane)) for _ in range(3)])
    # Reproduce the independent window's motion and both visible counters.
    x = frame * 11 % (width - 48)
    expected.paste((56, 189, 248), (x, 0, x + 48, height))
    expected.putpixel((0, 0), (90, frame >> 8, frame & 255))
    expected.putpixel((width - 1, height - 1), (165, frame >> 8, frame & 255))
    for channel, value in enumerate((frame, reply)):
        for bit in range(16):
            left = 16 + bit * 16 + channel * 256
            v = 255 if value & (1 << bit) else 0
            expected.paste((v, v, v), (left, 16, left + 16, 32))
    with Image.open(path) as shot:
        if shot.size != expected.size:
            raise ValueError(f"Wrong screen dimensions: {shot.size}")
        error = ImageChops.difference(shot.convert("RGB"), expected)
        peak = max(hi for lo, hi in error.getextrema())
        if peak > 2:
            raise ValueError(f"Screenshot RGB error {peak} exceeds 2 for frame {frame}")
        return peak


def summarize_live(data):
    stats = data["stats"]
    samples = stats["samples"]
    if len(stats["raw"]) != stats["sent"] + stats["rawDrops"] + stats["packetDrops"]:
        raise ValueError("Capture accounting failed")
    arrivals = dict(data["arrivals"])
    if (stats["sent"] != len(arrivals) or len(data["arrivals"]) != len(arrivals)
            or [s[0] for s in samples] != list(arrivals)):
        raise ValueError("Sender and receiver disagree on frame IDs")
    if len(data["frames"]) + data["stale"] + data["dropped"] != stats["sent"]:
        raise ValueError("Incomplete decoder accounting")
    # Fixed window: exclude the first second of warmup, then count all 12 seconds.
    if not arrivals:
        raise ValueError("No frames received")
    raw_ids = {r[0] for r in stats["raw"]}
    frame_ids = {r[0] for r in data["frames"]}
    if not (set(arrivals) <= raw_ids and frame_ids <= set(arrivals)
            and {r[0] for r in data["changes"]} <= frame_ids):
        raise ValueError("Frame IDs do not match between stages")
    start = data["arrivals"][0][1] + 1000
    def within(rows):
        return [row for row in rows if start <= row[1] < start + 12000]
    visible = within(data["changes"])
    if len(visible) < 2 or data["arrivals"][-1][1] < start + 12000:
        raise ValueError("Stream ended before the end of the measurement")
    gaps = [b[1] - a[1] for a, b in zip(visible, visible[1:])]
    if any(b[0] <= a[0] for a, b in zip(visible, visible[1:])):
        raise ValueError("Repeated or reordered canvas frames")
    # Sender and browser clocks are not synchronized. Compare the same frame
    # ID range on each clock, not absolute timestamps across machines.
    def cadence(rows):
        times = [t for i, t, *_ in rows if visible[0][0] <= i <= visible[-1][0]]
        return p95([b - a for a, b in zip(times, times[1:])])
    source = stats["draws"]
    source_ids = [i for i, _ in source]
    if source_ids != sorted(set(source_ids)) or not raw_ids.issubset(source_ids):
        raise ValueError("Capture sequence disagrees with window draw trace")
    first, last = visible[0][0], visible[-1][0]
    drawn = {i for i in source_ids if first <= i <= last}
    short_pass = (data["viewportPass"] and len(visible) >= 720
                  and max(visible[0][1]-start, start+12000-visible[-1][1]) <= 20
                  and sum(t > 20 for t in gaps) <= len(gaps) * .05 and stats["invalid"] == 0)
    return dict(shortCadencePass=short_pass, viewportPass=data["viewportPass"],
                sentTotal=stats["sent"], invalid=stats["invalid"], duplicates=stats["duplicates"],
                avgBytes=round(sum(row[6] for row in samples) / len(samples)),
                drawGap95=cadence(source), sourceSkipped=last-first+1-len(drawn),
                readSkipped=len(drawn - raw_ids),
                captureGap95=cadence(stats["raw"]), sendGap95=cadence(samples),
                receiveGap95=cadence(data["arrivals"]), submitGap95=cadence(data["frames"]),
                captured=len(stats["raw"]), rawDrops=stats["rawDrops"], packetDrops=stats["packetDrops"],
                dropped=data["dropped"], stale=data["stale"], receive=len(within(data["arrivals"])),
                submit=len(within(data["frames"])), canvas=len(visible), fps=round(len(visible)/12, 3),
                read95=p95([s[2] for s in samples]), encode95=p95([s[3] for s in samples]),
                write95=p95([s[4] for s in samples]),
                decode95=p95([f[3] for f in within(data["frames"])]),
                receiveToCanvas95=p95([t-arrivals[i] for i, t in visible]),
                gap95=p95(gaps), maxGap=round(max(gaps), 3))


def run(args, server, page):
    scene, webtransport, paths = args.transport_only, args.webtransport, args.paths
    cmd = [str(args.binary.resolve(strict=True)), "--ignored", "--exact",
           "capture::window_capture_test::live_motion", "--nocapture"]
    env = {**os.environ, "PDE_TEST_ORIGIN": server.origin, "PDE_PATHS": str(paths)}
    env["PDE_LIVE_BACKGROUND"] = "1"
    env.pop("PDE_TEST_STREAM", None)
    env.pop("PDE_WEBTRANSPORT", None)
    env.pop("PDE_LIVE_SCENE", None)
    env.pop("PDE_RGB", None)
    env.pop("PDE_REUSE", None)
    if args.reuse:
        env["PDE_REUSE"] = "1"
    env.pop("PDE_LZ4", None)
    if args.lz4:
        env["PDE_LZ4"] = "1"
    env.pop("PDE_ECHO", None)
    if args.echo:
        env["PDE_ECHO"] = "1"
    if args.scene:
        env["PDE_LIVE_SCENE"] = str((LAB / f"{args.scene}.rgb").resolve(strict=True))
    if args.rgb:
        env["PDE_RGB"] = "1"
    if webtransport:
        env["PDE_WEBTRANSPORT"] = "1"
    if scene:
        env["PDE_TEST_STREAM"] = str((LAB / f"{scene}5.jxs").resolve(strict=True))
    with subprocess.Popen(cmd, env=env,
                          stdout=subprocess.PIPE, text=True) as child:
        startup = Timer(15, child.terminate)
        startup.start()
        try:
            for line in child.stdout:
                if line.startswith("PDE-LIVE "):
                    startup.cancel()
                    fields = line.split(maxsplit=2)
                    port = int(fields[1])
                    if (len(fields) == 3) != webtransport:
                        raise ValueError("Requested protocol does not match sender")
                    digest = json.loads(fields[2]) if webtransport else None
                    if webtransport and not (isinstance(digest, list) and len(digest) == 32
                            and all(type(n) is int and 0 <= n <= 255 for n in digest)):
                        raise ValueError("Invalid WebTransport certificate digest")
                    break
            else:
                feature = "xs-webtransport" if webtransport else "jpeg-xs"
                raise RuntimeError(f"No test server within 15s. Build with --features {feature}.")
            opts = {"port": port, "lanes": args.lanes, "threads": args.threads, "ipv6": "PDE_TEST_IPV6" in os.environ,
                    "rgb": args.rgb, "scene": args.scene, "echo": args.echo, "lz4": args.lz4,
                    "transportOnly": bool(scene), "digest": digest, "paths": paths}
            result = (page.evaluate((HERE / "live.js").read_text(encoding="utf-8"), opts)
                      if page else standalone(server, opts))
            if child.wait(timeout=10) != 0:
                raise RuntimeError("Live sender failed")
            return result
        finally:
            startup.cancel()
            if child.poll() is None:
                child.terminate()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("--lanes", type=int, choices=(1, 2), default=2)
    parser.add_argument("--threads", type=int, choices=range(3, 11), default=8)
    parser.add_argument("--standalone", action="store_true")
    protocol = parser.add_mutually_exclusive_group()
    protocol.add_argument("--webtransport", action="store_true")
    protocol.add_argument("--paths", type=int, choices=(1, 2, 4), default=1)
    parser.add_argument("--transport-only", choices=("gui", "field"))
    parser.add_argument("--rgb", action="store_true")
    parser.add_argument("--lz4", action="store_true")
    parser.add_argument("--reuse", action="store_true")
    parser.add_argument("--echo", action="store_true")
    parser.add_argument("--scene", choices=("gui", "field"))
    args = parser.parse_args()
    if (args.lz4 or args.reuse) and not args.rgb:
        parser.error("--lz4 and --reuse require --rgb")
    if args.echo and (args.transport_only or args.webtransport):
        parser.error("--echo requires live WebSocket mode")
    if args.transport_only and (args.scene or args.rgb):
        parser.error("--transport-only uses the pre-encoded JPEG XS samples")
    if args.rgb:
        if args.webtransport:
            parser.error("--rgb requires WebSocket")
        module = "rgb-lz4" if args.lz4 else "rgb"
        for name in (module + ".js", module + ".wasm"):
            FILES["/" + name] = (LAB / "wasm" / name).resolve(strict=True)
        if args.scene:
            for name in [f"{args.scene}.rgb", *(f"{args.scene}-{i}.pde" for i in range(4))]:
                FILES["/" + name] = (LAB / name).resolve(strict=True)
            if args.lz4:
                for i in range(4):
                    name = f"{args.scene}-{i}.lz4"
                    FILES["/" + name] = (LAB / name).resolve(strict=True)
    with ThreadingHTTPServer(("127.0.0.1", 0), LiveHandler) as server, sync_playwright() as pw:
        server.origin = f"http://127.0.0.1:{server.server_port}"
        server.received = Event()
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            page = None
            if not args.standalone:
                browser = pw.chromium.launch(channel="msedge", headless=False,
                                             args=["--force-device-scale-factor=1", "--window-size=2000,1200"])
                page = browser.new_page(viewport={"width": 1920, "height": 1080})
                page.on("pageerror", lambda err: print("page error:", err, flush=True))
                page.goto(server.origin)
            data = run(args, server, page)
            if args.rgb and args.scene and data["verified"] != 4:
                raise ValueError("Missing RGB sample verification")
            data.update(lanes=args.lanes, threads=args.threads, standalone=args.standalone,
                        reuse=args.reuse,
                        codec="rgb-predict" if args.rgb else "jpeg-xs", scene=args.scene, lz4=args.lz4,
                        ipv6="PDE_TEST_IPV6" in os.environ, paths=args.paths,
                        transport="webtransport" if args.webtransport else "websocket")
            out = LAB / "wasm" / f"live-{time.time_ns()}"
            if page:
                data["edge"] = browser.version
                page.screenshot(path=str(out.with_suffix(".png")))
                browser.close()
                if args.rgb and args.scene:
                    data["screenshotMaxError"] = verify_rgb_capture(out.with_suffix(".png"), args.scene, data)
            if args.transport_only:
                ids, times = zip(*data["arrivals"])
                if list(ids) != list(range(120)) or len(data["stats"]["writes"]) != 120 or times[-1] <= times[0]:
                    raise ValueError("Unexpected transport frame sequence")
                fps = 119000 / (times[-1] - times[0])
                data["summary"] = dict(throughputPass=fps >= 60, scene=args.transport_only, receive_fps=round(fps, 2),
                                       Mbps=round(fps*1.296*8, 2), write95=p95(data["stats"]["writes"]))
            else:
                data["summary"] = summarize_live(data)
                if args.echo:
                    probes = dict(data["probes"])
                    replies = dict(data["replies"])
                    durations = [t - probes[i] for i, t in replies.items()]
                    complete = (list(probes) == list(replies) == list(range(1, 61))
                                and len(data["replies"]) == len(data["probes"]) == 60)
                    data["summary"].update(echoes=len(durations), echo95=p95(durations) if durations else None,
                                           echoPass=complete and min(durations) >= 0
                                           and sum(t > 50 for t in durations) <= 3)
            out.with_suffix(".json").write_text(json.dumps(data), encoding="utf-8")
            print(out.name, data["summary"])
            gate = "throughputPass" if args.transport_only else "shortCadencePass"
            if not data["summary"][gate] or not data["summary"].get("echoPass", True):
                raise SystemExit(2)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
