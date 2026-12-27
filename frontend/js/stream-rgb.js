// Reliable, ordered DataChannel. Frame length is a separate binary message.
export function receiver(deliver, onReuse = null) {
    let target, width, height, offset = 0, last = 0;
    return data => {
        if (!(data instanceof ArrayBuffer)) throw new Error('Non-binary RGB data');
        if (!target) {
            if (data.byteLength !== 8) throw new Error('Bad RGB header');
            const header = new DataView(data);
            const n = header.getUint32(0, true);
            width = header.getUint16(4, true);
            height = header.getUint16(6, true);
            if (width < 64 || width > 1920 || height < 64 || height > 1080)
                throw new Error('Invalid native window size');
            if (n === 0 && onReuse) {
                onReuse(width, height);
                return;
            }
            if (n < 9 || n > 1458333) throw new Error('Invalid RGB frame length');
            target = new Uint8Array(n);
            offset = 0;
            return;
        }
        if (!data.byteLength || data.byteLength > 61440 || offset + data.byteLength > target.length)
            throw new Error('Invalid RGB fragment');
        target.set(new Uint8Array(data), offset);
        offset += data.byteLength;
        if (offset !== target.length) return;
        const packet = target.buffer;
        target = null;
        const id = new DataView(packet).getUint32(0, true);
        if (id <= last || id === 0xffffffff) throw new Error('Invalid RGB sequence');
        last = id;
        deliver(id, packet, width, height);
    };
}

// Both reliable lanes carry bytes of the same compressed picture. Either
// lane may lead, but both must see the same ordered list of frame IDs.
export function dualReceiver(deliver) {
    const frames = new Map();
    return [0, 1].map(index => {
        let part, offset, end, last = 0;
        return data => {
            if (!(data instanceof ArrayBuffer)) throw new Error('Non-binary RGB part');
            if (!part) {
                if (data.byteLength !== 12) throw new Error('Bad dual RGB header');
                const header = new DataView(data);
                const size = header.getUint32(0, true);
                const width = header.getUint16(4, true), height = header.getUint16(6, true);
                const id = header.getUint32(8, true);
                if (size < 9 || size > 1458333 || width < 64 || width > 1920 || height < 64 ||
                    height > 1080 || id <= last || id === 0xffffffff)
                    throw new Error('Invalid dual RGB frame');
                for (const [pending, item] of frames) {
                    if (!(item.lanes & (1 << index)) && pending !== id)
                        throw new Error('RGB paths disagree on frame order');
                    if (!(item.lanes & (1 << index))) break;
                }
                if (!frames.has(id)) {
                    if (frames.size >= 2) throw new Error('RGB frame window full');
                    frames.set(id, {bytes: new Uint8Array(size), width, height, lanes: 0, complete: 0});
                }
                part = frames.get(id);
                if (part.bytes.length !== size || part.width !== width || part.height !== height)
                    throw new Error('Conflicting RGB headers');
                last = id;
                part.lanes |= 1 << index;
                offset = index ? Math.floor(size / 2) : 0;
                end = index ? size : Math.floor(size / 2);
                return;
            }
            if (!data.byteLength || data.byteLength > 61440 || offset + data.byteLength > end)
                throw new Error('Invalid RGB part length');
            part.bytes.set(new Uint8Array(data), offset);
            offset += data.byteLength;
            if (offset < end) return;
            const frame = part;
            part = null;
            if (++frame.complete !== 2) return;
            if (frames.keys().next().value !== last || new DataView(frame.bytes.buffer).getUint32(0, true) !== last)
                throw new Error('Mismatched RGB picture');
            frames.delete(last);
            deliver(last, frame.bytes.buffer, frame.width, frame.height);
        };
    });
}

function secondaryPath(main, deliver, close, canRefresh) {
    const lanes = dualReceiver(deliver);
    let peer, extra, refresh = false;
    const fail = error => { console.warn(error.message || 'RGB secondary path closed'); close(); };
    async function negotiate(text) {
        if (peer || text.length > 16384) throw new Error('Unexpected RGB offer');
        const offer = JSON.parse(text);
        if (offer.count !== 2 || offer.index !== 1 || typeof offer.sdp !== 'string')
            throw new Error('Invalid RGB path offer');
        peer = new RTCPeerConnection({iceServers: []});
        peer.ondatachannel = ({channel}) => {
            if (extra || channel.label !== 'portal-rgb-part-v1') return fail(Error('Unexpected RGB path'));
            extra = channel;
            channel.binaryType = 'arraybuffer';
            channel.onclose = channel.onerror = close;
            channel.onmessage = ({data}) => {
                try { lanes[1](data); } catch (e) { fail(e); }
            };
        };
        peer.onconnectionstatechange = () => {
            if (peer.connectionState === 'failed') close();
        };
        await peer.setRemoteDescription({type: 'offer', sdp: offer.sdp});
        await peer.setLocalDescription(await peer.createAnswer());
        const deadline = performance.now() + 1500;
        while (peer.iceGatheringState !== 'complete' && performance.now() < deadline &&
               peer.connectionState !== 'closed') await new Promise(resolve => setTimeout(resolve, 10));
        if (main.readyState === 'open' && peer.connectionState !== 'closed') {
            refresh = offer.refresh === true && canRefresh === true;
            main.send((refresh ? 'REFRESH1\n' : '') + peer.localDescription.sdp);
        }
    }
    return {
        get refresh() { return refresh; },
        receive(data) {
            if (typeof data === 'string') return negotiate(data).catch(fail);
            if (!peer) throw new Error('Missing secondary RGB negotiation');
            lanes[0](data);
        },
        close() { peer?.close(); }
    };
}

