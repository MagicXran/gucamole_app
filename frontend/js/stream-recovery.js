const DECODING_CACHE_PREFIX = 'portal.media.decoding.v1';

function sdpKey(sdp, userAgent) {
    const value = userAgent + '\n' + sdp;
    let hash = 2166136261;
    for (let i = 0; i < value.length; i++) {
        hash ^= value.charCodeAt(i);
        hash = Math.imul(hash, 16777619);
    }
    return DECODING_CACHE_PREFIX + '.' + (hash >>> 0).toString(16);
}

export async function cachedDecodingInfo(sdp, options = {}) {
    const media = options.mediaCapabilities || globalThis.navigator?.mediaCapabilities;
    const storage = options.storage === undefined ? globalThis.localStorage : options.storage;
    if (!media || typeof media.decodingInfo !== 'function') return null;

    const key = sdpKey(String(sdp || ''), options.userAgent || globalThis.navigator?.userAgent || '');
    if (storage) {
        try {
            const saved = JSON.parse(storage.getItem(key) || 'null');
            if (saved && typeof saved.supported === 'boolean' &&
                typeof saved.smooth === 'boolean' && typeof saved.powerEfficient === 'boolean') return saved;
        } catch (_) { /* Ignore stale or inaccessible browser storage. */ }
    }

    try {
        const result = await media.decodingInfo({ type: 'webrtc', sdp: String(sdp || ''), latency: 0.03 });
        const compact = {
            supported: result.supported === true,
            smooth: result.smooth === true,
            powerEfficient: result.powerEfficient === true,
        };
        if (storage) {
            try { storage.setItem(key, JSON.stringify(compact)); } catch (_) { /* Storage is advisory only. */ }
        }
        return compact;
    } catch (_) {
        return null;
    }
}

export function jitterTargets(rttMs) {
    if (!Number.isFinite(rttMs) || rttMs < 0) return null;
    if (rttMs < 3) return { playoutDelayHint: 0, jitterBufferTarget: 0 };
    if (rttMs < 20) return { playoutDelayHint: null, jitterBufferTarget: null };
    const target = rttMs >= 80 ? 50 : 30;
    return { playoutDelayHint: target, jitterBufferTarget: target };
}

export function createJitterBufferController(peer, receiver, options = {}) {
    const setTimer = options.setTimeout || globalThis.setTimeout;
    const clearTimer = options.clearTimeout || globalThis.clearTimeout;
    let timer = null;
    let disposed = false;
    let previous = null;
    let stableSamples = 0;

    function apply(rttMs) {
        const targets = jitterTargets(rttMs);
        if (!targets || !receiver) return;
        for (const [key, value] of Object.entries(targets)) {
            try { if (key in receiver) receiver[key] = value; } catch (_) { /* Browser implementation may reject a hint. */ }
        }
    }

    async function probe() {
        if (disposed) return;
        let rtt = null;
        try {
            const stats = await peer.getStats();
            stats.forEach((row) => {
                if (row.type === 'candidate-pair' && row.state === 'succeeded' &&
                    row.currentRoundTripTime != null && (row.selected || row.nominated)) {
                    rtt = row.currentRoundTripTime * 1000;
                }
            });
            if (rtt == null) stats.forEach((row) => {
                if (rtt == null && row.type === 'candidate-pair' && row.state === 'succeeded' &&
                    row.currentRoundTripTime != null) rtt = row.currentRoundTripTime * 1000;
            });
        } catch (_) { /* Stats are best-effort and must not affect playback. */ }

        if (rtt != null) {
            apply(rtt);
            if (previous != null && Math.abs(previous - rtt) < 5) stableSamples++;
            else stableSamples = 0;
            previous = rtt;
        }
        const delay = previous == null ? 900 : (stableSamples >= 3 ? 5000 : (stableSamples === 0 ? 400 : 900));
        if (!disposed) timer = setTimer(probe, delay);
    }

    timer = setTimer(probe, 400);
    return { dispose() { disposed = true; if (timer != null) clearTimer(timer); } };
}

export async function detectClientDecodeHints(options = {}) {
    const cacheKey = 'portal.client.decode.hints.v1';
    const media = options.mediaCapabilities || globalThis.navigator?.mediaCapabilities;
    const storage = options.storage === undefined ? globalThis.localStorage : options.storage;
    const params = options.params || (typeof globalThis.location?.search === 'string'
        ? new URLSearchParams(globalThis.location.search) : null);
    const paramProfile = (params && params.get('profile') || '').trim().toLowerCase();
    const paramCpu = (params && params.get('cpu_client') || '').trim().toLowerCase();
    if (paramProfile === 'baseline' || paramProfile === 'main' || paramProfile === 'high') {
        const cpuOnly = paramCpu === '1' ? true : (paramCpu === '0' ? false : paramProfile === 'baseline');
        return { profile: paramProfile, cpu_only: cpuOnly };
    }
    if (paramCpu === '1' || paramCpu === '0') {
        const cpuOnly = paramCpu === '1';
        return { profile: cpuOnly ? 'baseline' : 'main', cpu_only: cpuOnly };
    }
    if (storage) {
        try {
            const saved = JSON.parse(storage.getItem(cacheKey) || 'null');
            if (saved && (saved.profile === 'baseline' || saved.profile === 'main') &&
                typeof saved.cpu_only === 'boolean') return saved;
        } catch (_) { /* Advisory cache only. */ }
    }
    if (!media || typeof media.decodingInfo !== 'function') {
        return { profile: 'baseline', cpu_only: true };
    }
    try {
        const probe = Promise.resolve(media.decodingInfo({
            type: 'media-source',
            video: {
                contentType: 'video/mp4; codecs="avc1.4d002a"',
                width: 1920,
                height: 1080,
                bitrate: 4000000,
                framerate: 60,
            },
        }));
        const timeout = new Promise((resolve) => setTimeout(() => resolve(null), options.timeoutMs || 150));
        const info = await Promise.race([probe, timeout]);
        if (!info) return { profile: 'baseline', cpu_only: true };
        const cpuOnly = !(info.supported === true && info.powerEfficient === true);
        const result = { profile: cpuOnly ? 'baseline' : 'main', cpu_only: cpuOnly };
        if (storage) {
            try { storage.setItem(cacheKey, JSON.stringify(result)); } catch (_) {}
        }
        return result;
    } catch (_) {
        return { profile: 'baseline', cpu_only: true };
    }
}

export function createPresentationWatchdog(options) {
    let previousDecoded = null;
    let suspectSince = null;
    let recoveredAt = null;
    let stageTwoSent = false;

    return {
        check(decoded, now, lastVideoFrameAt, suppressed) {
            if (suppressed || !Number.isFinite(decoded) || !Number.isFinite(now)) {
                previousDecoded = decoded;
                suspectSince = null;
                recoveredAt = null;
                stageTwoSent = false;
                return null;
            }
            const advancing = previousDecoded != null && decoded > previousDecoded;
            previousDecoded = decoded;
            if (Number.isFinite(lastVideoFrameAt) && now - lastVideoFrameAt < 1500) {
                suspectSince = null;
                recoveredAt = null;
                stageTwoSent = false;
                return null;
            }
            if (advancing) {
                if (suspectSince == null) suspectSince = now;
            }
            if (suspectSince != null && recoveredAt == null && now - suspectSince >= 2000) {
                recoveredAt = now;
                options.rebind();
                options.requestKeyframe();
                return 1;
            }
            if (recoveredAt != null && !stageTwoSent && now - recoveredAt >= 4000) {
                stageTwoSent = true;
                options.onPersistentFreeze();
                return 2;
            }
            return null;
        },
    };
}
