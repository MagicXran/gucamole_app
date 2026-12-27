const size = 1296004;

// A stream read can split a header or span multiple frames. Zero marks the
// final JSON report; it is not valid until the stream has finished normally.
export async function readMotion(reader, send) {
    const header = new Uint8Array(4);
    let target = header, offset = 0, report = null;
    for (;;) {
        const {done, value} = await reader.read();
        if (done) break;
        let i = 0;
        while (i < value.length) {
            if (report) {
                if (offset + value.length - i > report.length) throw new Error('Oversize sender report');
                report.set(value.subarray(i), offset);
                offset += value.length - i;
                break;
            }
            const n = Math.min(target.length - offset, value.length - i);
            target.set(value.subarray(i, i + n), offset);
            i += n;
            offset += n;
            if (offset !== target.length) continue;
            offset = 0;
            if (target === header) {
                const length = new DataView(header.buffer).getUint32(0, true);
                if (length === 0) report = new Uint8Array(512 * 1024);
                else if (length === size) target = new Uint8Array(size);
                else throw new Error('Unexpected frame length: ' + length);
            } else {
                send(target.buffer);
                target = header;
            }
        }
    }
    if (!report || !offset) throw new Error('Truncated WebTransport stream');
    const text = new TextDecoder('utf-8', {fatal: true}).decode(report.subarray(0, offset));
    const stats = JSON.parse(text);
    if (!stats || typeof stats !== 'object' || Array.isArray(stats)) throw new Error('Invalid sender report');
    return text;
}

async function receiveStream(address, digest) {
    const session = new WebTransport('https://' + address, {
        serverCertificateHashes: [{algorithm: 'sha-256', value: new Uint8Array(digest)}]
    });
    const failed = session.closed.then(() => { throw new Error('Premature session close'); });
    try {
        await Promise.race([session.ready, failed]);
        const incoming = session.incomingUnidirectionalStreams.getReader();
        const {done, value} = await Promise.race([incoming.read(), failed]);
        if (done) throw new Error('Missing motion stream');
        const report = await Promise.race([
            readMotion(value.getReader(), packet => postMessage(packet, [packet])), failed
        ]);
        session.close();
        await session.closed;
        postMessage(report);
    } finally {
        session.close();
    }
}

function receiveSocket(address, rgb) {
    const ws = new WebSocket('ws://' + address);
    ws.binaryType = 'arraybuffer';
    let frame, offset = 0;
    ws.onmessage = ({data}) => {
        if (typeof data === 'string') {
            if (offset) throw new Error('Truncated JPEG XS packet');
            postMessage(data);
            return;
        }
        if (rgb) return postMessage(data, [data]);
        if (offset + data.byteLength > size) throw new Error('Oversize JPEG XS packet');
        if (data.byteLength === size) return postMessage(data, [data]);
        frame ??= new Uint8Array(size);
        frame.set(new Uint8Array(data), offset);
        offset += data.byteLength;
        if (offset === size) {
            postMessage(frame.buffer, [frame.buffer]);
            frame = null;
            offset = 0;
        }
    };
    ws.onclose = () => postMessage(null);
}

export function joinPackets(paths, send, rgb = false, lz4 = false) {
    const pending = new Map();
    const previous = new Array(paths).fill(-1);
    return {
        push(data) {
            if (data.byteLength < 9) throw new Error('Wrong part size');
            const view = new DataView(data);
            const id = view.getUint32(0, true), length = view.getUint32(5, true);
            const index = new Uint8Array(data)[4];
            if (index >= paths || id <= previous[index]) throw new Error('Invalid part sequence');
            if (rgb ? length < (lz4 ? 5 : 129600) || length > 8812800 : length !== size - 4)
                throw new Error('Wrong frame size');
            const offset = Math.floor(index * length / paths);
            if (data.byteLength !== 9 + Math.floor((index + 1) * length / paths) - offset)
                throw new Error('Wrong part size');
            previous[index] = id;
            let frame = pending.get(id);
            if (!frame) {
                if (pending.size >= 8) throw new Error('Too many incomplete frames');
                frame = {buffer: new ArrayBuffer(4 + length), count: 0};
                new DataView(frame.buffer).setUint32(0, id, true);
                pending.set(id, frame);
            }
            if (frame.buffer.byteLength !== length + 4) throw new Error('Conflicting lengths');
            new Uint8Array(frame.buffer, 4 + offset).set(new Uint8Array(data, 9));
            if (++frame.count === paths) {
                if (pending.keys().next().value !== id) throw new Error('Missing earlier part');
                pending.delete(id);
                send(frame.buffer);
            }
        },
        finish() {
            if (pending.size) throw new Error('Incomplete final frame');
        }
    };
}

function receiveParallel(address, paths, rgb, lz4) {
    const frames = joinPackets(paths, packet => postMessage(packet, [packet]), rgb, lz4);
    let report, finished = 0;
    for (let i = 0; i < paths; ++i) {
        const socket = new WebSocket('ws://' + address);
        let ended = false;
        socket.binaryType = 'arraybuffer';
        socket.onmessage = ({data}) => {
            if (ended) throw new Error('Packet after report');
            if (typeof data !== 'string') return frames.push(data);
            ended = true;
            if (data !== 'done') {
                if (report) throw new Error('Duplicate report');
                report = data;
            }
            if (++finished === paths) {
                frames.finish();
                if (!report) throw new Error('Missing report');
                postMessage(report);
            }
        };
        socket.onclose = () => {
            if (!ended) postMessage({error: 'Parallel channel closed early'});
        };
    }
}

if (typeof self !== 'undefined') {
    self.onmessage = ({data: {port, ipv6, digest, paths, rgb, lz4}}) => {
        const address = (ipv6 ? '[::1]' : '127.0.0.1') + ':' + port + '/motion';
        if (digest) receiveStream(address, digest).catch(e => postMessage({error: String(e)}));
        else if (paths > 1) receiveParallel(address, paths, rgb, lz4);
        else receiveSocket(address, rgb);
    };
}