// Each call reserves a deadline for one decoded image. A late image is
// submitted immediately rather than waiting for another display callback.
export function playbackClock(split = false) {
    if (split) {
        // The v2 sender can run above 60 Hz. Do not tax every decoded frame
        // with a fixed 60 Hz schedule. Only separate near-simultaneous bursts.
        let last = -Infinity;
        return (received, assembled = received) => {
            last = Math.max(received, Math.min(last + 8, received + 2, assembled + 6));
            return last;
        };
    }
    const period = 1000 / 60;
    let due = null;
    return (received, assembled = received) => {
        if (due === null || received - due >= period) {
            due = received + period + 4;
            return received;
        }
        // A late frame is the new time origin. Keeping an expired deadline
        // would disable smoothing indefinitely on a steady 60 Hz stream.
        // Leave time for the final canvas write. A slow decode has already
        // spent the smoothing budget; don't add another full delay to it.
        const deadline = Math.max(received, Math.min(due, received + 6, assembled + 12));
        due = deadline + period;
        return deadline;
    };
}

// MOV3 carries a complete delta against an acknowledged anchor. Incomplete
// frames never enter the decoder. Bound both lifetime and memory per viewer.
const crcTable = Uint32Array.from({length: 256}, (_, x) => {
    for (let i = 0; i < 8; i++) x = (x >>> 1) ^ (0xedb88320 & -(x & 1));
    return x;
});
function crc32(bytes) {
    let x = -1;
    for (let i = 0; i < bytes.length; i++) x = (x >>> 8) ^ crcTable[(x ^ bytes[i]) & 255];
    return ~x >>> 0;
}
export function motionReceiver(deliver, clock = () => performance.now()) {
    const frames = new Map();
    let last = 0;
    const stats = {expired: 0, duplicate: 0, corrupt: 0, stale: 0, complete: 0};
    function expire(t) {
        for (const [id, f] of frames) {
            if (id <= last || t - f.first >= 80) {
                frames.delete(id);
                stats.expired++;
            }
        }
    }
    function receive(data) {
        if (!(data instanceof ArrayBuffer) || data.byteLength < 25) throw Error('Short MOV3');
        const v = new DataView(data), t = clock();
        const id = v.getUint32(4, true), base = v.getUint32(8, true);
        const index = v.getUint16(12, true), total = v.getUint16(14, true);
        const size = v.getUint32(16, true), crc = v.getUint32(20, true);
        if (v.getUint32(0) !== 0x4d4f5633 || !base || id <= base || id === 0xffffffff ||
            size < 9 || size > 1458333 || total !== Math.ceil(size / 8192) || index >= total ||
            data.byteLength !== 24 + Math.min(8192, size - index * 8192)) throw Error('Bad MOV3');
        expire(t);
        if (id <= last) { stats.stale++; return; }
        let f = frames.get(id);
        if (!f) {
            if (frames.size >= 3) {
                const oldest = Math.min(...frames.keys());
                if (id < oldest) { stats.stale++; return; }
                frames.delete(oldest);
                stats.expired++;
            }
            f = {base, crc, first: t, bytes: new Uint8Array(size), seen: new Uint8Array(total), count: 0};
            frames.set(id, f);
        }
        if (f.base !== base || f.bytes.length !== size || f.crc !== crc) throw Error('Mixed MOV3');
        if (f.seen[index]) { stats.duplicate++; return; }
        f.seen[index] = 1;
        f.bytes.set(new Uint8Array(data, 24), index * 8192);
        if (++f.count !== total) return;
        frames.delete(id);
        const packet = new DataView(f.bytes.buffer);
        if (packet.getUint32(0, true) !== id || packet.getUint32(4, true) !== base || crc32(f.bytes) !== crc) {
            stats.corrupt++; return;
        }
        last = id;
        stats.complete++;
        expire(t);
        deliver(id, f.bytes.buffer, base, f.first);
    }
    return {receive, stats, sweep: () => expire(clock())};
}

