// Run on a private loopback test page. The fixture comes from export_temporal_fixture.
// This measures reassembly -> Canvas ACK, not network or visible FPS.
export async function checkTemporal(bytes, verify, split = false, expected = []) {
    const {attach} = await import('/js/stream-rgb.js');
    const view = new DataView(bytes);
    const packets = [];
    let pos = 0;
    while (pos < bytes.byteLength) {
        const len = view.getUint32(pos, true);
        pos += 4;
        const i = packets.length;
        if (len < 9 || pos + len > bytes.byteLength ||
            view.getUint32(pos, true) !== 1 + 3 * i ||
            view.getUint32(pos + 4, true) !== (i ? 3 * i - 2 : 0))
            throw Error('Invalid fixture at ' + i);
        packets.push(bytes.slice(pos, pos + len));
        pos += len;
    }
    if (packets.length !== 300) throw Error('Expected 300 mask frames');
    const direct = new URLSearchParams(location.search).get('rgbDraw') === 'worker';
    if (direct && verify && expected.length !== packets.length)
        throw Error('Worker canvas verification needs independent RGBA hashes');
    const mirror = document.createElement('canvas');
    mirror.width = 1920;
    mirror.height = 1080;
    async function canvasHash(index) {
        const canvas = document.querySelector('#remote-rgb');
        if (canvas.width !== 1920 || canvas.height !== 1080) throw Error('Canvas size');
        const ctx = (direct ? mirror : canvas).getContext('2d');
        const limit = performance.now() + 2000;
        do {
            // Worker ACK precedes the placeholder's rendering update. Do not
            // send the next packet until this exact image reaches the page.
            if (direct) ctx.drawImage(canvas, 0, 0);
            const rgba = ctx.getImageData(0, 0, 1920, 1080).data;
            const hash = await crypto.subtle.digest('SHA-256', rgba);
            const hex = Array.from(new Uint8Array(hash), x => x.toString(16).padStart(2, '0')).join('');
            if (!direct || hex === expected[index]) return hex;
            await new Promise(resolve => setTimeout(resolve, 8));
        } while (performance.now() < limit);
        throw Error('Worker image mismatch at ' + index);
    }

    async function connect() {
        const waiting = [];
        let receipt = 0;
        function resolve(value) {
            if (!waiting.length) throw Error('Unsolicited ACK');
            waiting.shift()(value);
        }
        const channel = {
            protocol: split ? 'portal-mask-br-v2' : 'portal-mask-br-v1', readyState: 'open',
            send(buf) {
                const feedback = new DataView(buf);
                const id = feedback.getUint32(0, true);
                if (buf.byteLength === 4) return resolve(id);
                if (!split || receipt || buf.byteLength !== 8 || feedback.getUint32(4, true) !== 0x32564352)
                    return resolve('invalid receipt');
                receipt = id;
            },
            close() {
                this.readyState = 'closed';
                while (waiting.length) resolve(null);
            }
        };
        const wait = () => new Promise(done => {
            const timer = setTimeout(() => done('timeout'), 5000);
            waiting.push(value => { clearTimeout(timer); done(value); });
        });
        const ready = wait();
        const stream = attach(channel, document.querySelector('video'), () => {});
        if (await ready !== (split ? 0x324b534d : 0x314b534d)) throw Error('Missing mask handshake');
        return {
            close: stream.close,
            send(packet) {
                receipt = 0;
                const result = wait();
                const header = new DataView(new ArrayBuffer(8));
                header.setUint32(0, packet.byteLength, true);
                header.setUint16(4, 1920, true);
                header.setUint16(6, 1080, true);
                channel.onmessage({data: header.buffer});
                for (let i = 0; i < packet.byteLength; i += 16384)
                    channel.onmessage({data: packet.slice(i, i + 16384)});
                if (split && receipt !== new DataView(packet).getUint32(0, true))
                    throw Error('Missing or misordered assembly receipt');
                return result;
            }
        };
    }
    const stream = await connect();
    const times = [], hashes = [];
    for (const [i, packet] of packets.entries()) {
        const start = performance.now();
        if (await stream.send(packet) !== 1 + 3 * i) throw Error('Wrong ACK at ' + i);
        times.push(performance.now() - start);
        if (!verify) continue;
        hashes.push(await canvasHash(i));
    }
    stream.close();
    if (verify) {
        if (split) {
            // Simulate three consecutive deliveries while the worker is busy.
            // Stop sending and check that the last image is painted without a fourth.
            const burst = await connect();
            const ids = await Promise.all(packets.slice(0, 3).map(packet => burst.send(packet)));
            if (ids.join(',') !== '1,4,7') throw Error('Lost or reordered Canvas ACK');
            if (await canvasHash(2) !== hashes[2])
                throw Error('Final image lost');
            burst.close();
        }
        const bad = packets[1].slice(0);
        new DataView(bad).setUint32(4, 2, true);
        const extra = new Uint8Array(packets[1].byteLength + 1);
        extra.set(new Uint8Array(packets[1]));
        for (const packet of [bad, packets[1].slice(0, -1), extra.buffer]) {
            const peer = await connect();
            if (await peer.send(packets[0]) !== 1 || await peer.send(packet) !== null ||
                document.querySelector('#remote-rgb')) throw Error('Corrupt frame accepted');
        }
    }
    return {times, hashes};
}
