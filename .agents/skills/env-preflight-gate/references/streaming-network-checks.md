# Streaming, Network & Truth-Source Checks (L3/L4)

Open this file when diagnosing FPS stalls, latency spikes, bitrate saturation, or deployment mismatches.

## 1. Network Path vs Lab LAN (L3)

- **Always measure both segments**: server-to-server LAN (e.g., `4 Gbps / 0.5 ms`) tells you nothing about end-user VPN paths (e.g., `10.58 Mbps / 24 ms`).
- **Verify dedicated vs shared exit**: if VPN throughput is shared across users, a single static bitrate cap (e.g., `6500 kbps`) allows 2 concurrent 3D spinners to saturate the link. Run a 2-user simultaneous test to prove isolation.
- **Check hidden duplicate streams**: inspect frontend DOM/network for hidden `visibility:hidden` Guacamole `iframe`s running full `1920x1080` RDP simultaneously with WebRTC.
- **Client jitter buffer**: do not hardcode `playoutDelayHint = 0` / `jitterBufferTarget = 0` on `20-30+ ms` VPNs; scale by RTT (e.g., `<3 ms -> 0`, `<15 ms -> null`, `>=20 ms -> 30 ms`, `>=80 ms -> 50 ms`).

## 2. Software Encoder & Capture Hot-Path Checks (L4)

- **OpenH264 RC frame skipping**: verify `openh264_skips` counter when RC bitrate mode is enabled (`skip_frames=true` silently drops 40%+ of active motion frames even when CPU has headroom).
- **Periodic forced IDR**: verify software GOP timers (`needs_idr`) are not forcing IDRs every `2-6 s` on clean paths (overrides `uiIntraPeriod=0`).
- **Encoder defaults**: check whether `adaptive_quantization`, `background_detection`, and Baseline `CAVLC` (`42e02a`) are left on by default; A/B test `Main/High + CABAC` and measure SSE2/AVX2 CPU cost on the real target host.
- **Check color conversion & SIMD assumptions**: do not assume unlocking `AVX2/AVX-512` speeds up custom Rust/C loops automatically — verify whether `BGRA->I420` (e.g., `fill_from_bgra`) is scalar or SIMD and whether it spawns threads per frame.
- **Dead-code check**: grep helper functions like `compute_mesa_thread_quota()` to confirm they have live call sites, not just unit tests.

## 3. Source-of-Truth & Deployment Hygiene (L4)

- Confirm **which branch / worktree** produced the live binary (avoid editing a stale repo copy while production runs a worktree release).
- Confirm whether container paths (`/app/frontend/`, `/app/config/`) are **bind mounts** or **baked into the container image**.
- Check test harness validity before citing green CI (e.g., `tests/test_file_router.py` exits on import / fails under current sync `httpx.Client` + `ASGITransport`).
- Check database runtime tables (`resource_pool`, reclaim config, `managed_reclaim_aliases` + host witness daemon) before claiming admission control or reclaim is active.
