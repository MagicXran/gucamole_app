/**
 * 低延迟 WebRTC 接收端配置与动静双模切换控制器（纯 ES 模块，零构建依赖）。
 *
 * - 运动期（拖转/滚轮）：立即隐藏顶层高清 RGB Canvas，露出底层原生 <video>（H.264 4:2:0）。
 * - 静止期（松手/停顿 stillDelayMs）：通知服务端下发精修帧，收到新帧后无缝显示 RGB Canvas。
 */

export function configureLowLatencyReceiver(receiver) {
    const applied = { playoutDelayHint: false, jitterBufferTarget: false };
    if (!receiver) return applied;
    try {
        if ('playoutDelayHint' in receiver) {
            receiver.playoutDelayHint = 0;
            applied.playoutDelayHint = true;
        }
    } catch (_) { /* 浏览器不支持或只读时忽略 */ }
    try {
        if ('jitterBufferTarget' in receiver) {
            receiver.jitterBufferTarget = 0;
            applied.jitterBufferTarget = true;
        }
    } catch (_) { /* 浏览器不支持或只读时忽略 */ }
    return applied;
}

export const RESOLUTION_MODES = ['1080p', '720p', '540p'];

export function normalizeResolutionMode(mode) {
    if (RESOLUTION_MODES.includes(mode)) return mode;
    return '1080p';
}

export function aspectMatches(w1, h1, w2, h2) {
    if (!w1 || !h1 || !w2 || !h2) return true;
    return Math.abs((w1 / h1) - (w2 / h2)) < 0.02;
}

/**
 * 计算发往服务端的编码侧推流清晰度档位（不改变远端应用窗口尺寸）：
 * - 1080p: 1920×1080 原生编码 + 静止 1080p 无损 RGB 精修
 * - 720p:  1280×720 编码下采样（码率与编码耗时减半）+ 静止 1080p 无损 RGB 精修
 * - 540p:  960×540 精确 2×2 下采样（弱网/复杂模型极速流畅）+ 静止 1080p 无损 RGB 精修
 */
export function computeTargetResolution(options) {
    const mode = normalizeResolutionMode(options && options.mode);
    if (mode === '720p') {
        return { mode: '720p', width: 1280, height: 720 };
    }
    if (mode === '540p') {
        return { mode: '540p', width: 960, height: 540 };
    }
    return { mode: '1080p', width: 1920, height: 1080 };
}

export function createHybridMotionController(options) {
    const enabled = Boolean(options && options.enabled);
    const stillDelayMs = Math.max(0, Number(options && options.stillDelayMs != null ? options.stillDelayMs : 80));
    const setRgbVisible = (options && options.setRgbVisible) || function () {};
    const requestStillRgb = (options && options.requestStillRgb) || function () {};
    const setTimer = (options && options.setTimer) || function (fn, ms) { return setTimeout(fn, ms); };
    const clearTimer = (options && options.clearTimer) || function (id) { clearTimeout(id); };

    let state = 'idle'; // 'idle' | 'motion' | 'waiting_still'
    let generation = 0;
    let timerId = null;
    let rgbVisible = false;
    let previousVideoMs = null;
    let fastIntervals = 0;

    function cancelTimer() {
        if (timerId !== null) {
            clearTimer(timerId);
            timerId = null;
        }
    }

    function applyVisible(next) {
        if (rgbVisible !== next) {
            rgbVisible = next;
            setRgbVisible(next);
        }
    }

    function triggerStill() {
        timerId = null;
        if (!enabled || state !== 'motion') return;
        state = 'waiting_still';
        requestStillRgb(generation);
    }

    return {
        get state() { return state; },
        get generation() { return generation; },
        get rgbVisible() { return rgbVisible; },
        onMotion() {
            if (!enabled) return;
            generation++;
            cancelTimer();
            state = 'motion';
            applyVisible(false);
        },
        onRelease() {
            if (!enabled || state !== 'motion') return;
            cancelTimer();
            if (stillDelayMs === 0) {
                triggerStill();
            } else {
                timerId = setTimer(triggerStill, stillDelayMs);
            }
        },
        onVideoFrame(mediaMs, dragging) {
            if (!enabled || !Number.isFinite(mediaMs)) return;
            // Source timestamps, not arrival times. A network burst of idle
            // keepalives (~200 ms apart) must not hide the lossless canvas.
            const gap = previousVideoMs === null ? 0 : mediaMs - previousVideoMs;
            previousVideoMs = mediaMs;
            fastIntervals = gap > 0 && gap < 150 ? fastIntervals + 1 : 0;
            if (fastIntervals < 2 || dragging) return;
            // The camera can coast after mouseup. Keep displaying live video
            // until the cadence settles, including when a stale RGB arrives.
            this.onMotion();
            this.onRelease();
        },
        onRgbFrame() {
            if (!enabled) {
                applyVisible(true);
                return true;
            }
            if (state === 'motion') {
                return false;
            }
            state = 'idle';
            applyVisible(true);
            return true;
        },
        dispose() {
            cancelTimer();
        },
    };
}
