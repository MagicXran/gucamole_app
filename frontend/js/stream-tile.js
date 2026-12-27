/**
 * Lossless 64x64 dirty-tile decoder for DataChannel `portal-tile-v1` (zero build deps).
 *
 * Wire frame format (little-endian):
 *   Header (16 B):
 *     [0..4]   magic "PTL1"
 *     [4..8]   total_bytes (u32, payload bytes following header)
 *     [8..10]  frame_w (u16)
 *     [10..12] frame_h (u16)
 *     [12..14] tile_count (u16)
 *     [14..16] flags (u16): bit0 = full keyframe, bit1 = hide tile canvas (video active)
 *   Each tile in payload:
 *     x0 (u16), y0 (u16), then `portal_tile::TileEncoder` self-framed tile bytes.
 */

export const TILE_DIM = 64;
export const TILE_FLAG_KEYFRAME = 1;
export const TILE_FLAG_HIDE = 2;
export const TILE_READY_MAGIC = 'PTL1';
const HEADER_LEN = 16;

function decodeTileBody(bytes, pos) {
    if (pos >= bytes.length) throw new Error('truncated tile tag');
    const tag = bytes[pos++];
    const mode = tag & 0x7f;
    const isFull = (tag & 0x80) !== 0;
    let w = TILE_DIM;
    let h = TILE_DIM;
    if (!isFull) {
        if (pos + 2 > bytes.length) throw new Error('truncated tile dims');
        w = bytes[pos++] + 1;
        h = bytes[pos++] + 1;
        if (w > TILE_DIM || h > TILE_DIM) throw new Error('tile dim overflow');
    }
    const count = w * h;
    const rgba = new Uint8ClampedArray(count * 4);
    const put = (i, r, g, b) => {
        const o = i * 4;
        rgba[o] = r;
        rgba[o + 1] = g;
        rgba[o + 2] = b;
        rgba[o + 3] = 255;
    };

    switch (mode) {
        case 0: { // Solid
            if (pos + 3 > bytes.length) throw new Error('truncated solid');
            const r = bytes[pos], g = bytes[pos + 1], b = bytes[pos + 2];
            pos += 3;
            for (let i = 0; i < count; i++) put(i, r, g, b);
            break;
        }
        case 1: { // BiLevel
            const bitsLen = Math.ceil(count / 8);
            if (pos + 6 + bitsLen > bytes.length) throw new Error('truncated bilevel');
            const p0r = bytes[pos], p0g = bytes[pos + 1], p0b = bytes[pos + 2];
            const p1r = bytes[pos + 3], p1g = bytes[pos + 4], p1b = bytes[pos + 5];
            pos += 6;
            for (let i = 0; i < count; i++) {
                const bit = (bytes[pos + (i >> 3)] >> (i & 7)) & 1;
                if (bit) put(i, p1r, p1g, p1b);
                else put(i, p0r, p0g, p0b);
            }
            pos += bitsLen;
            break;
        }
        case 2: { // Palette16
            if (pos >= bytes.length) throw new Error('truncated palette16 count');
            const entries = bytes[pos++] + 1;
            const idxLen = Math.ceil(count / 2);
            if (entries > 16 || pos + entries * 3 + idxLen > bytes.length) {
                throw new Error('truncated palette16');
            }
            const palStart = pos;
            pos += entries * 3;
            for (let i = 0; i < count; i++) {
                const b = bytes[pos + (i >> 1)];
                const idx = (i & 1) === 0 ? (b & 0x0f) : (b >> 4);
                if (idx >= entries) throw new Error('palette16 index OOB');
                const po = palStart + idx * 3;
                put(i, bytes[po], bytes[po + 1], bytes[po + 2]);
            }
            pos += idxLen;
            break;
        }
        case 3: { // Palette256
            if (pos >= bytes.length) throw new Error('truncated palette256 count');
            const entries = bytes[pos++] + 1;
            if (pos + entries * 3 + count > bytes.length) throw new Error('truncated palette256');
            const palStart = pos;
            pos += entries * 3;
            for (let i = 0; i < count; i++) {
                const idx = bytes[pos + i];
                if (idx >= entries) throw new Error('palette256 index OOB');
                const po = palStart + idx * 3;
                put(i, bytes[po], bytes[po + 1], bytes[po + 2]);
            }
            pos += count;
            break;
        }
        case 4: { // RgbRle
            if (pos + 2 > bytes.length) throw new Error('truncated rle len');
            const rleLen = bytes[pos] | (bytes[pos + 1] << 8);
            pos += 2;
            const end = pos + rleLen;
            if (end > bytes.length) throw new Error('truncated rle body');
            let dst = 0;
            while (pos < end) {
                const ctrl = bytes[pos++];
                if (ctrl & 0x80) {
                    const run = (ctrl & 0x7f) + 1;
                    if (pos + 3 > end || dst + run > count) throw new Error('corrupt rle run');
                    const r = bytes[pos], g = bytes[pos + 1], b = bytes[pos + 2];
                    pos += 3;
                    for (let k = 0; k < run; k++) put(dst++, r, g, b);
                } else {
                    const lit = ctrl + 1;
                    if (pos + lit * 3 > end || dst + lit > count) throw new Error('corrupt rle lit');
                    for (let k = 0; k < lit; k++) {
                        put(dst++, bytes[pos], bytes[pos + 1], bytes[pos + 2]);
                        pos += 3;
                    }
                }
            }
            if (dst !== count) throw new Error('rle pixel mismatch');
            break;
        }
        case 5: { // Raw
            if (pos + count * 3 > bytes.length) throw new Error('truncated raw tile');
            for (let i = 0; i < count; i++) {
                put(i, bytes[pos], bytes[pos + 1], bytes[pos + 2]);
                pos += 3;
            }
            break;
        }
        default:
            throw new Error(`unknown tile mode ${mode}`);
    }
    return { w, h, rgba, nextPos: pos };
}

