import test from 'node:test';
import assert from 'node:assert/strict';
import { createTileReceiver, TILE_FLAG_HIDE, TILE_FLAG_KEYFRAME } from '../frontend/js/stream-tile.js';

function makeHeader(totalBytes, w, h, count, flags) {
    const ab = new ArrayBuffer(16);
    const dv = new DataView(ab);
    dv.setUint8(0, 80); // P
    dv.setUint8(1, 84); // T
    dv.setUint8(2, 76); // L
    dv.setUint8(3, 49); // 1
    dv.setUint32(4, totalBytes, true);
    dv.setUint16(8, w, true);
    dv.setUint16(10, h, true);
    dv.setUint16(12, count, true);
    dv.setUint16(14, flags, true);
    return ab;
}

test('stream-tile decodes solid, bilevel, hide, and fragmented batches', () => {
    let hidden = 0;
    const frames = [];
    const rx = createTileReceiver({
        onHide: () => { hidden++; },
        onTiles: (f) => { frames.push(f); },
    });

    rx(makeHeader(0, 1920, 1080, 0, TILE_FLAG_HIDE));
    assert.equal(hidden, 1);

    // Tile 1: full 64x64 solid (0x80 | 0, R=10, G=20, B=30) at (64, 128)
    const t1 = [64, 0, 128, 0, 0x80, 10, 20, 30];
    // Tile 2: 2x1 BiLevel (mode=1, w-1=1, h-1=0, p0=1,2,3, p1=4,5,6, bits=0b10) at (0, 0)
    const t2 = [0, 0, 0, 0, 0x01, 1, 0, 1, 2, 3, 4, 5, 6, 0x02];
    const body = new Uint8Array([...t1, ...t2]);

    rx(makeHeader(body.length, 1920, 1080, 2, TILE_FLAG_KEYFRAME));
    rx(body.slice(0, 7).buffer);
    rx(body.slice(7).buffer);

    assert.equal(frames.length, 1);
    assert.equal(frames[0].tiles.length, 2);
    assert.equal(frames[0].tiles[0].x0, 64);
    assert.equal(frames[0].tiles[0].y0, 128);
    assert.deepEqual(Array.from(frames[0].tiles[0].rgba.slice(0, 4)), [10, 20, 30, 255]);
    assert.equal(frames[0].tiles[1].w, 2);
    assert.equal(frames[0].tiles[1].h, 1);
    assert.deepEqual(Array.from(frames[0].tiles[1].rgba), [1, 2, 3, 255, 4, 5, 6, 255]);
});
