// Only for the independent synthetic process in window_capture_test.rs.
({port, lanes, threads, ipv6, digest, paths, transportOnly, rgb, scene, echo, lz4}) => new Promise((resolve, reject) => {
    const ctx = document.querySelector('canvas').getContext('2d', {alpha: false, willReadFrequently: true});
    const slots = Array.from({length: transportOnly ? 0 : lanes}, () => ({
        worker: new Worker(rgb ? 'rgb-worker.js' : 'worker.js'), buffer: new ArrayBuffer(1920 * 1080 * 4), id: null
    }));
    let ws, stats, pending, finished = false, verified = 0, maxError = null;
    let ready = 0, submitted = 0, observed = 0, dropped = 0, stale = 0;
    const arrivals = [], frames = [], changes = [];
    const probes = [], replies = [];
    let viewportPass = true;
    function checkViewport() {
        const rect = ctx.canvas.getBoundingClientRect();
        viewportPass &&= !document.hidden && devicePixelRatio === 1 &&
            ctx.canvas.width === 1920 && ctx.canvas.height === 1080 &&
            rect.width === 1920 && rect.height === 1080 && rect.left >= 0 && rect.top >= 0 &&
            rect.right <= innerWidth && rect.bottom <= innerHeight;
    }
    document.addEventListener('visibilitychange', checkViewport);
    window.addEventListener('resize', checkViewport);
    let control, ticker, previousEcho = 0;
    const timer = setTimeout(() => fail('Live benchmark timeout'), 45000);

    function cleanup() {
        finished = true;
        clearTimeout(timer);
        clearTimeout(ticker);
        document.removeEventListener('visibilitychange', checkViewport);
        window.removeEventListener('resize', checkViewport);
        control?.close();
        ws?.terminate();
        slots.forEach(s => s.worker.terminate());
    }
    function fail(reason) {
        cleanup();
        reject(new Error(reason));
    }
    function dispatch() {
        const slot = slots.find(s => s.id === null);
        if (!slot || !pending) return;
        const live = pending;
        pending = null;
        slot.id = new DataView(live).getUint32(0, true);
        slot.worker.postMessage({live, id: slot.id, buffer: slot.buffer, threads}, [live, slot.buffer]);
    }
    function probe() {
        if (control.readyState !== WebSocket.OPEN) return fail('Echo socket unavailable');
        const id = probes.length + 1;
        probes.push([id, performance.now()]);
        control.send(new Uint8Array([id, 0]));
        if (id < 60) ticker = setTimeout(probe, 180);
    }
    function checkCanvas() {
        if (finished) return;
        if (submitted !== observed) {
            const data = ctx.getImageData(16, 24, echo ? 512 : 256, 1).data;
            let painted = 0, reply = 0;
            for (let bit = 0; bit < 16; bit++) {
                if (data[(bit * 16 + 8) * 4] > 127) painted |= 1 << bit;
                if (echo && data[(bit * 16 + 264) * 4] > 127) reply |= 1 << bit;
            }
            if (painted !== submitted) return fail('Canvas marker mismatch: ' + painted + '/' + submitted);
            observed = painted;
            changes.push([observed, performance.now()]);
            if (reply > probes.length || reply < previousEcho) return fail('Invalid echo marker');
            if (reply !== previousEcho) replies.push([reply, performance.now()]);
            previousEcho = reply;
        }
        if (stats && !pending && slots.every(s => s.id === null)) {
            checkViewport();
            cleanup();
            resolve({stats, arrivals, frames, changes, dropped, stale, verified, maxError, probes, replies,
                viewportPass, viewport: [innerWidth, innerHeight, devicePixelRatio]});
        } else {
            requestAnimationFrame(checkCanvas);
        }
    }
    function connect() {
        if (!echo) return startReceiver();
        control = new WebSocket('ws://' + (ipv6 ? '[::1]' : '127.0.0.1') + ':' + port + '/echo');
        control.onopen = startReceiver;
        control.onerror = () => {
            if (probes.length < 60) fail('Echo connection failed');
        };
    }
    function startReceiver() {
        checkViewport();
        ws = new Worker('receive.js', {type: 'module'});
        ws.postMessage({port, ipv6, digest, paths, rgb, lz4});
        ws.onerror = e => fail(e.message || 'Receiver failed');
        ws.onmessage = ({data}) => {
            if (data === null) {
                if (!stats && !finished) fail('No final sender counters');
                return;
            }
            if (data.error) return fail(data.error);
            if (typeof data === 'string') {
                try { stats = JSON.parse(data); }
                catch (e) { return fail('Invalid sender counters: ' + e); }
                if (transportOnly) {
                    cleanup();
                    resolve({arrivals, stats});
                }
                return;
            }
            if (rgb ? data.byteLength < (lz4 ? 9 : 129604) || data.byteLength > 8812804 : data.byteLength !== 1296004)
                return fail('Bad packet size');
            const id = new DataView(data).getUint32(0, true);
            if (arrivals.length && id <= arrivals.at(-1)[0]) return fail('Non-increasing ID');
            arrivals.push([id, performance.now()]);
            if (echo && arrivals.length === 1) ticker = setTimeout(probe, 1100);
            if (transportOnly) return;
            if (pending) ++dropped;
            pending = data;
            dispatch();
        };
        if (!transportOnly) requestAnimationFrame(checkCanvas);
    }
    if (transportOnly) connect();
    for (const slot of slots) {
        slot.worker.onerror = e => fail(e.message);
        slot.worker.onmessage = ({data}) => {
            if (data.error) return fail(data.error);
            if (data.ready) {
                if (data.verified) {
                    verified = data.verified;
                    maxError = data.maxError;
                }
                if (++ready === lanes) connect();
                return;
            }
            if (slot.id !== data.id) return fail('Unexpected decoded ID');
            slot.id = null;
            slot.buffer = data.buffer;
            if (data.id > submitted) {
                const rgba = new Uint8ClampedArray(data.buffer);
                ctx.putImageData(new ImageData(rgba, 1920, 1080), 0, 0);
                submitted = data.id;
                frames.push([submitted, performance.now(), ...data.times]);
            } else {
                ++stale;
            }
            dispatch();
        };
        slot.worker.postMessage({scene: 'live', threads, lz4, verify: slot === slots[0] ? scene : null});
    }
})