export function decodeTileBatch(payload, frameW, frameH, tileCount) {
    const bytes = payload instanceof Uint8Array ? payload : new Uint8Array(payload);
    const tiles = [];
    let pos = 0;
    for (let t = 0; t < tileCount; t++) {
        if (pos + 4 > bytes.length) throw new Error('truncated tile coords');
        const x0 = bytes[pos] | (bytes[pos + 1] << 8);
        const y0 = bytes[pos + 2] | (bytes[pos + 3] << 8);
        pos += 4;
        const { w, h, rgba, nextPos } = decodeTileBody(bytes, pos);
        if (x0 + w > frameW || y0 + h > frameH) throw new Error('tile exceeds frame bounds');
        tiles.push({ x0, y0, w, h, rgba });
        pos = nextPos;
    }
    if (pos !== bytes.length) throw new Error('trailing tile payload bytes');
    return tiles;
}

export function createTileReceiver(handlers) {
    const onTiles = (handlers && handlers.onTiles) || function () {};
    const onHide = (handlers && handlers.onHide) || function () {};
    let header = null;
    let buf = null;
    let offset = 0;

    return data => {
        if (!(data instanceof ArrayBuffer)) throw new Error('non-binary tile data');
        if (!header) {
            if (data.byteLength !== HEADER_LEN) throw new Error('bad tile header size');
            const dv = new DataView(data);
            const magic = String.fromCharCode(dv.getUint8(0), dv.getUint8(1), dv.getUint8(2), dv.getUint8(3));
            if (magic !== TILE_READY_MAGIC) throw new Error(`bad tile magic ${magic}`);
            const totalBytes = dv.getUint32(4, true);
            const frameW = dv.getUint16(8, true);
            const frameH = dv.getUint16(10, true);
            const tileCount = dv.getUint16(12, true);
            const flags = dv.getUint16(14, true);
            if ((flags & TILE_FLAG_HIDE) !== 0) {
                onHide(frameW, frameH);
                return;
            }
            if (frameW < 64 || frameW > 3840 || frameH < 64 || frameH > 2160) {
                throw new Error('invalid tile frame dims');
            }
            if (totalBytes > 16 * 1024 * 1024) throw new Error('tile batch too large');
            if (totalBytes === 0 && tileCount === 0) {
                return;
            }
            header = { totalBytes, frameW, frameH, tileCount, flags };
            buf = new Uint8Array(totalBytes);
            offset = 0;
            return;
        }
        const chunk = new Uint8Array(data);
        if (chunk.length === 0 || offset + chunk.length > buf.length) {
            throw new Error('invalid tile fragment');
        }
        buf.set(chunk, offset);
        offset += chunk.length;
        if (offset < buf.length) return;
        const h = header;
        const payload = buf;
        header = null;
        buf = null;
        offset = 0;
        const tiles = decodeTileBatch(payload, h.frameW, h.frameH, h.tileCount);
        onTiles({ frameW: h.frameW, frameH: h.frameH, flags: h.flags, tiles, bytes: payload.length });
    };
}

export function attachTileChannel(channel, videoEl, callbacks) {
    const cb = callbacks || {};
    const parent = videoEl && videoEl.parentElement;
    if (!parent) return null;
    channel.binaryType = 'arraybuffer';
    const canvas = document.createElement('canvas');
    canvas.className = 'portal-tile-canvas';
    canvas.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;object-fit:contain;pointer-events:none;display:none;z-index:2;';
    parent.appendChild(canvas);
    const ctx = canvas.getContext('2d', { alpha: false });
    let disposed = false;

    const rx = createTileReceiver({
        onHide() {
            if (disposed) return;
            canvas.style.display = 'none';
            if (cb.onVisible) cb.onVisible(false, canvas.width, canvas.height);
        },
        onTiles(batch) {
            if (disposed) return;
            if (canvas.width !== batch.frameW || canvas.height !== batch.frameH) {
                canvas.width = batch.frameW;
                canvas.height = batch.frameH;
            }
            for (const tile of batch.tiles) {
                const img = new ImageData(tile.rgba, tile.w, tile.h);
                ctx.putImageData(img, tile.x0, tile.y0);
            }
            if (canvas.style.display !== 'block') {
                canvas.style.display = 'block';
                if (cb.onVisible) cb.onVisible(true, batch.frameW, batch.frameH);
            }
            if (cb.onFrame) cb.onFrame(batch);
        },
    });

    const sendReady = () => {
        if (!disposed && channel.readyState === 'open') {
            channel.send(new TextEncoder().encode(TILE_READY_MAGIC));
        }
    };
    channel.onmessage = ev => {
        try { rx(ev.data); } catch (err) {
            console.warn('portal-tile-v1 decode error, falling back to video:', err);
            canvas.style.display = 'none';
            channel.close();
        }
    };
    channel.onopen = sendReady;
    channel.onclose = channel.onerror = () => {
        disposed = true;
        canvas.remove();
        if (cb.onVisible) cb.onVisible(false, 0, 0);
    };
    if (channel.readyState === 'open') sendReady();

    return {
        canvas,
        dispose() {
            if (disposed) return;
            disposed = true;
            canvas.remove();
            try { channel.close(); } catch (_) {}
        },
    };
}