export function attach(channel, video, onChange, motion = null, onFrame = null) {
    const split = channel.protocol === 'portal-mask-br-v3-dual';
    const stillOnly = channel.label === 'portal-still-rgb-v1';
    if (split !== !!motion || (split && (motion.label !== 'portal-motion-v3' || motion.protocol !== channel.protocol ||
        motion.ordered || motion.maxRetransmits !== 0 || motion.maxPacketLifeTime !== null ||
        !channel.ordered || channel.maxRetransmits !== null || channel.maxPacketLifeTime !== null)))
        throw Error('Invalid mask lanes');
    const confirmed = split || channel.protocol === 'portal-mask-br-v3';
    const receipts = confirmed || channel.protocol === 'portal-mask-br-v2';
    const temporal = receipts || channel.protocol === 'portal-mask-br-v1';
    const direct = new URLSearchParams(location.search).get('rgbDraw') === 'worker';
    if (direct && !receipts) throw Error('Worker drawing requires mask v2');
    if (split && direct) throw Error('Split mask requires main canvas');
    const maskWorker = split ? '/js/stream-mask-worker.js?motion=1' : confirmed ? '/js/stream-mask-worker.js?confirmed=1' : '/js/stream-mask-worker.js';
    const worker = new Worker(temporal ? maskWorker : '/js/stream-rgb-worker.js');
    const canvas = document.createElement('canvas');
    canvas.width = 1920;
    canvas.height = 1080;
    canvas.id = 'remote-rgb';
    canvas.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;margin:auto;z-index:2;pointer-events:none;object-fit:contain;background:#000' + (stillOnly ? ';visibility:hidden' : '');
    const ctx = direct ? null : canvas.getContext('2d', {alpha: false});
    const free = direct ? [] : Array.from({length: receipts ? 3 : 2}, () => new ArrayBuffer(1920 * 1080 * 4));
    let transferred = false;
    const pending = [];
    const decoded = [];
    const due = playbackClock(receipts);
    let refresh = null;
    let secondary;
    let readyCode = 0;
    let submitted = 0, newest = 0, active = 0, previous = 0, sweep;
    let closed = false, ready = false, started = false, counter = 0, since = performance.now();
    const first = stillOnly ? null : setTimeout(close, 5000);
    function close() {
        if (closed) return;
        closed = true;
        clearTimeout(first);
        if (refresh !== null) clearTimeout(refresh);
        decoded.length = 0;
        pending.length = 0;
        free.length = 0;
        secondary?.close();
        clearInterval(sweep);
        motion?.close();
        document.removeEventListener('visibilitychange', flushHidden);
        worker.terminate();
        canvas.remove();
        window.removeEventListener('pagehide', close);
        if (channel.readyState !== 'closed') channel.close();
        onChange(false);
    }
    function ack(id, received = false) {
        const buf = new ArrayBuffer(received ? 8 : 4);
        if (received) new DataView(buf).setUint32(4, 0x32564352, true); // RCV2
        new DataView(buf).setUint32(0, id, true);
        channel.send(buf);
    }
    function begin() {
        if (!closed && ready && channel.readyState === 'open' && (!motion || motion.readyState === 'open') && !started) {
            started = true;
            ack(readyCode);
        }
    }
    function deliver(id, packet, width, height, transient = false, firstPart = null) {
        if (split && !transient) {
            if (new DataView(packet).getUint32(4, true) !== active) throw Error('Unknown reliable base');
            previous = active;
            active = id;
        }
        newest = Math.max(newest, id);
        if (confirmed && (width !== 1920 || height !== 1080)) throw Error('Mask v3 requires 1080p');
        if (!started || closed || (direct ? pending.length >= 3 : !free.length))
            throw new Error('RGB decode queue overflow');
        const assembled = performance.now();
        pending.push({id, width, height, assembled, transient});
        if (direct) {
            if (width !== 1920 || height !== 1080) throw Error('Worker drawing requires 1080p');
            worker.postMessage({packet, assembled: performance.timeOrigin + assembled, submitted}, [packet]);
            ack(id, true);
            return;
        }
        const buffer = free.pop();
        worker.postMessage({packet, buffer, refresh: secondary?.refresh, submitted, transient, firstPart}, [packet, buffer]);
        // An assembled packet occupies a buffer until the normal Canvas ACK.
        if (receipts && !split) ack(id, true);
    }
    if (motion) {
        const parts = motionReceiver((id, packet, base, firstPart) => {
            // Reserve one buffer for an anchor, even if motion is saturating the worker.
            if (id <= newest || (base !== active && base !== previous) || free.length < 2) return;
            deliver(id, packet, 1920, 1080, true, firstPart);
        });
        sweep = setInterval(parts.sweep, 80);
        motion.binaryType = 'arraybuffer';
        motion.onopen = begin;
        motion.onerror = motion.onclose = close;
        motion.onmessage = ({data}) => {
            try { parts.receive(data); } catch (e) { console.warn(e.message); close(); }
        };
    }
    const receive = receiver(deliver, stillOnly ? (w, h) => {
        if (!started || closed) return;
        ack(0xFFFFFFFE);
        if (submitted && canvas.isConnected && w === canvas.width && h === canvas.height) {
            counter++;
            if (onFrame) onFrame(submitted);
        }
    } : null);
    channel.binaryType = 'arraybuffer';
    channel.onmessage = ({data}) => {
        try {
            if (secondary) secondary.receive(data);
            else receive(data);
        } catch (e) { console.warn(e.message); close(); }
    };
    channel.onopen = begin;
    channel.onclose = channel.onerror = worker.onerror = close;
    worker.onmessage = ({data}) => {
        if (closed) return;
        if (data.error) { console.warn(data.error); return close(); }
        if (data.ready) {
            if (ready || temporal !== (data.mask === true) || confirmed !== (data.confirmed === true)) return close();
            if (direct && !transferred) {
                try {
                    if (!data.canDraw) throw Error('Worker drawing unavailable');
                    const surface = canvas.transferControlToOffscreen();
                    transferred = true;
                    worker.postMessage({surface, hidden: document.hidden}, [surface]);
                    return;
                } catch (e) { console.warn(e.message); return close(); }
            }
            if (direct !== (data.drawing === true)) return close();
            if (temporal) readyCode = split ? 0x334c444d : confirmed ? 0x334b534d : receipts ? 0x324b534d : 0x314b534d;
            if (data.reference && channel.protocol === 'portal-rgb-ref-v1') readyCode = 0x31464552;
            if (data.reference && channel.protocol === 'portal-rgb-ref-dual-v1') {
                secondary = secondaryPath(channel, deliver, close, data.refresh);
                readyCode = 0x32464552;
            }
            if (stillOnly) readyCode = 0x32545353; // "SST2": supports 8-byte reuse header
            ready = true;
            begin();
            return;
        }
        const picture = pending.shift();
        if (channel.readyState !== 'open' || !picture || picture.id !== data.id ||
            direct !== (data.drawn === true)) return close();
        if (direct) return present({picture, data});
        decoded.push({picture, data, deadline: due(performance.now(), picture.assembled)});
        if (document.hidden) return flushHidden();
        if (refresh === null) paint();
    };
    function flushHidden() {
        if (closed) return;
        if (transferred) return worker.postMessage({hidden: document.hidden});
        if (!document.hidden) return;
        if (refresh !== null) clearTimeout(refresh);
        refresh = null;
        while (decoded.length) present(decoded.shift());
    }
    function paint() {
        refresh = null;
        if (closed || !decoded.length) return;
        const wait = decoded[0].deadline - performance.now();
        if (wait >= 1) {
            refresh = setTimeout(paint, wait);
            return;
        }
        present(decoded.shift());
        if (!closed && decoded.length) refresh = setTimeout(paint, 0);
    }
    function present({picture, data}) {
        if (closed) return;
        try {
            if (split && data.id <= submitted) {
                // A late anchor must be retained and acknowledged, never painted backwards.
                free.push(data.buffer);
                if (!picture.transient) ack(data.id, true);
                return;
            }
            const resized = picture.width !== canvas.width || picture.height !== canvas.height;
            if (resized) {
                canvas.width = picture.width;
                canvas.height = picture.height;
            }
            if (!direct) {
                ctx.putImageData(
                    new ImageData(new Uint8ClampedArray(data.buffer), 1920, 1080),
                    0,
                    0,
                    0,
                    0,
                    picture.width,
                    picture.height
                );
                free.push(data.buffer);
            }
            if (!canvas.isConnected || resized) {
                clearTimeout(first);
                if (!canvas.isConnected) video.parentElement.appendChild(canvas);
                onChange(true, picture.width, picture.height);
            }
            counter++;
            if (!picture.transient) ack(data.id);
            submitted = data.id;
            if (onFrame) onFrame(data.id);
        } catch (e) { console.warn(e.message); close(); }
    }
    document.addEventListener('visibilitychange', flushHidden);
    window.addEventListener('pagehide', close);
    return {
        close,
        setVisible(visible) {
            canvas.style.visibility = visible ? '' : 'hidden';
        },
        resize() {
            canvas.style.width = video.style.width || '100%';
            canvas.style.height = video.style.height || '100%';
            canvas.style.inset = video.style.position === 'absolute'
                ? video.style.top + ' auto auto ' + video.style.left : '0';
        },
        rate() {
            const now = performance.now(), fps = 1000 * counter / Math.max(1, now - since);
            counter = 0;
            since = now;
            return fps.toFixed(1);
        }
    };
}
