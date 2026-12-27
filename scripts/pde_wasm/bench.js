// Four-frame fixtures measure transport through the decoder, not application FPS.
window.runBenchmark = ({scene, threads, seconds, lanes}) => new Promise((resolve, reject) => {
    const ctx = document.querySelector('canvas').getContext('2d', {alpha: false});
    const slots = Array.from({length: lanes}, () => ({
        worker: new Worker('worker.js'), buffer: new ArrayBuffer(1920 * 1080 * 4), id: null
    }));
    const frames = [], changes = [];
    let ready = 0, closed = 0, stale = 0, started, stopping = false;
    let issued = -1, submitted = -1, observed = -1;
    const timeout = setTimeout(() => fail('benchmark timeout'), (seconds + 40) * 1000);
    function cleanup() {
        clearTimeout(timeout);
        stopping = true;
        slots.forEach(s => s.worker.terminate());
    }
    function fail(message) {
        cleanup();
        reject(new Error(message));
    }
    function dispatch() {
        if (stopping) return;
        const elapsed = performance.now() - started;
        if (elapsed >= seconds * 1000) return;
        const id = Math.floor(elapsed * 60 / 1000);
        const slot = slots.find(s => s.id === null);
        if (slot && id > issued) {
            slot.id = issued = id;
            slot.worker.postMessage({id, buffer: slot.buffer}, [slot.buffer]);
        }
        setTimeout(dispatch, Math.max(1, Math.ceil((id + 1) * 1000 / 60 - elapsed)));
    }
    function observe() {
        if (stopping) return;
        const elapsed = performance.now() - started;
        if (submitted !== observed) {
            changes.push([submitted, elapsed]);
            observed = submitted;
        }
        if (elapsed >= seconds * 1000 && slots.every(s => s.id === null)) {
            stopping = true;
            slots.forEach(s => s.worker.postMessage({stop: true}));
        } else {
            requestAnimationFrame(observe);
        }
    }
    for (const slot of slots) {
        slot.worker.onerror = e => fail(e.message);
        slot.worker.onmessage = ({data}) => {
            if (data.error) return fail(data.error);
            if (data.ready) {
                if (data.verified !== 4) return fail('unverified frames');
                if (++ready === lanes) {
                    started = performance.now();
                    dispatch();
                    requestAnimationFrame(observe);
                }
            } else if (data.closed) {
                if (++closed === lanes) {
                    cleanup();
                    resolve({verified: 4, frames, changes, stale});
                }
            } else {
                if (data.id !== slot.id) return fail('unexpected frame');
                slot.buffer = data.buffer;
                slot.id = null;
                if (data.id <= submitted) {
                    stale++;
                    return;
                }
                const received = performance.now();
                ctx.putImageData(new ImageData(new Uint8ClampedArray(slot.buffer), 1920, 1080), 0, 0);
                submitted = data.id;
                frames.push([submitted, performance.now() - started, ...data.times, performance.now() - received]);
            }
        };
        slot.worker.postMessage({scene, threads});
    }
});
