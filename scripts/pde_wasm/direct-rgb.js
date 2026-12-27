// Test-only adapter for measuring a single WASM output surface on the main thread.
// Keep the same receiver, presentation clock, ordered acknowledgements and canvas.
window.createDirectRgb = function (onDecoded) {
    window.testDirectRgb = true;
    let stopped = false, busy = false, wasm, input, image, src;
    const frames = [];
    const direct = {
        terminate() { stopped = true; frames.length = 0; },
        postMessage({packet}) {
            frames.push({packet, arrived: performance.now()});
            drain();
        },
        release() {
            busy = false;
            if (frames.length) Promise.resolve().then(drain);
        }
    };
    const script = document.createElement('script');
    script.src = '/js/rgb-lz4.js';
    script.onerror = () => direct.onerror?.(new Error('RGB glue unavailable'));
    script.onload = async () => {
        try {
            wasm = await createRgb();
            if (stopped) return;
            src = wasm._rgb_input();
            const packed = wasm._packed_input();
            input = wasm.HEAPU8.subarray(packed, packed + 1458333);
            const pixels = new Uint8ClampedArray(wasm.HEAPU8.buffer, wasm._rgb_output(), 1920*1080*4);
            image = new ImageData(pixels, 1920, 1080);
            direct.onmessage({data: {ready: true, reference: typeof wasm._rgb_read_reference === 'function'}});
        } catch (e) { direct.onerror(e); }
    };
    document.head.appendChild(script);

    function drain() {
        if (stopped || busy || !frames.length) return;
        busy = true;
        const {packet, arrived} = frames.shift();
        try {
            const start = performance.now();
            const id = new DataView(packet).getUint32(0, true);
            input.set(new Uint8Array(packet, 4));
            const len = wasm._unpack(packet.byteLength - 4);
            const unpacked = performance.now();
            const offset = 1920 * 1080 / 16;
            if (len <= offset) throw Error('Invalid RGB packet');
            const mode = wasm.HEAPU8[src + offset];
            if (mode === 134 || mode === 135) {
                if ((mode === 135 ? id !== 1 : id <= 1) || wasm._rgb_read_reference(len) !== 0)
                    throw Error('Invalid reference');
            } else if (wasm._rgb_read(len) !== 0) throw Error('Invalid RGB');
            const end = performance.now();
            onDecoded([id, arrived, end, unpacked-start, end-unpacked, 0]);
            direct.onmessage({data: {id, image}});
        } catch (e) { direct.onerror(e); }
    }
    return direct;
};
