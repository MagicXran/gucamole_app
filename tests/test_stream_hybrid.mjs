import test from 'node:test';
import assert from 'node:assert/strict';
import {
    aspectMatches,
    computeTargetResolution,
    configureLowLatencyReceiver,
    createHybridMotionController,
    normalizeResolutionMode,
} from '../frontend/js/stream-hybrid.js';

test('configureLowLatencyReceiver sets playoutDelayHint and jitterBufferTarget to 0', () => {
    const receiver = { playoutDelayHint: null, jitterBufferTarget: 50 };
    const applied = configureLowLatencyReceiver(receiver);
    assert.deepEqual(applied, { playoutDelayHint: true, jitterBufferTarget: true });
    assert.equal(receiver.playoutDelayHint, 0);
    assert.equal(receiver.jitterBufferTarget, 0);
});

test('configureLowLatencyReceiver tolerates missing or throwing properties', () => {
    assert.deepEqual(configureLowLatencyReceiver(null), {
        playoutDelayHint: false,
        jitterBufferTarget: false,
    });
    const partial = {
        set playoutDelayHint(_) { throw new Error('readonly'); },
        get playoutDelayHint() { return 0; },
    };
    assert.deepEqual(configureLowLatencyReceiver(partial), {
        playoutDelayHint: false,
        jitterBufferTarget: false,
    });
});

test('createHybridMotionController hides RGB during motion and restores after still refinement', () => {
    const events = [];
    const timers = new Map();
    let nextId = 1;
    const ctrl = createHybridMotionController({
        enabled: true,
        stillDelayMs: 80,
        setRgbVisible: (v) => events.push(['vis', v]),
        requestStillRgb: (gen) => events.push(['req', gen]),
        setTimer: (fn, ms) => {
            const id = nextId++;
            timers.set(id, { fn, ms });
            return id;
        },
        clearTimer: (id) => timers.delete(id),
    });

    // Initial still frame arrives before motion
    assert.equal(ctrl.onRgbFrame(), true);
    assert.equal(ctrl.rgbVisible, true);
    assert.deepEqual(events, [['vis', true]]);

    // User starts dragging -> RGB hides immediately
    ctrl.onMotion();
    assert.equal(ctrl.state, 'motion');
    assert.equal(ctrl.rgbVisible, false);
    assert.deepEqual(events.at(-1), ['vis', false]);

    // Stale RGB frame arriving during motion must be ignored
    assert.equal(ctrl.onRgbFrame(), false);
    assert.equal(ctrl.rgbVisible, false);

    // User releases -> timer scheduled for 80 ms, not fired yet
    ctrl.onRelease();
    assert.equal(timers.size, 1);
    const [tid, entry] = [...timers.entries()][0];
    assert.equal(entry.ms, 80);

    // User drags again before 80 ms -> timer cancelled, no request sent
    ctrl.onMotion();
    assert.equal(timers.has(tid), false);
    assert.equal(events.filter((e) => e[0] === 'req').length, 0);

    // User releases and waits 80 ms -> still RGB requested
    ctrl.onRelease();
    assert.equal(timers.size, 1);
    [...timers.values()][0].fn();
    assert.equal(ctrl.state, 'waiting_still');
    assert.deepEqual(events.at(-1), ['req', ctrl.generation]);

    // Fresh RGB frame arrives while waiting_still -> RGB shown seamlessly
    assert.equal(ctrl.onRgbFrame(), true);
    assert.equal(ctrl.state, 'idle');
    assert.equal(ctrl.rgbVisible, true);
    assert.deepEqual(events.at(-1), ['vis', true]);

    ctrl.dispose();
});

test('camera coasting cannot be covered by a still frame, idle video does not cause a request loop', () => {
    const timers = new Map();
    let requests = 0;
    const ctrl = createHybridMotionController({
        enabled: true, stillDelayMs: 360,
        requestStillRgb: () => requests++,
        setTimer: (fn) => { timers.set(fn, fn); return fn; },
        clearTimer: (id) => timers.delete(id),
    });
    ctrl.onRgbFrame();
    for (const t of [0, 210, 420, 630, 730, 940]) ctrl.onVideoFrame(t, false);
    assert.equal(ctrl.rgbVisible, true);
    assert.equal(timers.size, 0);
    for (const t of [960, 980, 1000]) ctrl.onVideoFrame(t, false);
    assert.equal(ctrl.rgbVisible, false);
    assert.equal(ctrl.onRgbFrame(), false);
    assert.equal(timers.size, 1);
    ctrl.onMotion();
    ctrl.onVideoFrame(1020, true);
    assert.equal(timers.size, 0);
    ctrl.onRelease();
    for (const t of [1060, 1090, 1120]) ctrl.onVideoFrame(t, false);
    assert.equal(ctrl.onRgbFrame(), false);
    assert.equal(timers.size, 1);
    [...timers.values()][0]();
    assert.equal(requests, 1);
    assert.equal(ctrl.onRgbFrame(), true);
    ctrl.onVideoFrame(1340, false);
    assert.equal(ctrl.rgbVisible, true);
});

test('computeTargetResolution maps encoder-side presets and migrates legacy modes safely', () => {
    assert.deepEqual(
        computeTargetResolution({ mode: '1080p' }),
        { mode: '1080p', width: 1920, height: 1080 }
    );
    assert.deepEqual(
        computeTargetResolution({ mode: '720p' }),
        { mode: '720p', width: 1280, height: 720 }
    );
    assert.deepEqual(
        computeTargetResolution({ mode: '540p' }),
        { mode: '540p', width: 960, height: 540 }
    );
    // Legacy auto/native/unknown values safely fall back to 1080p without resizing app window.
    for (const legacy of ['auto', 'native', 'unknown', '', null, undefined]) {
        assert.equal(normalizeResolutionMode(legacy), '1080p');
        assert.deepEqual(
            computeTargetResolution({ mode: legacy }),
            { mode: '1080p', width: 1920, height: 1080 }
        );
    }
    // 1080p lossless RGB refinement aligns seamlessly over 1080p, 720p, and 540p H.264 streams.
    assert.equal(aspectMatches(1920, 1080, 1920, 1080), true);
    assert.equal(aspectMatches(1920, 1080, 1280, 720), true);
    assert.equal(aspectMatches(1920, 1080, 960, 540), true);
    assert.equal(aspectMatches(1920, 1080, 1280, 1024), false);
});

test('createHybridMotionController is a no-op when disabled', () => {
    const events = [];
    const ctrl = createHybridMotionController({
        enabled: false,
        setRgbVisible: (v) => events.push(v),
        requestStillRgb: () => events.push('req'),
    });
    ctrl.onMotion();
    ctrl.onRelease();
    assert.equal(ctrl.onRgbFrame(), true);
    assert.deepEqual(events, [true]);
});
