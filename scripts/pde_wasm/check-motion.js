// Contract only: Rust wire bytes through the real worker, WASM and visible canvas.
async fixture => {
    const {attach, motionReceiver} = await import('/js/stream-rgb.js');
    const bytes = Uint8Array.from(atob(fixture), c => c.charCodeAt(0));
    const view = new DataView(bytes.buffer), packets = new Map(), parts = new Map();
    let offset = 0;
    for (const id of [2, 4, 6, 8, 10, 12, 13]) {
        const n = view.getUint32(offset, true);
        offset += 4;
        if (view.getUint32(offset, true) !== id) throw Error('Unexpected fixture sequence');
        packets.set(id, bytes.buffer.slice(offset, offset + n));
        offset += n;
        if (![2, 8, 13].includes(id)) {
            const chunks = [];
            for (let j = 0; j < n; j += 8192) {
                const end = offset + 24 + Math.min(8192, n - j);
                chunks.push(bytes.buffer.slice(offset, end));
                offset = end;
            }
            parts.set(id, chunks);
        }
    }
    if (offset !== bytes.length || parts.get(6).length < 3) throw Error('Use multi-part Rust fixture');
    let t = 0;
    const complete = [];
    const rx = motionReceiver(id => complete.push(id), () => t);
    for (const p of parts.get(6).slice(1)) rx.receive(p);
    t = 81;
    rx.sweep();
    const corrupted = parts.get(4)[0].slice(0);
    new Uint8Array(corrupted)[24] ^= 1;
    rx.receive(corrupted);
    rx.receive(parts.get(10).at(-1));
    for (const p of [...parts.get(10)].reverse()) rx.receive(p);
    for (const p of parts.get(6)) rx.receive(p);
    if (complete.join() !== '10' || rx.stats.duplicate !== 1 || rx.stats.corrupt !== 1 ||
        rx.stats.expired !== 1 || !rx.stats.stale) throw Error(JSON.stringify({complete, stats: rx.stats}));
    const video = document.createElement('video');
    document.body.replaceChildren(video);
    const protocol = 'portal-mask-br-v3-dual', sent = [], painted = [];
    const source = new RTCPeerConnection({iceServers: []});
    const sink = new RTCPeerConnection({iceServers: []});
    const control = source.createDataChannel('portal-rgb-v1', {protocol});
    const motion = source.createDataChannel('portal-motion-v3', {protocol, ordered: false, maxRetransmits: 0});
    control.binaryType = 'arraybuffer';
    control.onmessage = ({data}) => sent.push([new DataView(data).getUint32(0, true), data.byteLength]);
    let viewer, mainLane, motionLane;
    sink.ondatachannel = ({channel}) => {
        if (channel.label === 'portal-rgb-v1') mainLane = channel;
        else motionLane = channel;
        if (mainLane && motionLane) viewer = attach(mainLane, video, () => {}, motionLane);
    };
    async function negotiate(from, to) {
        await from.setLocalDescription();
        await wait(() => from.iceGatheringState === 'complete');
        await to.setRemoteDescription(from.localDescription);
    }
    const put = CanvasRenderingContext2D.prototype.putImageData;
    CanvasRenderingContext2D.prototype.putImageData = function (...args) {
        if (this.canvas.id === 'remote-rgb') painted.push(args[0].data[0]);
        return put.apply(this, args);
    };
    async function wait(test) {
        const until = performance.now() + 5000;
        while (!test()) {
            if (control.readyState === 'closed' || performance.now() > until) throw Error('Stalled: ' + JSON.stringify({sent, painted}));
            await new Promise(r => setTimeout(r, 4));
        }
    }
    async function anchor(id) {
        const packet = packets.get(id), header = new ArrayBuffer(8);
        new Uint32Array(header)[0] = packet.byteLength;
        new Uint16Array(header).set([1920, 1080], 2);
        control.send(header);
        for (let j = 0; j < packet.byteLength; j += 16384) control.send(packet.slice(j, j + 16384));
        await wait(() => sent.at(-1)[0] === id);
    }
    const errors = [];
    function compare(id, limit) {
        const rgb = document.querySelector('#remote-rgb').getContext('2d').getImageData(0, 0, 1920, 1080).data;
        let max = 0;
        for (let i = 0; i < 1920 * 1080; i++) {
            max = Math.max(max, Math.abs(rgb[4*i] - (252-id)), Math.abs(rgb[4*i+1] - (Math.floor(i/251)%37)*6),
                Math.abs(rgb[4*i+2] - ((i%251 + id) & 255)));
        }
        if (max > limit) throw Error(`Frame ${id}, error ${max}`);
        errors.push(max);
    }
    try {
        await negotiate(source, sink);
        await negotiate(sink, source);
        await wait(() => sent.length);
        if (sent[0][0] !== 0x334c444d) throw Error('Wrong handshake');
        await anchor(2);
        compare(2, 0);
        // Withhold 4, lose one part of 6. Deliver 10 ahead of reliable 8.
        for (const data of parts.get(6).slice(1)) motion.send(data);
        for (const data of [...parts.get(10)].reverse()) motion.send(data);
        await wait(() => painted.length === 2);
        compare(10, 2);
        await anchor(8);
        if (sent.at(-1)[1] !== 8 || painted.length !== 2) throw Error('Stale anchor displayed');
        for (const data of [...parts.get(12)].reverse()) motion.send(data);
        await wait(() => painted.length === 3);
        compare(12, 2);
        await anchor(13);
        for (const data of parts.get(6)) motion.send(data);
        compare(13, 0);
        if (sent.length !== 4 || painted.length !== 4) throw Error('Motion ACK or extra paint');
        return {errors, stats: rx.stats};
    } finally {
        viewer?.close();
        source.close();
        sink.close();
        CanvasRenderingContext2D.prototype.putImageData = put;
    }
}
