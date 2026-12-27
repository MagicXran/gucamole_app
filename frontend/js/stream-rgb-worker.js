importScripts('rgb-lz4.js');

const pixels = 1920 * 1080;
const moduleReady = createRgb();
let rgba, input;
moduleReady.then(wasm => {
    const src = wasm._packed_input(), dst = wasm._rgb_output();
    input = wasm.HEAPU8.subarray(src, src + 1458333);
    rgba = wasm.HEAPU8.subarray(dst, dst + pixels * 4);
    postMessage({ready: true, reference: typeof wasm._rgb_read_reference === 'function',
        refresh: typeof wasm._rgb_refresh_reference === 'function'});
}).catch(() => postMessage({error: 'RGB decoder unavailable'}));

onmessage = async ({data: {packet, buffer, trace, refresh}}) => {
    try {
        const started = trace ? performance.now() : 0;
        const wasm = await moduleReady;
        const payload = new Uint8Array(packet, 4);
        input.set(payload);
        const len = wasm._unpack(payload.length);
        const unpacked = trace ? performance.now() : 0;
        const id = new DataView(packet).getUint32(0, true);
        const offset = pixels / 16;
        if (len <= offset) throw new Error('Invalid RGB frame');
        const src = wasm._rgb_input();
        const mode = wasm.HEAPU8[src + offset];
        if (mode === 136) {
            if (refresh !== true || wasm._rgb_refresh_reference?.(len, id) !== 0)
                throw new Error('Invalid RGB reference refresh');
        } else if (mode === 135 || mode === 134) {
            if ((mode === 135 ? id !== 1 : id <= 1) || wasm._rgb_read_reference?.(len) !== 0)
                throw new Error('Invalid RGB reference');
        } else if (wasm._rgb_read(len) !== 0) throw new Error('Invalid RGB frame');
        const decoded = trace ? performance.now() : 0;
        new Uint8Array(buffer).set(rgba);
        const response = {id, buffer};
        if (trace) response.times = [unpacked - started, decoded - unpacked, performance.now() - decoded];
        postMessage(response, [buffer]);
    } catch (e) {
        postMessage({error: e.message});
    }
};
