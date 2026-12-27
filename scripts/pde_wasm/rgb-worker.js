const n = 1920 * 1080;
let wasm, input, image, packed;

async function load(name) {
    const res = await fetch(name);
    if (!res.ok) throw new Error(name + ': ' + res.status);
    return new Uint8Array(await res.arrayBuffer());
}

async function prepare(scene, lz4) {
    importScripts(lz4 ? 'rgb-lz4.js' : 'rgb.js');
    wasm = await createRgb();
    const ptr = wasm._rgb_input(), out = wasm._rgb_output();
    input = wasm.HEAPU8.subarray(ptr, ptr + n * 17 / 4);
    if (lz4) {
        const p = wasm._packed_input();
        packed = wasm.HEAPU8.subarray(p, p + input.length);
    }
    image = wasm.HEAPU8.subarray(out, out + n * 4);
    if (!scene) return postMessage({ready: true});
    const planes = await load(scene + '.rgb');
    if (planes.length !== 12 * n) throw new Error('Wrong source dimensions');
    let maxError = 0;
    for (let i = 0; i < 4; i++) {
        const frame = await load(scene + '-' + i + '.pde');
        if (packed) {
            const bytes = await load(scene + '-' + i + '.lz4');
            packed.set(bytes);
            if (wasm._unpack(bytes.length - 1) >= 0 || wasm._unpack(bytes.length) !== frame.length)
                throw new Error('LZ4 length check failed');
            if (!frame.every((byte, pos) => byte === input[pos])) throw new Error('Lossless round trip failed');
        } else input.set(frame);
        if (wasm._rgb_read(frame.length - 1) >= 0 || wasm._rgb_read(frame.length) !== 0)
            throw new Error('RGB length validation failed');
        const base = 3 * n * i;
        for (let p = 0; p < n; p++) {
            for (let c = 0; c < 3; c++) {
                const err = Math.abs(image[4*p+c] - planes[base+n*c+p]);
                maxError = Math.max(maxError, err);
            }
            if (maxError > 2 || image[4*p+3] !== 255)
                throw new Error('RGB error bound exceeded at pixel ' + p);
        }
    }
    postMessage({ready: true, verified: 4, maxError});
}

onmessage = async ({data}) => {
    try {
        if (data.scene) return await prepare(data.verify, data.lz4);
        const {live, id, buffer} = data;
        const start = performance.now();
        const packet = new Uint8Array(live, 4);
        (packed || input).set(packet);
        const copied = performance.now();
        const length = packed ? wasm._unpack(packet.length) : packet.length;
        if (length < 0 || wasm._rgb_read(length) !== 0) throw new Error('Invalid RGB packet');
        const decoded = performance.now();
        new Uint8Array(buffer).set(image);
        const times = [copied - start, decoded - copied, 0, performance.now() - decoded];
        postMessage({id, buffer, times}, [buffer]);
    } catch (e) {
        postMessage({error: String(e.stack || e)});
    }
};
