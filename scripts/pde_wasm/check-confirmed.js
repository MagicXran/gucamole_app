// Contract test only. Rust's export_confirmed_contract supplies the wire bytes.
async ({fixture, direct}) => {
    const {attach} = await import('/js/stream-rgb.js');
    const bytes = Uint8Array.from(atob(fixture), c => c.charCodeAt(0));
    const view = new DataView(bytes.buffer);
    const packets = new Map();
    let offset = 0;
    for (const [id, base] of [[3, 0], [8, 3], [10, 3], [15, 3], [17, 8], [20, 8], [24, 8], [26, 17]]) {
        const n = view.getUint32(offset, true);
        offset += 4;
        if (n < 9 || n > 1458333 || view.getUint32(offset, true) !== id ||
            view.getUint32(offset + 4, true) !== base) throw Error('Bad Rust fixture');
        packets.set(id, bytes.buffer.slice(offset, offset + n));
        offset += n;
    }
    if (offset !== bytes.length) throw Error('Unexpected fixture length');
    history.replaceState(null, '', direct ? '?rgbDraw=worker' : '?rgbDraw=main');
    const video = document.createElement('video');
    document.body.replaceChildren(video);
    const mirror = document.createElement('canvas');
    mirror.width = 1920;
    mirror.height = 1080;
    const ctx = mirror.getContext('2d', {willReadFrequently: true});
    const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
    async function until(predicate, label) {
        const limit = performance.now() + 5000;
        while (!predicate()) {
            if (performance.now() >= limit) throw Error('Timed out: ' + label);
            await delay(10);
        }
    }
    async function open() {
        const receipts = [], acks = [];
        const channel = {
            protocol: 'portal-mask-br-v3', readyState: 'open',
            send(buf) {
                const words = new Uint32Array(buf);
                if (words.length === 1) acks.push(words[0]);
                else if (words.length === 2 && words[1] === 0x32564352) receipts.push(words[0]);
                else throw Error('Bad feedback');
            },
            close() { this.readyState = 'closed'; }
        };
        const stream = attach(channel, video, () => {});
        await until(() => acks.length || channel.readyState === 'closed', 'handshake');
        if (acks.shift() !== 0x334b534d) throw Error('Expected MSK3');
        function send(id, change = {}) {
            let packet = packets.get(id).slice(0);
            if (change.base !== undefined) new DataView(packet).setUint32(4, change.base, true);
            if (change.truncate) packet = packet.slice(0, -1);
            const header = new DataView(new ArrayBuffer(8));
            header.setUint32(0, packet.byteLength, true);
            header.setUint16(4, change.width ?? 1920, true);
            header.setUint16(6, 1080, true);
            channel.onmessage({data: header.buffer});
            for (let i = 0; i < packet.byteLength && channel.readyState === 'open'; i += 16384)
                channel.onmessage({data: packet.slice(i, i + 16384)});
        }
        async function submit(ids) {
            for (const id of ids) send(id);
            await until(() => acks.length === ids.length || channel.readyState === 'closed', 'ACK');
            if (channel.readyState !== 'open' || receipts.splice(0).join() !== ids.join() ||
                acks.splice(0).join() !== ids.join()) throw Error('Submission order ' + ids);
        }
        async function rejected(allowedPrefix = [], expectedReceipts = null) {
            await until(() => channel.readyState === 'closed', 'fail closed');
            // An earlier valid frame can be pending when the worker fails.
            // In that case close() cancels its paint and its submission ACK.
            if (acks.some((id, i) => id !== allowedPrefix[i]) ||
                (expectedReceipts && receipts.join() !== expectedReceipts.join()) ||
                document.querySelector('#remote-rgb')) throw Error(`Invalid result: receipts ${receipts}, ACKs ${acks}`);
        }
        return {send, submit, rejected, close: stream.close};
    }
    const errors = [];
    async function verify(id) {
        const canvas = document.querySelector('#remote-rgb');
        if (canvas.width !== 1920 || canvas.height !== 1080) throw Error('Scaled surface');
        // Canvas ACK precedes transfer from an OffscreenCanvas. Hold each
        // image until its independent last-pixel marker reaches the page.
        await until(() => {
            ctx.drawImage(canvas, 0, 0);
            const marker = ctx.getImageData(1919, 1079, 1, 1).data;
            return Math.abs(marker[2] - ((1919 + 13 * id) & 255)) <= 2 && marker[3] === 255;
        }, 'canvas ' + id);
        const data = ctx.getImageData(0, 0, 1920, 1080).data;
        let max = 0;
        for (let y = 0, i = 0; y < 1080; y++) {
            for (let x = 0; x < 1920; x++, i += 4) {
                const v = ((x + 31 * id) % 1920 < 48 || i === data.length - 4) ? id * 13 : 0;
                max = Math.max(max, Math.abs(data[i] - ((x + y + v) & 255)),
                    Math.abs(data[i + 1] - ((y + v) & 255)), Math.abs(data[i + 2] - ((x + v) & 255)));
                if (data[i + 3] !== 255 || max > 2) throw Error(`Pixel mismatch ${id} at ${x},${y}`);
            }
        }
        errors.push(max);
    }
    for (const batches of [[[3], [8], [10], [15], [17], [20], [24], [26]],
                           [[3], [8, 10, 15], [17, 20, 24], [26]], [[3], [8], [15], [17], [24], [26]]]) {
        const stream = await open();
        try {
            for (const ids of batches) {
                await stream.submit(ids);
                await verify(ids.at(-1));
            }
        } finally { stream.close(); }
    }
    const invalid = [
        [[3], 8, {base: 0}], [[3], 8, {base: 2}], [[3], 8, {truncate: true}],
        [[3], 8, {width: 1919}], [[3, 8], 8, {}], [[3, 8, 17], 20, {base: 3}],
        [[], 17, {}], [[3, 10], 17, {}]
    ];
    for (const [prefix, id, change] of invalid) {
        const stream = await open();
        try {
            for (const frame of prefix) await stream.submit([frame]);
            stream.send(id, change);
            await stream.rejected();
        } finally { stream.close(); }
    }
    // A mere receipt cannot authorize a switch to a not-yet-submitted base.
    const stream = await open();
    try {
        await stream.submit([3]);
        stream.send(8, {base: 3});
        stream.send(17);
        await stream.rejected([8], [8, 17]);
    } finally { stream.close(); }
    return {frames: errors.length, maximum: Math.max(...errors), rejected: invalid.length + 1};
}
