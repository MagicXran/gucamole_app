"""Local-only image quality comparison, never connects to a RemoteApp."""
from bench import FILES, HERE, LAB, FixtureHandler, ThreadingHTTPServer
import bench


def main():
    FILES.clear()
    web = HERE.parents[1] / "frontend/js"
    for name in ("stream-rgb.js", "stream-rgb-worker.js", "rgb-lz4.js", "rgb-lz4.wasm"):
        FILES["/js/" + name] = (web / name).resolve(strict=True)
    for scene in ("gui", "field"):
        for name in [scene + ".rgb", *(f"{scene}-{i}.lz4" for i in range(4))]:
            FILES["/" + name] = (LAB / name).resolve(strict=True)
    bench.PAGE = (HERE / "preview.html").read_bytes()
    with ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler) as server:
        print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
