import {readMotion, joinPackets} from './receive.js';
import test from 'node:test';
import assert from 'node:assert/strict';

function reader(...chunks) {
    let i = 0;
    return {async read() {
        if (i === chunks.length) return {done: true};
        const value = chunks[i++];
        if (value instanceof Error) throw value;
        return {done: false, value};
    }};
}

const payload = Buffer.alloc(1296004, 73);
const length = Buffer.alloc(4);
length.writeUInt32LE(payload.length);
const end = Buffer.alloc(4);
const report = Buffer.from('{"sent":2}');

test('split headers, merged frames and split report', async () => {
    const second = Buffer.alloc(payload.length, 81);
    const stream = Buffer.concat([length, payload, length, second, end, report]);
    const frames = [];
    const result = await readMotion(reader(stream.subarray(0, 1), stream.subarray(1, 3),
        stream.subarray(3, 9), stream.subarray(9, -11), stream.subarray(-11, -4),
        stream.subarray(-4)), data => frames.push(Buffer.from(data)));
    assert.deepEqual(frames, [payload, second]);
    assert.equal(result, report.toString());
});

test('fail closed without a complete packet, report and EOF', async () => {
    for (const chunks of [[], [length.subarray(1)], [length, payload.subarray(1)],
        [length, payload], [end], [end, report.subarray(1)], [end, Buffer.from('null')],
        [end, Buffer.alloc(524289)], [Buffer.from([255, 255, 255, 255])],
        [end, report, new Error('stream reset')]]) {
        await assert.rejects(readMotion(reader(...chunks), () => {}));
    }
});

function piece(id, index, length = 1296000) {
    const buf = new ArrayBuffer(9 + Math.floor((index + 1)*length/4) - Math.floor(index*length/4));
    new DataView(buf).setUint32(0, id, true);
    new Uint8Array(buf).fill(index, 4);
    new DataView(buf).setUint32(5, length, true);
    return buf;
}

test('variable-size RGB byte stripes preserve odd lengths', () => {
    const frames = [];
    const join = joinPackets(4, data => frames.push(data), true);
    for (const index of [2, 0, 1, 3]) join.push(piece(9, index, 813317));
    join.finish();
    assert.equal(frames[0].byteLength, 813321);
    assert.equal(new Uint8Array(frames[0]).at(-1), 3);
    join.push(piece(10, 0, 813317));
    assert.throws(() => join.push(piece(10, 1, 813318)), /Conflicting/);
});

test('join complete encoded bytes in order across time-skewed sockets', () => {
    const frames = [];
    const join = joinPackets(4, data => frames.push(Buffer.from(data)));
    for (const lane of [3, 0, 2, 1]) {
        join.push(piece(0, lane));
        join.push(piece(7, lane));
    }
    join.finish();
    assert.equal(frames.length, 2);
    for (const [i, frame] of frames.entries()) {
        assert.equal(frame.readUInt32LE(), i * 7);
        assert.equal(frame.length, payload.length);
        for (let j = 0; j < 4; ++j) {
            assert.deepEqual(frame.subarray(4 + 324000 * j, 4 + 324000 * (j + 1)), Buffer.alloc(324000, j));
        }
    }
});

test('reject corrupt, missing, repeated and excessive partial frames', () => {
    const join = joinPackets(4, () => assert.fail());
    assert.throws(() => join.push(new ArrayBuffer(4)), /size/);
    assert.throws(() => join.push(piece(1, 4)), /sequence/);
    join.push(piece(1, 0));
    assert.throws(() => join.push(piece(1, 0)), /sequence/);
    assert.throws(() => join.finish(), /Incomplete/);
    for (let id = 2; id <= 8; ++id) join.push(piece(id, 0));
    assert.throws(() => join.push(piece(9, 0)), /Too many/);
});
