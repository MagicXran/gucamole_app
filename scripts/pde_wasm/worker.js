importScripts('xs.js');

const pixels = 1920 * 1080;
const bytes = pixels * 5 / 8;
let wasm, stream, input, image;

function check(rc, step) {
    if (rc !== 0) throw new Error(step + ': ' + rc);
}

function decode(index, buffer, live) {
    const start = performance.now();
    const source = live ? new Uint8Array(live, 4) : stream.subarray(index * bytes, (index + 1) * bytes);
    if (source.length !== bytes || buffer.byteLength !== pixels * 4) throw new Error('invalid frame size');
    input.set(source);
    const copied = performance.now();
    check(wasm._decode_frame(bytes), 'decode');
    const decoded = performance.now();
    const offset = wasm._pack_rgba();
    image ??= wasm.HEAPU8.subarray(offset, offset + pixels * 4);
    const packed = performance.now();
    new Uint8Array(buffer).set(image);
    return [copied - start, decoded - copied, packed - decoded, performance.now() - packed];
}

async function load(path, size) {
    const res = await fetch(path);
    if (!res.ok) throw new Error(path + ': ' + res.status);
    const data = new Uint8Array(await res.arrayBuffer());
    if (data.length !== size) throw new Error('Unexpected length: ' + path);
    return data;
}

async function prepare(scene, threads) {
    if (!self.crossOriginIsolated) throw new Error('COOP/COEP required');
    wasm = await createXs({mainScriptUrlOrBlob: new URL('xs.js', location.href).href});
    const offset = wasm._input_buffer();
    input = wasm.HEAPU8.subarray(offset, offset + bytes);
    if (scene === 'live') {
        postMessage({ready: true});
        return;
    }
    stream = await load(scene + '5.jxs', 4 * bytes);
    const reference = await load(scene + '5.raw', 4 * pixels * 3);
    input.set(stream.subarray(0, bytes));
    check(wasm._open_decoder(threads), 'open');
    if (wasm._decode_frame(bytes - 1) !== -4) throw new Error('short frame accepted');
    const rgba = new Uint8Array(pixels * 4);
    for (let i = 0; i < 4; ++i) {
        decode(i, rgba.buffer);
        const base = i * pixels * 3;
        for (let p = 0; p < pixels; ++p) {
            if (rgba[p * 4] !== reference[base + p] ||
                rgba[p * 4 + 1] !== reference[base + pixels + p] ||
                rgba[p * 4 + 2] !== reference[base + 2 * pixels + p] ||
                rgba[p * 4 + 3] !== 255) {
                throw new Error('Native RGB mismatch: frame ' + i + ', pixel ' + p);
            }
        }
    }
    for (let i = 0; i < 12; ++i) decode(i % 4, rgba.buffer);
    postMessage({ready: true, verified: 4});
}

onmessage = async ({data}) => {
    try {
        if (data.scene) return await prepare(data.scene, data.threads);
        if (data.stop) {
            wasm._close_decoder();
            postMessage({closed: true});
            return;
        }
        const {id, buffer, live} = data;
        if (live && !stream) {
            if (live.byteLength !== bytes + 4) throw new Error('invalid live packet');
            input.set(new Uint8Array(live, 4));
            check(wasm._open_decoder(data.threads), 'open live');
            stream = new Uint8Array(0);
        }
        const times = decode(id % 4, buffer, live);
        postMessage({id, buffer, times}, [buffer]);
    } catch (e) {
        postMessage({error: String(e.stack || e)});
    }
};
