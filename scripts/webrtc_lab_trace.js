// Inject before navigation in an isolated player only. Never log payloads or addresses.
(() => {
    if (window !== top || location.pathname !== '/stream.html') return;
    const now = () => performance.now();
    const probe = window.labVideoProbe ?? 'main';
    if (!['main', 'count', 'worker'].includes(probe)) throw Error('Unknown video probe');
    const expected = window.labExpectedMask ?? 'portal-mask-br-v2';
    if (!['portal-mask-br-v2', 'portal-mask-br-v3', 'portal-mask-br-v3-dual'].includes(expected)) throw Error('Unknown lab protocol');
    const split = expected === 'portal-mask-br-v3-dual';
    const trace = window.labTrace = {
        events: [], frames: [], net: [], inputs: [], flow: {}, long: [], active: false,
        videoProbe: probe, pendingSamples: 0, skippedSamples: 0, sampleStatus: 'running'
    };
    const event = (...args) => trace.events.push([now(), ...args]);
    // Stop creating samples first. Never date a frame by a delayed worker reply.
    let samplerWorker, finished;
    window.labFinish = () => finished ??= (async () => {
        trace.active = false;
        const deadline = now() + 500;
        while (trace.pendingSamples && !trace.probeError && now() < deadline)
            await new Promise(resolve => setTimeout(resolve, 5));
        samplerWorker?.terminate();
        trace.sampleStatus = trace.probeError ? 'error' : trace.pendingSamples ? 'timeout' :
            trace.skippedSamples ? 'skipped' : !trace.rgbCount && probe === 'count' ? 'count' : 'complete';
        return structuredClone(trace);
    })();
    const ok = () => !document.hidden && document.hasFocus();
    let peer, guard, rgb, part, previous, ready = false;
    const signal = () => {
        if (ready && ok() && guard?.readyState === 'open' && !trace.ack) {
            guard.send('visible:1920x1080');
            trace.ack = true;
        }
    };
    for (const key of ['blur', 'focus', 'visibilitychange']) {
        (key === 'visibilitychange' ? document : window).addEventListener(key, () => {
            event(key, ok());
            if (trace.active && !ok()) trace.invalid = 'background';
        });
    }
    if (PerformanceObserver.supportedEntryTypes.includes('longtask')) {
        new PerformanceObserver(list => {
            for (const task of list.getEntries()) trace.long.push([task.startTime, task.duration]);
        }).observe({type: 'longtask', buffered: true});
    }
    function fragment({data}) {
        if (!(data instanceof ArrayBuffer)) return;
        if (!part) {
            if (data.byteLength !== 8) { trace.invalid = 'header'; return; }
            const header = new DataView(data);
            if (header.getUint16(4, true) !== 1920 || header.getUint16(6, true) !== 1080)
                trace.invalid = 'rgb size';
            part = trace.partial = {header: now(), bytes: header.getUint32(0, true), chunks: [], size: 0};
            return;
        }
        part.chunks.push([now(), data.byteLength]);
        part.size += data.byteLength;
    }
    window.RTCPeerConnection = new Proxy(RTCPeerConnection, {
        construct(Target, args) {
            if (peer) trace.invalid = 'new peer';
            peer = new Target(...args);
            function connection() {
                event('rtc', peer.connectionState, peer.iceConnectionState);
                if (trace.active && peer.connectionState !== 'connected') trace.invalid = 'connection';
            }
            peer.addEventListener('connectionstatechange', connection);
            peer.addEventListener('iceconnectionstatechange', connection);
            peer.addEventListener('datachannel', ({channel}) => {
                if (channel.label === 'lab-h264-visible') guard = channel;
                if (channel.label === 'portal-motion-v3') {
                    if (!split || trace.motionLane || channel.protocol !== expected || channel.ordered ||
                        channel.maxRetransmits !== 0 || channel.maxPacketLifeTime !== null) trace.invalid = 'motion protocol';
                    trace.motionLane = {messages: 0, bytes: 0};
                    channel.addEventListener('message', ({data}) => {
                        trace.motionLane.messages++;
                        trace.motionLane.bytes += data.byteLength;
                    }, true);
                }
                if (channel.label === 'portal-rgb-v1') {
                    rgb = channel;
                    trace.protocol = rgb.protocol;
                    if (rgb.protocol !== expected || !rgb.ordered || rgb.maxRetransmits !== null ||
                        rgb.maxPacketLifeTime !== null) trace.invalid = 'protocol';
                    rgb.addEventListener('message', fragment, true);
                }
                channel.addEventListener('close', () => event('close', channel.label));
            });
            return peer;
        }
    });
    const workers = new WeakSet();
    const post = Worker.prototype.postMessage;
    Worker.prototype.postMessage = function(msg, ...rest) {
        if (rgb && msg?.packet instanceof ArrayBuffer) {
            const wire = new DataView(msg.packet);
            const id = wire.getUint32(0, true), base = wire.getUint32(4, true);
            const transient = split && msg.transient === true;
            const record = transient ? {header: msg.firstPart, bytes: msg.packet.byteLength, transient} : part;
            if (!record || !Number.isFinite(record.header) || (!transient && (part.bytes !== part.size || part.size !== msg.packet.byteLength)))
                trace.invalid = 'fragment mismatch';
            if (trace.flow[id] || id <= base || (base && !trace.flow[base])) trace.invalid = 'reference';
            const row = trace.flow[id] = {...record, id, base, worker: now()};
            if ((split || expected === 'portal-mask-br-v3') && base) {
                const ref = trace.flow[base];
                const ack = ref?.submitted ?? (split ? ref?.received : undefined);
                if (ref?.transient) trace.invalid = 'motion used as reference';
                if (!Number.isFinite(ack) || ack > row.header) trace.invalid = 'unconfirmed base';
                else row.baseAckAgeMs = row.header - ack;
            }
            if (!transient) { delete trace.partial; part = null; }
            if (msg.buffer) msg.trace = true;
            if (!workers.has(this)) {
                workers.add(this);
                this.addEventListener('message', ({data}) => {
                    const row = trace.flow[data?.id];
                    if (row) Object.assign(row, {returned: now(), times: data.times, drawn: data.drawn});
                }, true);
            }
        }
        return post.call(this, msg, ...rest);
    };
    const send = RTCDataChannel.prototype.send;
    RTCDataChannel.prototype.send = function(data) {
        const t = now();
        const result = send.call(this, data);
        if (trace.active && this.label === 'input-reliable' && data === '{"type":"request_keyframe"}')
            event('request_keyframe');
        if (this === rgb && data instanceof ArrayBuffer && [4, 8].includes(data.byteLength)) {
            const view = new DataView(data);
            const row = trace.flow[view.getUint32(0, true)];
            if (row && data.byteLength === 4) row.submitted = t;
            if (row && data.byteLength === 8 && view.getUint32(4, true) === 0x32564352)
                row.received = t;
        }
        if (trace.active && this.label.startsWith('input-') && data instanceof ArrayBuffer) {
            const v = new DataView(data);
            const kind = v.getUint8(0);
            if (kind === 1 && data.byteLength === 9)
                trace.inputs.push([t, kind, this.bufferedAmount, v.getUint16(1, true)]);
            if (kind === 2 && data.byteLength === 4)
                trace.inputs.push([t, kind, this.bufferedAmount, v.getUint8(2)]);
            if (kind === 3 && data.byteLength === 5) trace.inputs.push([t, kind, this.bufferedAmount]);
        }
        return result;
    };
    function changed(px, stride, offset, step) {
        let n = 0, i = 0;
        const sample = new Uint8Array(128 * 72);
        for (let y = 0; y < 72; y++) {
            let pos = offset + y * stride;
            for (let x = 0; x < 128; x++, pos += step) {
                sample[i] = px[pos];
                if (previous && Math.abs(previous[i] - sample[i]) > 12) n++;
                i++;
            }
        }
        previous = sample;
        return n;
    }
    const put = CanvasRenderingContext2D.prototype.putImageData;
    CanvasRenderingContext2D.prototype.putImageData = function(img, ...args) {
        const result = put.call(this, img, ...args);
        if (this.canvas.id === 'remote-rgb') {
            const t = now();
            trace.rgbCount = (trace.rgbCount || 0) + 1;
            if (img.width !== 1920 || img.height !== 1080) trace.invalid = 'canvas size';
            const n = changed(img.data, 1920 * 40, (250 * 1920 + 470) * 4 + 1, 40);
            if (trace.active) trace.frames.push([t, trace.rgbCount, n, null, now() - t, ok()]);
        }
        return result;
    };
    // Both paths use the same crop, downsampling and change threshold. A worker
    // reply fills its original callback row, never a new presentation timestamp.
    function sample(ctx, image) {
        ctx.drawImage(image, 470, 250, 1280, 720, 0, 0, 128, 72);
        return changed(ctx.getImageData(0, 0, 128, 72).data, 512, 1, 4);
    }
    function sampler() {
        const ctx = new OffscreenCanvas(128, 72).getContext('2d', {willReadFrequently: true});
        self.onmessage = ({data: {id, image}}) => {
            const t = performance.now();
            try {
                const n = sample(ctx, image);
                self.postMessage({id, n, ms: performance.now() - t});
            } finally {
                image.close();
            }
        };
    }
    document.addEventListener('DOMContentLoaded', () => {
        const video = document.querySelector('#remote-video');
        let ctx, worker, primed = false;
        const pending = new Map();
        if (probe === 'main') {
            const canvas = document.createElement('canvas');
            canvas.width = 128;
            canvas.height = 72;
            ctx = canvas.getContext('2d', {willReadFrequently: true});
        } else if (probe === 'worker') {
            const source = `let previous;\n${changed}\n${sample}\n(${sampler})();`;
            const url = URL.createObjectURL(new Blob([source], {type: 'text/javascript'}));
            try { worker = new Worker(url); } finally { URL.revokeObjectURL(url); }
            samplerWorker = worker;
            worker.onerror = worker.onmessageerror = () => { trace.probeError = 'worker'; };
            worker.onmessage = ({data: {id, n, ms}}) => {
                const row = pending.get(id);
                if (!row || !Number.isInteger(n) || n < 0 || n > 9216 || !Number.isFinite(ms) || ms < 0) {
                    trace.probeError = 'reply'; return;
                }
                pending.delete(id);
                trace.pendingSamples = pending.size;
                row[2] = n;
                row[9] = ms;
                row[10] = now() - row[0];
            };
            window.addEventListener('pagehide', () => worker.terminate(), {once: true});
        }
        function frame(_, meta) {
            video.requestVideoFrameCallback(frame);
            if (rgb || meta.width !== 1920 || meta.height !== 1080) {
                trace.invalid = 'source';
                return;
            }
            ready = true;
            signal();
            // Keep metadata only. A long idle gap before the drag must not be
            // attributed to the first callback or included in motion samples.
            if (!trace.frames.length) {
                const stamp = {
                    callback: now(), presented: meta.presentedFrames, rtp: meta.rtpTimestamp,
                    receive: meta.receiveTime, presentation: meta.presentationTime,
                    expected: meta.expectedDisplayTime, processing: meta.processingDuration
                };
                if (trace.active) trace.firstActive = stamp;
                else trace.lastIdle = stamp;
            }
            if (finished || (!trace.active && primed)) return;
            primed = true;
            const t = now();
            const row = [t, meta.presentedFrames, null, meta.mediaTime, 0, ok(),
                meta.rtpTimestamp, meta.expectedDisplayTime, meta.receiveTime];
            try {
                if (ctx) row[2] = sample(ctx, video);
                if (worker && !trace.probeError) {
                    const id = meta.presentedFrames;
                    if (pending.has(id)) trace.invalid = 'duplicate presentation';
                    else if (pending.size >= 2) trace.skippedSamples++;
                    else {
                        const image = new VideoFrame(video);
                        try { worker.postMessage({id, image}, [image]); }
                        catch (e) { image.close(); throw e; }
                        pending.set(id, row);
                        trace.pendingSamples = pending.size;
                    }
                }
            } catch (e) {
                if (!trace.active && e.name === 'InvalidStateError') {
                    // Edge may announce the first frame before it can be cloned.
                    // Retry only during warm-up; never discard a measured callback.
                    primed = false;
                    event('probe warmup retry');
                } else trace.probeError = 'video probe: ' + e.name;
            }
            if (trace.active) trace.frames.push(row);
            row[4] = now() - t;
        }
        video.requestVideoFrameCallback(frame);
    });
    window.labStats = async () => {
        if (!peer) return;
        signal();
        const result = {t: now(), rtc: peer.connectionState, focused: ok()};
        const stats = await peer.getStats();
        result.completed = now();
        const video = document.querySelector('#remote-video');
        if (!rgb && video?.getVideoPlaybackQuality) {
            const quality = video.getVideoPlaybackQuality();
            result.videoTotal = quality.totalVideoFrames;
            result.videoDropped = quality.droppedVideoFrames;
        }
        for (const s of stats.values()) {
            if (s.type === 'transport' && s.selectedCandidatePairId) {
                const p = stats.get(s.selectedCandidatePairId);
                const local = stats.get(p.localCandidateId);
                Object.assign(result, {dtls: s.dtlsState, rtt: p.currentRoundTripTime,
                    local: local.candidateType, remote: stats.get(p.remoteCandidateId).candidateType,
                    protocol: local.protocol, bytes: p.bytesReceived});
            }
            if (s.type === 'inbound-rtp' && s.kind === 'video') {
                result.codec = stats.get(s.codecId)?.mimeType;
                for (const k of ['framesReceived', 'framesDecoded', 'framesDropped', 'freezeCount',
                    'bytesReceived', 'packetsReceived', 'packetsLost', 'nackCount', 'pliCount',
                    'jitterBufferDelay', 'jitterBufferEmittedCount', 'keyFramesDecoded', 'jitter',
                    'framesRendered', 'totalDecodeTime', 'decoderImplementation', 'powerEfficientDecoder'])
                    result[k] = s[k];
            }
        }
        trace.net.push(result);
        return result;
    };
    setInterval(() => window.labStats().catch(() => event('stats failure')), 500);
})();
