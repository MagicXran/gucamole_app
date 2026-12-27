import test from 'node:test';
import assert from 'node:assert/strict';
import {dualReceiver, playbackClock, receiver} from '../../frontend/js/stream-rgb.js';

test('display clock starts promptly, bounds jitter delay and recovers after idle', () => {
    const due = playbackClock();
    assert.equal(due(0), 0);
    assert.equal(due(5), 11);
    assert.equal(due(16), 22);
    assert.equal(due(41), 41);
    assert.equal(due(999), 999);
    assert.equal(due(1005), 1011);
});

test('a slow decode spends the smoothing budget without shifting the next frame', () => {
    const due = playbackClock();
    assert.equal(due(1, 0), 1);
    assert.equal(due(13, 4), 16);
    assert.equal(due(25, 10), 25);
    assert.equal(due(31, 30), 37);
    assert.equal(due(200, 180), 200);
});

test('one late frame restores pacing for the following early arrival', () => {
    const due = playbackClock();
    assert.equal(due(0), 0);
    assert.equal(due(26), 26);
    assert.ok(Math.abs(due(38) - (26 + 1000 / 60)) < 1e-6);
    assert.equal(due(40), 46);
});

test('display clock does not accumulate delay across a continuous stream', () => {
    const due = playbackClock();
    for (let tick = 0; tick < 600; tick++) {
        const now = tick * 1000 / 60;
        const target = due(now + tick % 4);
        assert.ok(Math.abs(target - now - (tick ? 4 : 0)) < 1e-6);
    }
});

function sequence(n) {
    const buffer = new ArrayBuffer(4);
    new DataView(buffer).setUint32(0, n, true);
    return buffer;
}

function header(n, w = 1920, h = 1080) {
    const buf = new ArrayBuffer(8);
    const view = new DataView(buf);
    view.setUint32(0, n, true);
    view.setUint16(4, w, true);
    view.setUint16(6, h, true);
    return buf;
}

function dualHeader(id, size = 9, w = 1920, h = 1080) {
    const bytes = new Uint8Array(12);
    bytes.set(new Uint8Array(header(size, w, h)));
    bytes.set(new Uint8Array(sequence(id)), 8);
    return bytes.buffer;
}

test('two ordered paths tolerate skew and gaps without copying into another packet', () => {
    const results = [];
    const [a, b] = dualReceiver((id, bytes, w, h) => results.push([id, [...new Uint8Array(bytes)], w, h]));
    for (const id of [3, 5]) {
        b(dualHeader(id, 9, 821, 479));
        b(Uint8Array.of(1, 2).buffer);
        b(Uint8Array.of(3, 4, id).buffer);
    }
    assert.deepEqual(results, []);
    for (const id of [3, 5]) {
        a(dualHeader(id, 9, 821, 479));
        a(sequence(id));
        assert.deepEqual(results.at(-1), [id, [id, 0, 0, 0, 1, 2, 3, 4, id], 821, 479]);
    }
    assert.equal(results.length, 2);
});

test('dual paths reject mismatched dimensions, order, length and payload IDs', () => {
    const none = () => assert.fail('unexpected picture');
    for (const bad of [dualHeader(1, 8), dualHeader(0), dualHeader(0xffffffff),
        dualHeader(1, 1458334), dualHeader(1, 9, 1921), dualHeader(1, 9, 64, 63)]) {
        assert.throws(() => dualReceiver(none)[0](bad), /Invalid dual/);
    }
    for (const bad of [dualHeader(2), dualHeader(1, 9, 800), dualHeader(1, 10)]) {
        const [a, b] = dualReceiver(none);
        a(dualHeader(1));
        assert.throws(() => b(bad), /disagree|Conflicting/);
    }
    const [a, b] = dualReceiver(none);
    a(dualHeader(1));
    a(sequence(2));
    b(dualHeader(1));
    assert.throws(() => b(new ArrayBuffer(5)), /Mismatched/);
});

test('dual paths bound missing data, fragment length and pending frames', () => {
    const [a] = dualReceiver(() => assert.fail('incomplete picture'));
    a(dualHeader(1));
    assert.throws(() => a(new ArrayBuffer(5)), /length/);
    assert.throws(() => a(new ArrayBuffer(0)), /length/);
    a(sequence(1));
    assert.throws(() => a(dualHeader(1)), /Invalid/);
    a(dualHeader(2));
    a(sequence(2));
    assert.throws(() => a(dualHeader(3)), /full/);
});

test('bounded reliable fragments deliver exact bytes, allowing skipped source IDs', () => {
    const frames = [];
    const push = receiver((id, bytes) => frames.push([id, new Uint8Array(bytes)]));
    for (const id of [1, 4]) {
        const payload = new Uint8Array(32769).fill(42);
        payload.set(new Uint8Array(sequence(id)));
        push(header(payload.length));
        push(payload.slice(0, 16384).buffer);
        push(payload.slice(16384, 32768).buffer);
        push(payload.slice(32768).buffer);
        assert.deepEqual(frames.at(-1), [id, payload]);
    }
    assert.equal(frames.length, 2);
});

test('reject non-binary data, bad header, empty, oversized and overrun fragments', () => {
    for (const value of ['text', new ArrayBuffer(5), header(8), header(1458334),
        header(10, 1921), header(10, 1919, 1081), header(10, 0, 0)]) {
        assert.throws(() => receiver(() => {})(value));
    }
    for (const n of [0, 61441, 11]) {
        const push = receiver(() => {});
        push(header(n === 61441 ? 131072 : 10));
        assert.throws(() => push(new ArrayBuffer(n)));
    }
});

test('reject reserved and repeated sequence numbers before decode', () => {
    for (const id of [0, 1, 2, 0xffffffff]) {
        const push = receiver(() => {});
        function frame(n) {
            push(header(9));
            push(sequence(n));
            push(new ArrayBuffer(5));
        }
        frame(2);
        assert.throws(() => frame(id));
    }
});

test('native sizes remain paired with their frame across resizes', () => {
    const frames = [];
    const push = receiver((id, _, w, h) => frames.push([id, w, h]));
    for (const [id, w, h] of [[1, 1297, 839], [2, 1920, 1080]]) {
        push(header(9, w, h));
        push(sequence(id));
        push(new ArrayBuffer(5));
    }
    assert.deepEqual(frames, [[1, 1297, 839], [2, 1920, 1080]]);
});

test('split channel adds no smoothing debt at 60 through 120 Hz', () => {
    for (const hz of [60, 72, 90, 120]) {
        const due = playbackClock(true);
        for (let i = 0; i < 600; i++) {
            const t = i * 1000 / hz;
            assert.equal(due(t, t - 3), t);
        }
    }
});

test('split channel separates bursts within the decode budget and recovers after idle', () => {
    const due = playbackClock(true);
    assert.equal(due(5, 0), 5);
    assert.equal(due(9, 7), 11);
    assert.equal(due(13, 8), 14);
    assert.equal(due(17, 10), 17);
    assert.equal(due(200, 191), 200);
});
