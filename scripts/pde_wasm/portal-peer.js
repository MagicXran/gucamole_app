// Isolated browser fixture. No requests to the deployed portal or user accounts.
if (location.hostname === '127.0.0.1' && location.pathname === '/stream.html') {
    localStorage.setItem('portal_token', 'synthetic-test-only');
    const pending = [];
    const state = window.monitor = {channels: [], observations: [], error: '', done: false, fallback: false};
    state.vsync = [];
    state.submissions = [];
    state.rgbTiming = [];
    const decoded = [];
    window.testDecoded = timing => decoded.push(timing);
    window.Worker = class extends Worker {
        constructor(url, ...options) {
            super(url, ...options);
            if (url !== '/js/stream-rgb-worker.js') return;
            const frames = new Map();
            const post = this.postMessage.bind(this);
            this.postMessage = (message, ...rest) => {
                const id = new DataView(message.packet).getUint32(0, true);
                frames.set(id, performance.now());
                message.trace = true;
                post(message, ...rest);
            };
            this.addEventListener('message', ({data}) => {
                if (!frames.has(data.id)) return;
                decoded.push([data.id, frames.get(data.id), performance.now(), ...data.times]);
                frames.delete(data.id);
            });
        }
    };
    state.probes = [];
    state.replies = [];
    state.replyFrames = [];
    let input;
    window.measureTab = async (marker = null) => {
        const canvas = document.getElementById('remote-rgb');
        if (input?.readyState !== 'open' || !canvas || document.hidden) throw Error('No visible RGB input target');
        const ctx = canvas.getContext('2d');
        const read = () => {
            if (!marker) return ctx.getImageData(0, 0, canvas.width, canvas.height).data;
            const line = ctx.getImageData(0, Math.round(14 * marker.scale), Math.ceil(112 * marker.scale), 1).data;
            let code = 0;
            for (let bit = 0; bit < 8; bit++) {
                const value = line[4 * Math.round((22 + 12*bit) * marker.scale)];
                if (!(value <= 5 || value >= 250)) throw Error('Invalid Tab marker level');
                if (value >= 250) code |= 1 << bit;
            }
            if ((code & 129) !== 1) throw Error('Tab marker is not visible');
            return code >> 1;
        };
        const previous = read();
        if (marker && previous !== marker.id - 1) throw Error('Unexpected initial Tab marker');
        let observed = state.submissions.length;
        const start = performance.now();
        for (const type of ['keydown', 'keyup']) {
            window.dispatchEvent(new KeyboardEvent(type, {key:'Tab', code:'Tab', cancelable:true}));
        }
        while (performance.now() - start < 2000) {
            await new Promise(resolve => requestAnimationFrame(resolve));
            if (!canvas.isConnected || document.hidden) throw Error('RGB disappeared during Tab test');
            if (state.submissions.length === observed) continue;
            observed = state.submissions.length;
            const current = read();
            const at = performance.now();
            let changed = 0;
            if (marker) {
                if (current === previous) continue;
                if (current !== marker.id) throw Error('Wrong Tab reply');
            } else {
                for (let i = 0; i < current.length; i += 4) {
                    if (Math.abs(previous[i] - current[i]) > 12 || Math.abs(previous[i+1] - current[i+1]) > 12 ||
                        Math.abs(previous[i+2] - current[i+2]) > 12) changed++;
                }
                if (changed < 32) continue;
            }
            const [frame, assembled, , , , , , submitted] = state.rgbTiming.at(-1);
            return {frame, changed, marker: marker ? current : null, latencyMs: at - start,
                toPacketMs: assembled - start, toSubmitMs: submitted - start, observeMs: at - submitted};
        }
        throw Error('No visible Tab response within two seconds');
    };
    state.bitmapFrames = 0;
    for (const method of ['putImageData', 'drawImage']) {
        const put = CanvasRenderingContext2D.prototype[method];
        CanvasRenderingContext2D.prototype[method] = function (...args) {
            if (this.canvas.id !== 'remote-rgb') return put.apply(this, args);
            const start = performance.now();
            put.apply(this, args);
            const end = performance.now();
            if (args[0] instanceof ImageBitmap) state.bitmapFrames++;
            state.submissions.push([start, end]);
            const timing = decoded.shift();
            if (timing) state.rgbTiming.push([...timing, start, end]);
            else state.error = 'RGB submission without matching decoder output';
        };
    }
    let signal;
    window.WebSocket = class {
        static OPEN = 1;
        constructor() { signal = this; this.readyState = 1; }
        send(text) { pending.push(JSON.parse(text)); }
        close() { this.readyState = 3; }
    };
    window.RTCPeerConnection = class extends RTCPeerConnection {
        constructor(config) {
            super(config);
            if (window.peer) {
                this.addEventListener('datachannel', ({channel}) => {
                    if (channel.label !== 'portal-rgb-part-v1') {
                        state.error = 'Unexpected secondary data channel';
                        return;
                    }
                    state.openedPaths = (state.openedPaths || 1) + 1;
                    window.rgbTestSecondary = channel;
                    state.extraMessages = 0;
                    channel.addEventListener('message', () => state.extraMessages++);
                });
                return;
            }
            window.peer = this;
            this.addEventListener('datachannel', e => {
                state.channels.push(e.channel.label);
                if (e.channel.label === 'input-reliable') input = e.channel;
                if (e.channel.label === 'portal-rgb-v1') {
                    window.rgbTestChannel = e.channel;
                    window.testRgbPaths?.(e.channel, state);
                }
            });
        }
    };
    window.offerTestSession = async ({sdp, mode, echo, cadSeconds = 8, onSubmission = false,
                                      gridProbe = false, dropSecondary = false, quality = false}) => {
        const video = document.querySelector('#remote-video');
        let requested = false;
        let previousModel, startedAt;
        let sampled = -1;
        if (mode === 'freecad') {
            state.motion = [];
            state.motionFrames = [];
            if (quality) state.motionImages = [];
            state.readbackMs = [];
            state.unchangedPolls = 0;
            state.gridChecks = 0;
        }
        function readModel(canvas) {
            const ctx = canvas.getContext('2d');
            const original = () => ctx.getImageData(480, 260, 1200, 660).data;
            if (!gridProbe) return original();
            const grid = new Uint8ClampedArray(1200 * 132 * 4);
            for (let row = 0; row < 132; row++) {
                grid.set(ctx.getImageData(480, 260 + row*5, 1200, 1).data, row*4800);
            }
            if (state.readbackMs.length < 4 || state.readbackMs.length % 120 === 0) {
                const full = original();
                for (let i = 0; i < 240 * 132; i++) {
                    const j = (Math.floor(i / 240) * 6000 + (i % 240) * 5) * 4;
                    for (let c = 0; c < 3; c++) {
                        if (grid[20*i+c] !== full[j+c]) {
                            state.error = 'Canvas sampling mismatch at pixel ' + i;
                            return grid;
                        }
                    }
                }
                state.gridChecks++;
            }
            return grid;
        }
        function poll(timestamp) {
            state.vsync.push(timestamp);
            const canvas = document.querySelector('#remote-rgb');
            const rows = state.observations;
            if (canvas) {
                const a = canvas.getBoundingClientRect(), b = video.getBoundingClientRect();
                if (['left', 'top', 'width', 'height'].some(k => Math.abs(a[k] - b[k]) > 1) ||
                    document.elementFromPoint(a.left + a.width/2, a.top + a.height/2) !== video) {
                    state.error = 'RGB surface differs from input target';
                }
                if (mode === 'freecad') {
                    state.nativeSize = [canvas.width, canvas.height];
                    if (canvas.width !== 1920 || canvas.height !== 1080 ||
                        a.width !== 1920 || a.height !== 1080) state.error = 'Not a native 1080p image';
                    if (state.rotating) {
                        const now = performance.now();
                        if (!startedAt) startedAt = now;
                        if (now - startedAt >= (cadSeconds + 2) * 1000 + 100) state.done = true;
                        if (sampled === state.submissions.length) {
                            state.unchangedPolls++;
                            if (onSubmission) {
                                if (!state.done && !state.error) requestAnimationFrame(poll);
                                return;
                            }
                        }
                        sampled = state.submissions.length;
                        const image = readModel(canvas);
                        let changed = 0;
                        if (previousModel) {
                            for (let y = 0; y < (gridProbe ? 132 : 660); y += gridProbe ? 1 : 5) {
                                for (let j = y * 4800; j < (y+1)*4800; j += 20) {
                                    if (Math.abs(image[j] - previousModel[j]) > 12 ||
                                        Math.abs(image[j+1] - previousModel[j+1]) > 12 ||
                                        Math.abs(image[j+2] - previousModel[j+2]) > 12) changed++;
                                }
                            }
                        }
                        if (!previousModel || changed >= 32) {
                            state.motion.push([now - startedAt, changed]);
                            state.motionFrames.push(state.rgbTiming.at(-1)?.[0]);
                            const id = state.motionFrames.at(-1);
                            if (quality && changed >= 32 && now - startedAt >= 1000 &&
                                now - startedAt < (cadSeconds + 1) * 1000 && id <= 800 && id % 50 === 0) {
                                state.motionImages.push([id, canvas.toDataURL('image/png')]);
                            }
                            previousModel = image;
                        }
                        state.readbackMs.push(performance.now() - now);
                    }
                    if (!state.done && !state.error) requestAnimationFrame(poll);
                    return;
                }
                if (mode === 'charmap') {
                    state.nativeSize = [canvas.width, canvas.height];
                    if (canvas.width !== a.width || canvas.height !== a.height)
                        state.error = 'Character Map surface scaled';
                    if (performance.now() - state.submissions.at(-1)[1] >= 300) state.done = true;
                    if (!state.done && !state.error) requestAnimationFrame(poll);
                    return;
                }
                if (mode === 'layers' || mode === 'restore' || mode === 'delayed' || mode === 'idle-switch') {
                    const sample = (x, y) => canvas.getContext('2d').getImageData(x, y, 1, 1).data[0];
                    if (canvas.width !== a.width || canvas.height !== 160 || a.height !== 160 ||
                        sample(100, 100) < 253) state.error = 'Incorrect native main window';
                    if (canvas.width === 320) {
                        const popup = sample(280, 80);
                        if (popup < 3 || popup > 252 || sample(280, 10) > 2)
                            state.error = 'Invalid popup or unmasked gap';
                        state.popup = true;
                        if (mode === 'idle-switch' && !requested && performance.now() - state.submissions.at(-1)[1] > 500) {
                            requested = performance.now();
                            if (dropSecondary) {
                                if (window.rgbTestChannel.readyState !== 'open' || window.rgbTestSecondary?.readyState !== 'open') {
                                    state.error = 'Expected two live channels before disconnect';
                                } else {
                                    window.rgbTestSecondary.close();
                                    state.secondaryDropped = true;
                                }
                            } else window.rgbTestChannel.close();
                        }
                    } else if (canvas.width === 240 && state.popup && sample(239, 159) >= 253) {
                        state.restored = state.done = true;
                    } else if (canvas.width === 240 && state.popup) {
                        state.error = 'Invalid restored lower corner: ' + sample(239, 159);
                    } else state.error = 'Unexpected window bounds ' + canvas.width + 'x' + canvas.height;
                    if (!state.done && !state.error) requestAnimationFrame(poll);
                    return;
                }
                const line = canvas.getContext('2d').getImageData(16, 24, echo ? 512 : 256, 1).data;
                let id = 0;
                for (let i = 0; i < 16; ++i) if (line[4*(16*i+8)] > 127) id |= 1 << i;
                if (!id || (rows.length && id < rows.at(-1)[0])) state.error = 'Bad canvas sequence';
                if (!rows.length || id > rows.at(-1)[0]) rows.push([id, performance.now()]);
                if (echo) {
                    let reply = 0;
                    for (let i = 0; i < 16; ++i)
                        if (line[4*(256+16*i+8)] > 127) reply |= 1 << i;
                    if (reply && reply !== state.replies.at(-1)?.[0]) {
                        state.replies.push([reply, performance.now()]);
                        state.replyFrames.push([reply, id, state.rgbTiming.length - 1]);
                    }
                    const now = performance.now();
                    if (state.probes.length < 60 && now - rows[0][1] >= 1000 + state.probes.length * 127) {
                        const n = state.probes.length + 1;
                        state.probes.push([n, now]);
                        input.send('fixture:' + n);
                    }
                }
                if (mode === 'switch' && rows.length >= 3 && !requested) {
                    requested = true;
                    window.rgbTestChannel.close();
                }
                if (mode === 'rgb' && rows.at(-1)[1] - rows[0][1] >= 9100) state.done = true;
            } else if (mode === 'freecad' && (state.nativeSize || video.videoWidth)) {
                state.error = 'FreeCAD RGB unavailable';
            } else if (mode === 'restore' && state.popup) {
                state.error = 'RGB closed during a temporary window transition';
            } else if (mode === 'idle-switch' && requested) {
                if (video.videoWidth && video.readyState >= 2) {
                    state.fallback = state.done = true;
                    state.fallbackMs = performance.now() - requested;
                    if (video.videoWidth !== 320 || video.videoHeight !== 160)
                        state.error = 'Unexpected idle fallback dimensions';
                } else if (performance.now() - requested > 3000) {
                    state.error = 'RGB shutdown stalled on an idle window';
                }
            } else if (mode === 'delayed' && state.popup && video.videoWidth && video.readyState >= 2) {
                state.fallback = state.done = true;
                state.fallbackSize = [video.videoWidth, video.videoHeight];
                if (video.videoWidth !== 240 || video.videoHeight !== 160)
                    state.error = 'Unexpected fallback window size';
            } else if ((requested || mode === 'legacy' || mode === 'decline') &&
                video.videoWidth && video.getVideoPlaybackQuality().totalVideoFrames >= 3) {
                state.fallback = mode !== 'legacy';
                state.done = true;
            }
            if (!state.done && !state.error) requestAnimationFrame(poll);
        }
        requestAnimationFrame(poll);
        await signal.onmessage({data: JSON.stringify({type: 'offer', sdp})});
        const deadline = performance.now() + 1500;
        while (peer.iceGatheringState !== 'complete' && performance.now() < deadline)
            await new Promise(r => setTimeout(r, 10));
        if (!pending.some(m => m.type === 'answer')) throw new Error('Missing portal SDP answer');
        return peer.localDescription.sdp;
    };
}
