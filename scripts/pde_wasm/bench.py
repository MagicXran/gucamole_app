"""Local fixture-only JPEG XS browser benchmark; no portal or remote credentials."""
import argparse
import json
import math
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from PIL import Image
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1] / "output" / "pde-lan-1212"
PAGE = b'<!doctype html><meta charset="utf-8"><link rel="icon" href="data:,"><style>body{margin:0;overflow:hidden}canvas{display:block}</style><canvas width="1920" height="1080"></canvas><script src="bench.js"></script>'
FILES = {"/" + name: HERE / name for name in ("bench.js", "worker.js")}
FILES.update({"/" + name: LAB / "wasm" / name for name in ("xs.js", "xs.wasm")})
for scene in ("gui", "field"):
    for ext in ("raw", "jxs"):
        name = f"{scene}5.{ext}"
        FILES["/" + name] = LAB / name


class FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            payload, mime = PAGE, "text/html"
        elif self.path in FILES:
            path = FILES[self.path]
            payload = path.read_bytes()
            mime = {".js": "text/javascript", ".wasm": "application/wasm"}.get(
                path.suffix, "application/octet-stream")
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_):
        pass


def p95(series):
    return round(sorted(series)[math.ceil(len(series) * .95) - 1], 3)


def summarize(data):
    frames, events = data["frames"], data["changes"]
    ids = [f[0] for f in frames]
    seen = [e[0] for e in events]
    if (data["verified"] != 4 or len(events) < 2 or ids != sorted(set(ids))
            or seen != sorted(set(seen)) or not set(seen).issubset(ids)):
        raise ValueError("invalid frame sequence or incomplete native comparison")
    seconds = data["seconds"]
    submit = [f[1] for f in frames if f[1] < seconds * 1000]
    observed = [t for _, t in events if t < seconds * 1000]
    gaps = [b - a for a, b in zip(observed, observed[1:])]
    if not gaps:
        raise ValueError("not enough frames inside the measurement window")
    return dict(submitted=len(submit), raf=len(observed), fps=round(len(observed) / seconds, 2),
                age95=p95([t - i * 1000 / 60 for i, t in events]), stale=data["stale"],
                missed=seconds * 60 - len(observed), gap95=p95(gaps), maxGap=round(max(gaps), 2),
                **{name: p95([f[i] for f in frames]) for i, name in enumerate(
                    ["copyIn95", "decode95", "pack95", "copyOut95", "canvas95"], 2)})


def verify_screenshot(path, scene, frame):
    size = (1920, 1080)
    plane = size[0] * size[1]
    with (LAB / f"{scene}5.raw").open("rb") as src:
        src.seek((frame % 4) * 3 * plane)
        rgb = [Image.frombytes("L", size, src.read(plane)) for _ in range(3)]
    with Image.open(path) as shot:
        if shot.size != size or shot.convert("RGB").tobytes() != Image.merge("RGB", rgb).tobytes():
            raise ValueError(f"{path.name}: full viewport differs from native frame {frame % 4}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=12, choices=range(1, 1801), metavar="1..1800")
    parser.add_argument("--threads", type=int, default=8, choices=range(3, 11))
    parser.add_argument("--lanes", type=int, default=2, choices=(1, 2))
    parser.add_argument("--headed", action="store_true")
    args = parser.parse_args()
    for path in FILES.values():
        if not path.is_file():
            raise FileNotFoundError(path)
    with ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler) as server, sync_playwright() as pw:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            browser = pw.chromium.launch(channel="msedge", headless=not args.headed)
            for scene in ("gui", "field"):
                page = browser.new_page(viewport={"width": 1920, "height": 1080})
                page.on("pageerror", lambda err: print("page error:", err, flush=True))
                page.on("console", lambda msg: print(msg.text[:400], flush=True) if msg.type == "error" else None)
                page.goto(f"http://127.0.0.1:{server.server_port}/")
                opts = dict(scene=scene, seconds=args.seconds, threads=args.threads, lanes=args.lanes)
                data = page.evaluate("opts => window.runBenchmark(opts)", opts)
                data.update(opts, edge=browser.version, headed=args.headed)
                data["summary"] = summarize(data)
                tag = f"{scene}-{args.lanes}w-{args.threads}t-{args.seconds}s-" + ("visible" if args.headed else "headless")
                out = LAB / "wasm" / tag
                page.screenshot(path=str(out.with_suffix(".png")))
                verify_screenshot(out.with_suffix(".png"), scene, data["frames"][-1][0])
                data["summary"]["screenshot_match"] = True
                out.with_suffix(".json").write_text(json.dumps(data), encoding="utf-8")
                print(tag, browser.version, data["summary"], flush=True)
                page.close()
            browser.close()
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
