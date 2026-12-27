async () => {
    const load = async name => (await fetch('/' + name + '.rgbpkt')).arrayBuffer();
    const key = await load('key'), delta = await load('delta'), wrong = await load('wrong');
    const refresh = await load('refresh'), refreshed = await load('refreshed');
    const pixels = 1920 * 1080;
    async function run(steps, negotiated = false) {
        const worker = new Worker('/js/stream-rgb-worker.js');
        const reply = () => new Promise((resolve, reject) => {
            const timeout = setTimeout(() => reject(Error('No RGB response')), 4000);
            worker.onmessage = ({data}) => { clearTimeout(timeout); resolve(data); };
            worker.onerror = e => { clearTimeout(timeout); reject(Error(e.message)); };
        });
        try {
            if (!(await reply()).ready) throw Error('Decoder did not initialize');
            for (const [packet, expected] of steps) {
                const response = reply();
                worker.postMessage({packet, buffer: new ArrayBuffer(pixels * 4), refresh: negotiated});
                const data = await response;
                if (expected === null) {
                    if (!data.error || data.buffer) throw Error('Accepted invalid reference stream');
                    continue;
                }
                if (data.error || data.id !== expected) throw Error('Incorrect decoded sequence');
                const rgb = new Uint8Array(data.buffer);
                if (rgb.length !== pixels * 4) throw Error('Invalid image size');
                for (let i = 0; i < pixels; ++i) {
                    const changed = (expected === 7 || expected === 12) && i % 127 === 0, j = i * 4;
                    if (rgb[j] !== (changed ? 168 : 83) || rgb[j+1] !== (changed ? 22 : 43) ||
                        rgb[j+2] !== (changed ? 191 : 17) || rgb[j+3] !== 255)
                        throw Error('Pixel mismatch at ' + i);
                }
            }
        } finally { worker.terminate(); }
    }
    await run([[key, 1], [delta, 7], [wrong, null]]);
    await run([[delta, null]]);
    await run([[key, 1], [delta.slice(0, -1), null]]);
    await run([[key, 1], [key, null]]);
    await run([[key, 1], [refresh, null], [delta, 7]]);
    const bad = refresh.slice(0);
    new DataView(bad).setUint32(0, 10, true);
    await run([[key, 1], [bad, null], [refresh.slice(0, -1), null], [delta, 7],
        [refresh, 12], [delta, null], [refresh, null], [refreshed, 16]], true);
    await run([[refreshed, null], [refresh, 12], [refreshed, 16]], true);
    return 'RGB reference and refresh exact; wrong, stale, truncated and unnegotiated keys rejected';
}
