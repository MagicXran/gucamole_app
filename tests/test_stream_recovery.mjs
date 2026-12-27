import test from 'node:test';
import assert from 'node:assert/strict';
import {
    cachedDecodingInfo,
    createJitterBufferController,
    createPresentationWatchdog,
    jitterTargets,
} from '../frontend/js/stream-recovery.js';

test('jitter buffer follows RTT bands and leaves browser default in the middle band', () => {
    assert.deepEqual(jitterTargets(2.9), { playoutDelayHint: 0, jitterBufferTarget: 0 });
    assert.deepEqual(jitterTargets(12), { playoutDelayHint: null, jitterBufferTarget: null });
    assert.deepEqual(jitterTargets(30), { playoutDelayHint: 30, jitterBufferTarget: 30 });
    assert.deepEqual(jitterTargets(90), { playoutDelayHint: 50, jitterBufferTarget: 50 });
    assert.equal(jitterTargets(NaN), null);
});

test('jitter controller samples selected RTT, applies hints and cancels future probes', async () => {
    const jobs = new Map();
    let next = 1;
    const delays = [];
    const receiver = { playoutDelayHint: 0, jitterBufferTarget: 0 };
    const pc = { getStats: async () => new Map([['pair', {
        type: 'candidate-pair', state: 'succeeded', selected: true, currentRoundTripTime: 0.03,
    }]]) };
    const ctl = createJitterBufferController(pc, receiver, {
        setTimeout(fn, delay) { const id = next++; jobs.set(id, fn); delays.push(delay); return id; },
        clearTimeout(id) { jobs.delete(id); },
    });
    const [id, fn] = [...jobs.entries()][0];
    jobs.delete(id);
    await fn();
    assert.equal(receiver.playoutDelayHint, 30);
    assert.equal(receiver.jitterBufferTarget, 30);
    assert.deepEqual(delays, [400, 400]);
    ctl.dispose();
    assert.equal(jobs.size, 0);
});

test('decodingInfo is cached by user agent and SDP without persisting raw SDP', async () => {
    const values = new Map();
    let calls = 0;
    const storage = {
        getItem: (key) => values.get(key) || null,
        setItem: (key, value) => values.set(key, value),
    };
    const mediaCapabilities = { decodingInfo: async (config) => {
        calls++;
        assert.equal(config.type, 'webrtc');
        return { supported: true, smooth: true, powerEfficient: false };
    } };
    const opts = { storage, mediaCapabilities, userAgent: 'test-browser' };
    const first = await cachedDecodingInfo('v=0\no=- one', opts);
    const second = await cachedDecodingInfo('v=0\no=- one', opts);
    assert.deepEqual(first, { supported: true, smooth: true, powerEfficient: false });
    assert.deepEqual(second, first);
    assert.equal(calls, 1);
    assert.equal([...values.values()].some((value) => value.includes('v=0')), false);
});

test('presentation watchdog suppresses false positives and performs two recovery stages', () => {
    const events = [];
    const watchdog = createPresentationWatchdog({
        rebind: () => events.push('rebind'),
        requestKeyframe: () => events.push('keyframe'),
        onPersistentFreeze: () => events.push('fallback'),
    });
    assert.equal(watchdog.check(10, 1000, 0, true), null);
    assert.equal(watchdog.check(11, 2000, 0, false), null);
    assert.equal(watchdog.check(12, 3000, 0, false), null);
    assert.equal(watchdog.check(12, 4000, 0, false), 1);
    assert.deepEqual(events, ['rebind', 'keyframe']);
    assert.equal(watchdog.check(12, 8000, 0, false), 2);
    assert.deepEqual(events, ['rebind', 'keyframe', 'fallback']);
    assert.equal(watchdog.check(12, 9000, 0, true), null);
    assert.equal(watchdog.check(13, 10000, 9500, false), null);
});
