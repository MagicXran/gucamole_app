"""Standalone helpers for an already connected Playwright page. No portal login data.

Pass the player frame and its RTCPeerConnection JSHandle. The caller must verify
the intended test model, camera and viewport before moving the pointer.
"""
import math
import time

START = """() => {
    const video = document.querySelector('video');
    if (!video?.videoWidth) throw Error('No decoded video');
    const canvas = document.createElement('canvas');
    canvas.width = 180;
    canvas.height = 110;
    const ctx = canvas.getContext('2d', {willReadFrequently: true});
    const frames = window.frameProbe = [];
    let last;
    function sample(t, meta) {
        if (window.frameProbe !== frames) return;
        ctx.drawImage(video, 0, 0, 180, 110);
        const pixels = ctx.getImageData(0, 0, 180, 110).data;
        let changed = 0;
        if (last) {
            for (let i = 1; i < pixels.length; i += 4) {
                if (Math.abs(pixels[i] - last[i]) > 12) changed++;
            }
        }
        frames.push([Date.now(), meta.width, meta.height, changed]);
        last = pixels;
        video.requestVideoFrameCallback(sample);
    }
    video.requestVideoFrameCallback(sample);
}"""

STATS = """async pc => {
    for (const r of (await pc.getStats()).values()) {
        if (r.type === 'inbound-rtp' && r.kind === 'video') {
            return [Date.now(), r.framesDecoded, r.frameWidth, r.frameHeight,
                    r.packetsLost, r.bytesReceived, r.jitterBufferDelay,
                    r.jitterBufferEmittedCount, r.totalDecodeTime, r.framesDropped];
        }
    }
    throw Error('No inbound video stats');
}"""


def drag_probe(page, player, peer, read_camera, x=800, y=490):
    """30 s CAD rotation. Coordinates are CSS pixels in the top-level page."""
    page.mouse.move(x + 50, y + 20)
    page.wait_for_timeout(700)
    before = read_camera()
    player.evaluate(START)
    try:
        rows = [player.evaluate(STATS, peer)]
        moves = 0
        page.mouse.down(button="middle")
        try:
            page.mouse.down(button="left")
            start = time.monotonic()
            while (elapsed := time.monotonic() - start) < 30:
                page.mouse.move(x + 110 * math.sin(elapsed * 2.5), y + 80 * math.cos(elapsed * 1.8))
                moves += 1
                page.wait_for_timeout(12)
                if elapsed >= len(rows):
                    rows.append(player.evaluate(STATS, peer))
        finally:
            try:
                page.mouse.up(button="left")
            finally:
                page.mouse.up(button="middle")
        ended = player.evaluate("Date.now()")
        page.wait_for_timeout(1600)
        after = read_camera()
        return dict(moves=moves, ended=ended, stats=rows, frames=player.evaluate("window.frameProbe"),
                    rotated=before is not None and after is not None and before != after)
    finally:
        player.evaluate("delete window.frameProbe")
