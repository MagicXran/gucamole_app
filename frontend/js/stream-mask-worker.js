// Only negotiated for the mask family. V3 uses a separate worker URL and handshake.
importScripts('mask-br.js');

const frameBytes = 1920 * 1080 * 4;
const split = self.location.search === '?motion=1';
const confirmed = split || self.location.search === '?confirmed=1';
let failed = false;
function fail(message) {
    if (failed) return;
    failed = true;
    postMessage({error: message});
}
createMask().then(wasm => {
    const src = wasm._mask_input(), dst = wasm._mask_output();
    const pixels = wasm.HEAPU8.subarray(dst, dst + frameBytes);
    // In the ordered v3 experiment, the first frame on a new base is the
    // candidate. Preserve BOTH reconstructions until the sender changes base.
    let active = confirmed ? new Uint8Array(frameBytes) : null;
    let candidate = confirmed ? new Uint8Array(frameBytes) : null;
    let last = 0, activeId = 0, candidateId = 0;
    let ctx, image, due, hidden, timer = null, waiting;
    const queue = [];
    async function prepare(surface) {
        const {playbackClock} = await import('./stream-rgb.js');
        due = playbackClock(true);
        ctx = surface.getContext('2d', {alpha: false});
        if (!ctx) throw Error('No worker 2D context');
        surface.addEventListener('contextlost', () => fail('Worker canvas lost'));
        image = new ImageData(new Uint8ClampedArray(pixels.buffer, dst, frameBytes), 1920, 1080);
        postMessage({ready: true, mask: true, confirmed, drawing: true});
    }
    let copied;
    function decode(packet, submitted, trace = false, transient = false) {
        if (!(packet instanceof ArrayBuffer) || packet.byteLength < 9 ||
            packet.byteLength > 1458333) throw Error('Invalid mask packet');
        const header = new DataView(packet);
        const id = header.getUint32(0, true), base = header.getUint32(4, true);
        if (split) {
            if (id <= base || id === 0xffffffff || (transient ? !base || (base !== activeId && base !== candidateId)
                : base !== activeId)) throw Error('Invalid motion reference');
            if (base) pixels.set(base === activeId ? active : candidate);
        } else if (confirmed) {
            if (!Number.isInteger(submitted) || submitted < base || submitted > last ||
                id <= last || id === 0xffffffff || ((base === 0) !== (last === 0)) ||
                (base !== activeId && base !== candidateId)) throw Error('Invalid confirmed mask base');
            if (base) pixels.set(base === activeId ? active : candidate);
        }
        wasm.HEAPU8.set(new Uint8Array(packet, 8), src);
        if (trace) copied = performance.now();
        // The existing WASM decoder tracks the serial number of the last
        // operation on its one output buffer. V3 has already installed the
        // authenticated channel's selected pixels at that same address.
        const rc = wasm._decode_mask(split ? last + 1 : id, confirmed ? last : base, packet.byteLength - 8);
        if (rc !== 0) throw Error('Mask reconstruction failed: ' + rc);
        if (confirmed) {
            if (pixels.buffer !== wasm.HEAPU8.buffer) throw Error('Mask memory changed');
            if (split) {
                // The WASM serial counts decode operations, not wire order. A late
                // reliable anchor is valid even after a newer disposable picture.
                last++;
                if (!transient) {
                    [active, candidate] = [candidate, active];
                    candidateId = activeId;
                    activeId = id;
                    active.set(pixels);
                }
                return id;
            }
            if (base !== activeId) {
                [active, candidate] = [candidate, active];
                activeId = base;
                candidateId = 0;
            }
            if (!candidateId) {
                candidate.set(pixels);
                candidateId = id;
            }
            last = id;
        }
        return id;
    }
    // A pending draw owns the only WASM output. Queue compressed packets,
    // never decode the next delta before putImageData consumes this one.
    function paint() {
        if (failed) return;
        try {
            timer = null;
            if (ctx.isContextLost?.()) throw Error('Worker canvas lost');
            ctx.putImageData(image, 0, 0);
            postMessage({id: waiting, drawn: true});
            if (queue.length) draw(queue.shift());
        } catch (e) { fail(e.message); }
    }
    function draw({packet, assembled, submitted}) {
        waiting = decode(packet, submitted);
        const deadline = due(performance.now(), assembled - performance.timeOrigin);
        const wait = deadline - performance.now();
        if (!hidden && wait >= 1) timer = setTimeout(paint, wait);
        else paint();
    }
    onmessage = ({data}) => {
        if (failed) return;
        try {
            const {packet, buffer, trace, surface} = data;
            if (typeof data.hidden === 'boolean') {
                hidden = data.hidden;
                if (surface) return prepare(surface).catch(e => fail(e.message));
                if (hidden && timer !== null) { clearTimeout(timer); paint(); }
                return;
            }
            if (ctx) {
                if (!Number.isFinite(data.assembled) || queue.length >= 2) throw Error('Invalid worker queue');
                if (timer === null) draw(data);
                else queue.push(data);
                return;
            }
            if (!(buffer instanceof ArrayBuffer) || buffer.byteLength !== frameBytes)
                throw Error('Invalid mask buffer');
            const start = trace ? performance.now() : 0;
            const id = decode(packet, data.submitted, trace, data.transient);
            const decoded = trace ? performance.now() : 0;
            new Uint8Array(buffer).set(pixels);
            const response = {id, buffer};
            if (trace) response.times = [copied - start, decoded - copied, performance.now() - decoded];
            postMessage(response, [buffer]);
        } catch (e) {
            fail(e.message);
        }
    };
    postMessage({ready: true, mask: true, confirmed, canDraw: typeof OffscreenCanvas === 'function'});
}).catch(() => fail('Mask decoder unavailable'));
