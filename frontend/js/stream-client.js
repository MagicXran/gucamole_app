/**
 * WebRTC 3D 仿真流化前端客户端（纯原生 JS，零构建步骤）
 * - 双 DataChannel 零粘滞 3D 键鼠协议 (input-unreliable / input-reliable)
 * - 硬件扫描码映射 (KeyboardEvent.code -> Windows Scancode) 与防卡键保护
 * - 5 秒 ICE 建连超时自动回退 Guacamole RDP
 * - 内嵌 4 并发分片上传与 Nginx X-Accel 高速下载抽屉
 */
(function () {
    'use strict';

    var params = new URLSearchParams(window.location.search);
    var sessionId = params.get('session_id') || '';
    var token = localStorage.getItem('portal_token') || '';

    if (!token) {
        window.location.href = '/login.html';
        return;
    }
    if (!sessionId) {
        document.getElementById('status-text').textContent = '缺少 session_id 参数';
        return;
    }

    var videoEl = document.getElementById('remote-video');
    var rgbViewer = null;
    var rgbActive = false;
    var rgbWidth = 0, rgbHeight = 0;
    var tileCanvasEl = null;
    var tileWidth = 0, tileHeight = 0;
    var clientDecodeHints = { profile: 'baseline', cpu_only: true };
    var lastSentResizeW = 0, lastSentResizeH = 0;
    var resizeDebounceTimer = null;
    var prevDecodedCount = null, prevStatsAt = 0;
    var overlayEl = document.getElementById('status-overlay');
    var statusTextEl = document.getElementById('status-text');
    var statusSubEl = document.getElementById('status-sub');
    var appNameEl = document.getElementById('hud-app-name');
    var tierBadgeEl = document.getElementById('hud-tier-badge');
    var metricsEl = document.getElementById('hud-metrics');
    var fallbackBtn = document.getElementById('btn-fallback');

    var pc = null;
    var ws = null;
    var supervisedExit = false;
    var dcUnreliable = null;
    var dcReliable = null;
    var mouseSeq = 0;
    var pressedKeys = new Set();
    var pressedButtons = new Map();
    var disconnectTimer = null;
    var fallbackTriggered = false;
    var mediaEnded = false;
    var workerDraw = params.get('rgbDraw') === 'worker';
    var hybridDisabled = params.get('hybrid') === '0';
    var hybridMode = params.get('hybrid') === '1' && !workerDraw;
    var hybridController = null;
    var freeCadMotion = false;
    var lastVideoFrameAt = 0;
    var dragStartedAt = 0;
    var lastKeyframeReqAt = 0;
    var maskOnly = workerDraw;
    var firstFrameTimer = null;
    var rdpActive = false;
    var remoteappFrame = document.getElementById('remoteapp-frame');
    var remoteappHost = null;
    // Wait for the portal policy before requesting a different engine.
    var allowGuacFallback = false;
    var iceTimeoutTimer = null;
    var heartbeatTimer = null;
    var statsTimer = null;
    var presentationTimer = null;
    var jitterController = null;
    var presentationWatchdog = null;
    var recoveryApiPromise = import('./stream-recovery.js?v=cpu60v1').catch(function (err) {
        console.warn('播放自愈模块加载失败', err.message);
        return null;
    });
    var currentPath = '';
    var policy = { allow_upload: true, allow_download: true };

    var TIER_LABELS = {
        GPU_HW_ZEROCOPY: { text: '硬件图形加速', cls: 'tier-gpu' },
        GPU_RENDER_CPU_ENC: { text: '混合图形加速', cls: 'tier-hybrid' },
        CPU_WARP_SOFT: { text: '高清交互引擎', cls: 'tier-cpu' },
        GUACAMOLE_RDP_FALLBACK: { text: '极速直连模式', cls: 'tier-fallback' },
    };

    // 常用物理按键 KeyboardEvent.code -> Windows Set-1 Scancode 映射
    var SCANCODE_MAP = {
        Escape: 0x01, Digit1: 0x02, Digit2: 0x03, Digit3: 0x04, Digit4: 0x05,
        Digit5: 0x06, Digit6: 0x07, Digit7: 0x08, Digit8: 0x09, Digit9: 0x0A, Digit0: 0x0B,
        Minus: 0x0C, Equal: 0x0D, Backspace: 0x0E, Tab: 0x0F,
        KeyQ: 0x10, KeyW: 0x11, KeyE: 0x12, KeyR: 0x13, KeyT: 0x14, KeyY: 0x15,
        KeyU: 0x16, KeyI: 0x17, KeyO: 0x18, KeyP: 0x19, BracketLeft: 0x1A, BracketRight: 0x1B,
        Enter: 0x1C, ControlLeft: 0x1D,
        KeyA: 0x1E, KeyS: 0x1F, KeyD: 0x20, KeyF: 0x21, KeyG: 0x22, KeyH: 0x23,
        KeyJ: 0x24, KeyK: 0x25, KeyL: 0x26, Semicolon: 0x27, Quote: 0x28, Backquote: 0x29,
        ShiftLeft: 0x2A, Backslash: 0x2B,
        KeyZ: 0x2C, KeyX: 0x2D, KeyC: 0x2E, KeyV: 0x2F, KeyB: 0x30, KeyN: 0x31,
        KeyM: 0x32, Comma: 0x33, Period: 0x34, Slash: 0x35, ShiftRight: 0x36,
        AltLeft: 0x38, Space: 0x39, CapsLock: 0x3A,
        F1: 0x3B, F2: 0x3C, F3: 0x3D, F4: 0x3E, F5: 0x3F, F6: 0x40,
        F7: 0x41, F8: 0x42, F9: 0x43, F10: 0x44, F11: 0x57, F12: 0x58,
        Home: 0xE047, ArrowUp: 0xE048, PageUp: 0xE049, ArrowLeft: 0xE04B,
        ArrowRight: 0xE04D, End: 0xE04F, ArrowDown: 0xE050, PageDown: 0xE051,
        Insert: 0xE052, Delete: 0xE053, ControlRight: 0xE01D, AltRight: 0xE038,
    };

    var MODIFIER_PAIRS = [
        [0x2A, 0x36, 'shiftKey'],
        [0x1D, 0xE01D, 'ctrlKey'],
        [0x38, 0xE038, 'altKey'],
    ];

    var MODIFIER_SCANCODES = {
        0x2A: true, 0x36: true,
        0x1D: true, 0xE01D: true,
        0x38: true, 0xE038: true,
    };

    function syncModifiersForKeyEvent(e, targetScancode) {
        if (MODIFIER_SCANCODES[targetScancode]) return;
        for (var i = 0; i < MODIFIER_PAIRS.length; i++) {
            var leftSc = MODIFIER_PAIRS[i][0];
            var rightSc = MODIFIER_PAIRS[i][1];
            var expected = Boolean(e[MODIFIER_PAIRS[i][2]]);
            var hasLeft = pressedKeys.has(leftSc);
            var hasRight = pressedKeys.has(rightSc);
            if (expected && !hasLeft && !hasRight) {
                pressedKeys.add(leftSc);
                sendKeyPacket(leftSc, 1);
            } else if (!expected) {
                if (hasLeft) {
                    pressedKeys.delete(leftSc);
                    sendKeyPacket(leftSc, 0);
                }
                if (hasRight) {
                    pressedKeys.delete(rightSc);
                    sendKeyPacket(rightSc, 0);
                }
            }
        }
    }

    function showToast(message, durationMs) {
        var container = document.getElementById('toast-container');
        var div = document.createElement('div');
        div.className = 'toast';
        div.textContent = message;
        container.appendChild(div);
        setTimeout(function () {
            if (div.parentNode) div.parentNode.removeChild(div);
        }, durationMs || 6000);
    }

    function updateTierBadge(tier) {
        var meta = TIER_LABELS[tier] || { text: tier || '未知档位', cls: 'tier-cpu' };
        tierBadgeEl.textContent = meta.text;
        tierBadgeEl.className = 'tier-badge ' + meta.cls;
    }

    async function apiFetch(url, options) {
        var opts = Object.assign({}, options || {});
        opts.headers = Object.assign({ Authorization: 'Bearer ' + token }, opts.headers || {});
        var resp = await fetch(url, opts);
        if (resp.status === 401) {
            window.location.href = '/login.html';
            throw new Error('登录已过期');
        }
        var data = await resp.json().catch(function () { return {}; });
        if (!resp.ok) throw new Error(data.detail || ('HTTP ' + resp.status));
        return data;
    }

    // A second navigation to a Guacamole launch URL creates another FreeCAD process.
    // Keep the original RDP transport in the portal across player reloads.
    function attachRemoteApp(meta) {
        var owner = window.opener;
        var id = 'remoteapp-' + sessionId;
        if (owner && !owner.closed && owner.location.origin === location.origin) {
            var doc = owner.document;
            remoteappHost = doc.getElementById(id);
            if (!remoteappHost && !meta.target_pid && !meta.rdp_active) {
                remoteappHost = doc.createElement('div');
                remoteappHost.id = id;
                remoteappHost.style.cssText = 'position:fixed;inset:0;z-index:2147483646;background:#172236;color:#fff;visibility:hidden';
                var back = doc.createElement('button');
                back.textContent = '返回门户';
                back.style.cssText = 'box-sizing:border-box;margin:4px 12px;padding:0 12px;min-height:0;height:28px;line-height:26px;cursor:pointer';
                remoteappHost.append(back, doc.createTextNode(appNameEl.textContent + ' · RDP'));
                var hiddenW = 1920;
                var hiddenH = 1080;
                var frame = doc.createElement('iframe');
                frame.title = 'RemoteApp';
                frame.style.cssText = 'position:absolute;top:36px;left:0;width:' + hiddenW + 'px;height:' + hiddenH + 'px;border:0;transform-origin:top center';
                frame.src = meta.remoteapp_url;
                remoteappHost.appendChild(frame);
                doc.body.appendChild(remoteappHost);
            }
            if (remoteappHost) {
                remoteappFrame = remoteappHost.querySelector('iframe');
                // Keep the full RDP work area. A shorter remote display clips the
                // status bar of windows restored at their previous coordinates.
                function fitRemoteApp() {
                    if (remoteappHost.style.visibility !== 'visible') return;
                    remoteappFrame.style.width = '100%';
                    remoteappFrame.style.height = '100%';
                    var height = remoteappHost.clientHeight;
                    if (height > 36) remoteappFrame.style.transform = 'scale(' + ((height - 36) / height) + ')';
                }
                remoteappHost._fitRemoteApp = fitRemoteApp;
                fitRemoteApp();
                owner.addEventListener('resize', fitRemoteApp);
                window.addEventListener('pagehide', function () {
                    if (!owner.closed) owner.removeEventListener('resize', fitRemoteApp);
                }, { once: true });
                remoteappHost.querySelector('button').onclick = function () {
                    remoteappHost.style.visibility = 'hidden';
                    window.focus();
                };
                return;
            }
        } else if (!meta.target_pid && !meta.rdp_active) {
            remoteappFrame.src = meta.remoteapp_url;
            return;
        }
        allowGuacFallback = false;
        fallbackBtn.style.display = 'none';
        showToast('原 RemoteApp 连接已关闭，无法切换 RDP。请先保存当前工作。');
    }

    function showRemoteApp() {
        if (remoteappHost) {
            remoteappHost.style.visibility = 'visible';
            if (typeof remoteappHost._fitRemoteApp === 'function') remoteappHost._fitRemoteApp();
            remoteappHost.ownerDocument.defaultView.focus();
        } else {
            remoteappFrame.style.visibility = 'visible';
        }
        remoteappFrame.focus();
    }

    function endMedia(reason) {
        if (mediaEnded || rdpActive || fallbackTriggered) return;
        mediaEnded = true;
        clearTimeout(firstFrameTimer);
        clearTimeout(iceTimeoutTimer);
        clearTimeout(disconnectTimer);
        clearInterval(statsTimer);
        clearInterval(presentationTimer);
        if (jitterController) { jitterController.dispose(); jitterController = null; }
        clearInterval(heartbeatTimer);
        releaseAllPressedKeys();
        dcReliable = dcUnreliable = null;
        if (hybridController) { hybridController.dispose(); hybridController = null; }
        if (rgbViewer) rgbViewer.close();
        if (pc) { pc.close(); pc = null; }
        if (ws) { ws.close(); ws = null; }
        videoEl.srcObject = null;
        metricsEl.hidden = true;
        overlayEl.classList.remove('hidden');
        overlayEl.querySelector('.spinner').hidden = true;
        statusTextEl.textContent = '画面连接已停止，未切换其他图像来源';
        statusSubEl.textContent = reason || '请重新打开应用或结束会话。';
    }

    async function triggerGuacamoleFallback(reason) {
        if (mediaEnded || fallbackTriggered) return;
        if (!allowGuacFallback) return endMedia(reason);
        if (remoteappHost && (!window.opener || window.opener.closed ||
            remoteappHost.ownerDocument !== window.opener.document || !remoteappHost.isConnected)) {
            showToast('原门户页已关闭或刷新，无法切换 RDP。请先保存当前工作。');
            return;
        }
        fallbackTriggered = true;
        clearTimeout(iceTimeoutTimer);
        clearTimeout(disconnectTimer);
        clearInterval(presentationTimer);
        if (jitterController) { jitterController.dispose(); jitterController = null; }
        releaseAllPressedKeys();
        overlayEl.classList.remove('hidden');
        statusTextEl.textContent = '高清交互通道受限，正在自动切换至极速直连模式...';
        statusSubEl.textContent = reason || '';
        try {
            var res = await apiFetch('/api/remote-apps/sessions/' + encodeURIComponent(sessionId) + '/fallback-guacamole', {
                method: 'POST',
            });
            if (res && res.reuse_remoteapp && remoteappFrame.src) {
                releaseAllPressedKeys();
                rdpActive = true;
                if (hybridController) { hybridController.dispose(); hybridController = null; }
        if (rgbViewer) rgbViewer.close();
                videoEl.style.display = 'none';
                if (remoteappHost) {
                    overlayEl.querySelector('.spinner').hidden = true;
                    statusTextEl.textContent = '已切换至极速直连模式';
                    statusSubEl.textContent = '请保留此窗口。关闭窗口将结束会话。';
                    fallbackBtn.textContent = '返回应用画面';
                    fallbackBtn.onclick = showRemoteApp;
                } else {
                    overlayEl.classList.add('hidden');
                    fallbackBtn.style.display = 'none';
                }
                updateTierBadge('GUACAMOLE_RDP_FALLBACK');
                clearInterval(statsTimer);
                metricsEl.hidden = true;
                if (pc) { pc.close(); pc = null; }
                if (ws) { ws.close(); ws = null; }
                showRemoteApp();
                return;
            }
            if (res && res.redirect_url) {
                window.location.replace(res.redirect_url);
                return;
            }
        } catch (err) {
            fallbackTriggered = false;
            statusTextEl.textContent = '自动回退失败：' + err.message;
        }
    }

    function sendReliableControl(obj) {
        if (!dcReliable || dcReliable.readyState !== 'open') return;
        dcReliable.send(JSON.stringify(obj));
    }

    function aspectMatches(w1, h1, w2, h2) {
        if (!w1 || !h1 || !w2 || !h2) return true;
        return Math.abs((w1 / h1) - (w2 / h2)) < 0.02;
    }

    function releaseAllPressedKeys() {
        var wasDragging = pressedButtons.size > 0;
        pressedButtons.forEach(function (_, button) { sendMouseButton(button, false, {}); });
        pressedButtons.clear();
        if (wasDragging && hybridController) hybridController.onRelease();
        if (!dcReliable || dcReliable.readyState !== 'open') {
            pressedKeys.clear();
            return;
        }
        pressedKeys.forEach(function (scancode) {
            sendKeyPacket(scancode, 0);
        });
        pressedKeys.clear();
    }

    function sendMouseMove(e, channel, insideOnly) {
        if (workerDraw && !rgbActive) return;
        channel = channel || dcUnreliable;
        if (!channel || channel.readyState !== 'open') return;
        var rect = videoEl.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        var tileShown = tileCanvasEl && tileCanvasEl.style.display === 'block' && tileWidth && tileHeight;
        var sourceW = (rgbActive && !hybridMode) ? rgbWidth : (tileShown ? tileWidth : (videoEl.videoWidth || rgbWidth));
        var sourceH = (rgbActive && !hybridMode) ? rgbHeight : (tileShown ? tileHeight : (videoEl.videoHeight || rgbHeight));
        if (!sourceW || !sourceH) return;
        var scale = Math.min(rect.width / sourceW, rect.height / sourceH);
        var width = sourceW * scale;
        var height = sourceH * scale;
        var left = rect.left + (rect.width - width) / 2;
        var top = rect.top + (rect.height - height) / 2;
        if (insideOnly && (e.clientX < left || e.clientX >= left + width ||
            e.clientY < top || e.clientY >= top + height)) return;
        var nx = Math.max(0, Math.min(65535, Math.round(((e.clientX - left) / width) * 65535)));
        var ny = Math.max(0, Math.min(65535, Math.round(((e.clientY - top) / height) * 65535)));
        var dx = Math.max(-127, Math.min(127, e.movementX || 0));
        var dy = Math.max(-127, Math.min(127, e.movementY || 0));

        var buf = new ArrayBuffer(9);
        var view = new DataView(buf);
        view.setUint8(0, 0x01);
        view.setUint16(1, (mouseSeq++) & 0xffff, true);
        view.setUint16(3, nx, true);
        view.setUint16(5, ny, true);
        view.setInt8(7, dx);
        view.setInt8(8, dy);
        channel.send(buf);
    }

    function sendMouseButton(buttonIdx, isDown, e) {
        if (isDown && workerDraw && !rgbActive) return;
        if (!dcReliable || dcReliable.readyState !== 'open') return;
        var map = { 0: 1, 1: 2, 2: 3, 3: 4, 4: 5 };
        var btn = map[buttonIdx] || 1;
        if (isDown) pressedButtons.set(buttonIdx, {x: e.clientX, y: e.clientY, seq: mouseSeq});
        else pressedButtons.delete(buttonIdx);
        var mods = (e.shiftKey ? 1 : 0) | (e.ctrlKey ? 2 : 0) | (e.altKey ? 4 : 0);
        var buf = new ArrayBuffer(4);
        var view = new DataView(buf);
        view.setUint8(0, 0x02);
        view.setUint8(1, btn);
        view.setUint8(2, isDown ? 1 : 0);
        view.setUint8(3, mods);
        dcReliable.send(buf);
    }

    function sendMouseWheel(e) {
        if (workerDraw && !rgbActive) return;
        if (!dcReliable || dcReliable.readyState !== 'open') return;
        var buf = new ArrayBuffer(5);
        var view = new DataView(buf);
        view.setUint8(0, 0x03);
        view.setInt16(1, Math.max(-32767, Math.min(32767, Math.round(e.deltaX))), true);
        view.setInt16(3, Math.max(-32767, Math.min(32767, Math.round(e.deltaY))), true);
        dcReliable.send(buf);
    }

    function sendKeyPacket(scancode, isDown) {
        if (!dcReliable || dcReliable.readyState !== 'open') return;
        var isExtended = (scancode & 0xff00) === 0xe000 ? 1 : 0;
        var buf = new ArrayBuffer(5);
        var view = new DataView(buf);
        view.setUint8(0, 0x04);
        view.setUint16(1, scancode & 0x00ff, true);
        view.setUint8(3, isDown ? 1 : 0);
        view.setUint8(4, isExtended);
        dcReliable.send(buf);
    }

    // Avoid blurring thin CAD lines with a small fractional enlargement.
    // Keep the same display area during the agent's 70% motion mode.
    var nativeWidth = 0;
    var nativeHeight = 0;
    function fitVideo() {
        // A 1080-line display cannot fit a 1080-line image below the toolbar.
        // Restore controls immediately on fullscreen exit or loss of RGB.
        document.getElementById('hud-capsule').style.display =
            maskOnly && rgbActive && document.fullscreenElement === document.documentElement ? 'none' : '';
        var w = (rgbActive && !hybridMode) ? rgbWidth : (videoEl.videoWidth || rgbWidth);
        var h = (rgbActive && !hybridMode) ? rgbHeight : (videoEl.videoHeight || rgbHeight);
        if (!w || !h) return;
        if (hybridMode && rgbViewer && rgbViewer.setVisible && videoEl.videoWidth && videoEl.videoHeight
            && !aspectMatches(rgbWidth, rgbHeight, videoEl.videoWidth, videoEl.videoHeight)) {
            rgbViewer.setVisible(false);
        }
        if (rgbActive || w !== (Math.floor(nativeWidth * 0.7) & ~1) || h !== (Math.floor(nativeHeight * 0.7) & ~1)) {
            nativeWidth = w;
            nativeHeight = h;
        }
        var stage = videoEl.parentElement;
        var dpr = window.devicePixelRatio || 1;
        var ratio = Math.min(stage.clientWidth / nativeWidth, stage.clientHeight / nativeHeight) * dpr;
        var exactRgbOnly = rgbActive && !hybridMode;
        var snap = ratio >= 1 && (exactRgbOnly || ratio <= 1.1);
        videoEl.style.width = snap ? nativeWidth / dpr + 'px' : '100%';
        videoEl.style.height = snap ? nativeHeight / dpr + 'px' : '100%';
        // Center odd-sized windows on a physical pixel, not between two rows.
        var pinned = exactRgbOnly && snap;
        videoEl.style.position = pinned ? 'absolute' : '';
        videoEl.style.left = '';
        videoEl.style.top = '';
        if (pinned) {
            var bounds = stage.getBoundingClientRect();
            function origin(start, extent, pixels) {
                return (Math.round((start + extent / 2) * dpr - pixels / 2) / dpr - start) + 'px';
            }
            videoEl.style.left = origin(bounds.left, bounds.width, nativeWidth);
            videoEl.style.top = origin(bounds.top, bounds.height, nativeHeight);
        }
        if (rgbActive && rgbViewer) rgbViewer.resize();
    }

    function bindInputHandlers() {
        videoEl.addEventListener('resize', fitVideo);
        window.addEventListener('resize', fitVideo);
        document.addEventListener('fullscreenchange', fitVideo);
        fitVideo();
        videoEl.addEventListener('mousemove', function (e) {
            if (hybridController) {
                hybridController.onMotion();
                if (pressedButtons.size === 0) hybridController.onRelease();
            }
            sendMouseMove(e);
            maybeRequestKeyframeOnStall();
        });
        videoEl.addEventListener('mousedown', function (e) {
            videoEl.focus();
            e.preventDefault();
            dragStartedAt = performance.now();
            if (hybridController) hybridController.onMotion();
            // The last unreliable move may arrive after the reliable click.
            sendMouseMove(e, dcReliable);
            sendMouseButton(e.button, true, e);
        });
        window.addEventListener('mouseup', function (e) {
            var down = pressedButtons.get(e.button);
            if (!down) return;
            e.preventDefault();
            // End the drag at the actual release point even if the final
            // unordered move was lost. Never invent a point outside the image.
            try {
                var moved = mouseSeq !== down.seq || down.x !== e.clientX || down.y !== e.clientY;
                if (moved && dcReliable && e.target === videoEl) sendMouseMove(e, dcReliable, true);
            } finally {
                sendMouseButton(e.button, false, e);
                if (pressedButtons.size === 0 && hybridController) hybridController.onRelease();
            }
        });
        videoEl.addEventListener('contextmenu', function (e) { e.preventDefault(); });
        videoEl.addEventListener('wheel', function (e) {
            e.preventDefault();
            if (hybridController) {
                hybridController.onMotion();
                hybridController.onRelease();
            }
            sendMouseMove(e, dcReliable);
            sendMouseWheel(e);
        }, { passive: false });

        window.addEventListener('keydown', function (e) {
            if (rdpActive || mediaEnded || (workerDraw && !rgbActive)) return;
            if (document.getElementById('file-drawer').classList.contains('open')) return;
            var sc = SCANCODE_MAP[e.code];
            if (!sc) return;
            if (workerDraw && (!dcReliable || dcReliable.readyState !== 'open' ||
                (e.repeat && !pressedKeys.has(sc)))) return;
            e.preventDefault();
            if (e.repeat && MODIFIER_SCANCODES[sc]) return;
            if (hybridController) {
                hybridController.onMotion();
                hybridController.onRelease();
            }
            syncModifiersForKeyEvent(e, sc);
            pressedKeys.add(sc);
            sendKeyPacket(sc, 1);
        });
        window.addEventListener('keyup', function (e) {
            if (rdpActive || mediaEnded) return;
            var sc = SCANCODE_MAP[e.code];
            if (!sc || (workerDraw && !pressedKeys.has(sc))) return;
            e.preventDefault();
            pressedKeys.delete(sc);
            sendKeyPacket(sc, 0);
        });
        window.addEventListener('blur', function () {
            releaseAllPressedKeys();
            if (!rdpActive && !mediaEnded) sendReliableControl({ type: 'focus', focused: false });
        });
        window.addEventListener('focus', function () {
            if (!rdpActive && !mediaEnded) sendReliableControl({ type: 'focus', focused: true });
        });
        document.addEventListener('visibilitychange', function () {
            if (document.hidden) releaseAllPressedKeys();
            if (!rdpActive && !mediaEnded) {
                sendReliableControl({ type: 'visibility', visible: !document.hidden });
            }
        });
        if (typeof ResizeObserver === 'function' && videoEl.parentElement) {
            var ro = new ResizeObserver(function () {
                scheduleViewportResizeSync(false);
            });
            ro.observe(videoEl.parentElement);
        }
    }

    function scheduleViewportResizeSync(force) {
        if (rdpActive || mediaEnded || workerDraw || (rgbActive && !hybridMode)) return;
        clearTimeout(resizeDebounceTimer);
        resizeDebounceTimer = setTimeout(function () {
            if (!dcReliable || dcReliable.readyState !== 'open') return;
            var stage = videoEl.parentElement;
            if (!stage) return;
            var dpr = Math.max(1, Math.min(2, window.devicePixelRatio || 1));
            var rawW = Math.round(stage.clientWidth * dpr);
            var rawH = Math.round(stage.clientHeight * dpr);
            if (rawW < 320 || rawH < 240) return;
            var w = Math.max(640, Math.min(1920, (rawW + 8) & ~15));
            var h = Math.max(360, Math.min(1080, (rawH + 8) & ~15));
            // Keep the stream crisp when maximized near 1080p, and downscale cleanly when
            // tiled (e.g. 2x2 multi-open ~960x540) to cut pure-CPU decode/encode load up to 4x.
            if (w >= 1840 && h >= 1000) {
                w = 1920;
                h = 1080;
            }
            if (!force && Math.abs(w - lastSentResizeW) < 48 && Math.abs(h - lastSentResizeH) < 48) {
                return;
            }
            lastSentResizeW = w;
            lastSentResizeH = h;
            sendReliableControl({ type: 'resize', width: w, height: h });
        }, force ? 0 : 250);
    }

    function startMetricsLoop() {
        clearInterval(statsTimer);
        statsTimer = setInterval(async function () {
            if (!pc) return;
            try {
                var stats = await pc.getStats();
                var fps = null;
                var dropped = null;
                var decodedTotal = null;
                var rttMs = '--';
                stats.forEach(function (report) {
                    if (report.type === 'inbound-rtp' && report.kind === 'video') {
                        if (report.framesPerSecond != null) fps = Math.round(report.framesPerSecond);
                        if (report.framesDecoded != null) decodedTotal = report.framesDecoded;
                        if (report.framesDropped != null) dropped = report.framesDropped;
                    }
                    if (report.type === 'candidate-pair' && report.state === 'succeeded' && report.currentRoundTripTime != null) {
                        rttMs = Math.round(report.currentRoundTripTime * 1000);
                    }
                });
                var nowTs = performance.now();
                if (decodedTotal != null && prevDecodedCount != null && nowTs > prevStatsAt) {
                    var deltaFps = Math.round((decodedTotal - prevDecodedCount) * 1000 / (nowTs - prevStatsAt));
                    if (fps == null || (deltaFps >= 0 && deltaFps <= 240)) fps = deltaFps;
                }
                prevDecodedCount = decodedTotal;
                prevStatsAt = nowTs;
                var size = videoEl.videoWidth ? videoEl.videoWidth + '×' + videoEl.videoHeight : '等待画面';
                var modeLabel = clientDecodeHints.cpu_only ? ' · 软解' : ' · 硬解';
                var dropLabel = dropped ? ' · 丢' + dropped : '';
                var rate = fps == null ? '' : ' · 解码 ' + fps + ' FPS';
                if (rgbActive && rgbViewer && !hybridMode) {
                    size = 'RGB ' + rgbWidth + '×' + rgbHeight;
                    rate = ' · 提交 ' + rgbViewer.rate() + ' FPS';
                    modeLabel = '';
                } else if (hybridMode && rgbActive && rgbViewer) {
                    var dimsMatch = !videoEl.videoWidth || aspectMatches(rgbWidth, rgbHeight, videoEl.videoWidth, videoEl.videoHeight);
                    var stillShown = dimsMatch && hybridController && hybridController.rgbVisible;
                    var dispW = stillShown ? rgbWidth : (videoEl.videoWidth || rgbWidth);
                    var dispH = stillShown ? rgbHeight : (videoEl.videoHeight || rgbHeight);
                    size = (stillShown ? '无损精修 ' : '动态流畅 ') + dispW + '×' + dispH;
                    rate = fps == null ? '' : (stillShown ? ' · 后台视频 ' : ' · 视频解码 ') + fps + ' FPS';
                }
                metricsEl.textContent = size + rate + dropLabel + modeLabel + ' · RTT ' + rttMs + ' ms';
            } catch (_) { /* ignore */ }
        }, 1500);
    }

    async function startHeartbeatLoop() {
        var control = null;
        function report(path) {
            if (control && !control.shouldReport()) return;
            fetch('/api/monitor/' + path, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
                body: JSON.stringify({ session_id: sessionId }),
            }).then(async function (resp) {
                if (resp.status === 401) {
                    clearInterval(heartbeatTimer);
                    window.location.replace('/login.html');
                    return;
                }
                if (control && !resp.ok) control.processResponse(resp.status, await resp.json());
            }).catch(function (err) { console.warn('会话状态上报失败', err.message); });
        }
        clearInterval(heartbeatTimer);
        var heartbeatDue = false;
        heartbeatTimer = setInterval(function () {
            heartbeatDue = !heartbeatDue;
            if (!heartbeatDue) report('heartbeat');
            if (document.hasFocus() || (rdpActive && remoteappHost &&
                remoteappHost.ownerDocument.hasFocus() && remoteappHost.style.visibility === 'visible')) report('activity');
        }, 15000);
        try {
            var mod = await import('/js/portal-session-control.js');
            control = mod.createPortalSessionControl({ onReclaimed: function (message) {
                clearInterval(heartbeatTimer);
                showToast(message);
                setTimeout(function () { window.close(); }, 1500);
            } });
        } catch (err) {
            console.warn('会话回收提示加载失败', err.message);
        }
    }

    function applyLowLatencyReceiver(receiver) {
        if (!receiver) return;
        try { if ('playoutDelayHint' in receiver) receiver.playoutDelayHint = 0; } catch (_) {}
        try { if ('jitterBufferTarget' in receiver) receiver.jitterBufferTarget = 0; } catch (_) {}
    }

    function watchVideoFrames() {
        if (typeof videoEl.requestVideoFrameCallback !== 'function') return;
        function onFrame(now, metadata) {
            if (mediaEnded || rdpActive || !videoEl.srcObject) return;
            lastVideoFrameAt = now;
            if (freeCadMotion && hybridController && metadata) {
                hybridController.onVideoFrame(metadata.mediaTime * 1000, pressedButtons.size > 0);
            }
            videoEl.requestVideoFrameCallback(onFrame);
        }
        videoEl.requestVideoFrameCallback(onFrame);
    }

    function maybeRequestKeyframeOnStall() {
        if (pressedButtons.size === 0 || (rgbActive && !hybridMode) || workerDraw || mediaEnded || rdpActive) return;
        if (!pc || pc.connectionState !== 'connected' || lastVideoFrameAt <= 0) return;
        var now = performance.now();
        var refAt = Math.max(dragStartedAt, lastVideoFrameAt);
        if (now - refAt >= 700 && now - lastKeyframeReqAt >= 1200) {
            lastKeyframeReqAt = now;
            sendReliableControl({ type: 'request_keyframe' });
        }
    }

    function ensureHybridController() {
        if (!hybridMode || hybridController) return;
        return import('./stream-hybrid.js?v=auto1222').then(function (mod) {
            if (mediaEnded || rdpActive || hybridController) return;
            hybridController = mod.createHybridMotionController({
                enabled: true,
                stillDelayMs: freeCadMotion ? 360 : 120,
                setRgbVisible: function (visible) {
                    if (rgbViewer && rgbViewer.setVisible) rgbViewer.setVisible(visible);
                },
                requestStillRgb: function () {
                    sendReliableControl({ type: 'request_still_rgb' });
                },
            });
            if (pressedButtons.size) hybridController.onMotion();
        }).catch(function (err) {
            console.warn('精修控制器加载失败，保留视频画面', err.name);
        });
    }

    function setupPeerConnection(iceServers, iceTimeoutSeconds) {
        pc = new RTCPeerConnection({ iceServers: iceServers || [] });
        function firstFrame() {
            if (mediaEnded || fallbackTriggered) return;
            clearTimeout(firstFrameTimer);
            overlayEl.classList.add('hidden');
        }
        videoEl.onplaying = function () { if (!maskOnly) firstFrame(); };

        // ICE can report a route before the secure transport and RGB channel
        // are ready. Keep a single deadline; state transitions never extend it.
        function waitingForTransport() {
            return workerDraw && pc.connectionState && pc.connectionState !== 'connected';
        }
        function firstFrameTimeout() {
            if (!pc || mediaEnded || fallbackTriggered || rgbActive) return;
            if (waitingForTransport()) return endMedia('网络已连通，但媒体安全连接未完成。');
            if (workerDraw && !rgbViewer) return endMedia('媒体已连接，但整窗 RGB 通道未就绪。');
            endMedia('等待应用首帧超时。');
        }
        if (workerDraw) pc.onconnectionstatechange = function () {
            if (pc !== this || mediaEnded || fallbackTriggered) return;
            if (pc.connectionState === 'failed') return endMedia('媒体连接失败。');
            if (pc.connectionState === 'connected' && !rgbActive && firstFrameTimer) {
                statusTextEl.textContent = '已连接，等待应用首帧…';
            }
        };

        pc.ontrack = function (event) {
            if (workerDraw) return;
            var ownerPc = pc;
            applyLowLatencyReceiver(event.receiver);
            recoveryApiPromise.then(function (recovery) {
                if (!recovery || mediaEnded || rdpActive || pc !== ownerPc) return;
                if (jitterController) jitterController.dispose();
                jitterController = recovery.createJitterBufferController(ownerPc, event.receiver);
            });
            ensureHybridController();
            if (event.streams && event.streams[0]) {
                videoEl.srcObject = event.streams[0];
                lastVideoFrameAt = performance.now();
                watchVideoFrames();
                var stream = event.streams[0];
                recoveryApiPromise.then(function (recovery) {
                    if (!recovery || mediaEnded || rdpActive || pc !== ownerPc) return;
                    presentationWatchdog = recovery.createPresentationWatchdog({
                        rebind: function () {
                            if (mediaEnded || rdpActive || !videoEl.srcObject) return;
                            var activeStream = videoEl.srcObject;
                            videoEl.srcObject = null;
                            requestAnimationFrame(function () {
                                if (mediaEnded || rdpActive || !pc || pc.connectionState !== 'connected') return;
                                videoEl.srcObject = activeStream || stream;
                                videoEl.play().catch(function () {});
                            });
                        },
                        requestKeyframe: function () {
                            sendReliableControl({ type: 'request_keyframe' });
                        },
                        onPersistentFreeze: function () {
                            if (allowGuacFallback) triggerGuacamoleFallback('浏览器解码管线持续冻帧');
                            else endMedia('浏览器解码管线持续冻帧，请重新打开应用。');
                        },
                    });
                    clearInterval(presentationTimer);
                    presentationTimer = setInterval(async function () {
                        if (!presentationWatchdog || mediaEnded || rdpActive || pc !== ownerPc) return;
                        try {
                            var reports = await ownerPc.getStats(event.receiver.track);
                            var decoded = null;
                            reports.forEach(function (report) {
                                if (report.type === 'inbound-rtp' && report.kind === 'video' &&
                                    report.framesDecoded != null) decoded = report.framesDecoded;
                            });
                            presentationWatchdog.check(decoded, performance.now(), lastVideoFrameAt,
                                document.hidden || rdpActive || workerDraw || (rgbActive && !hybridMode));
                        } catch (_) { /* Stats are advisory; playback must continue if unavailable. */ }
                    }, 1000);
                });
                videoEl.play().catch(function () {});
            }
        };

        // The two DCEP opens may arrive in either order. Pair only inside this peer.
        var motionLane = null, anchorLane = null;
        pc.ondatachannel = function (event) {
            var ch = event.channel;
            if (mediaEnded || rdpActive || pc !== this) return ch.close();
            if (ch.label === 'input-unreliable') {
                dcUnreliable = ch;
            } else if (ch.label === 'input-reliable') {
                dcReliable = ch;
                ch.onopen = function () {
                    if (mediaEnded || rdpActive || dcReliable !== ch) return;
                    sendReliableControl({ type: 'visibility', visible: !document.hidden });
                    sendReliableControl({ type: 'focus', focused: document.hasFocus() });
                    scheduleViewportResizeSync(true);
                };
            } else if (ch.label === 'portal-tile-v1') {
                if (workerDraw || params.get('tiles') !== '1') return ch.close();
                var tileOwner = pc;
                import('./stream-tile.js').then(function (mod) {
                    if (tileOwner !== pc || mediaEnded || rdpActive || rgbViewer) {
                        ch.close();
                        return;
                    }
                    var attached = mod.attachTileChannel(ch, videoEl, {
                        onVisible: function (visible, w, h) {
                            if (visible) {
                                tileWidth = w || tileWidth;
                                tileHeight = h || tileHeight;
                                nativeWidth = w || nativeWidth;
                                nativeHeight = h || nativeHeight;
                                firstFrame();
                            } else {
                                tileWidth = tileHeight = 0;
                            }
                            fitVideo();
                        },
                    });
                    tileCanvasEl = attached ? attached.canvas : null;
                }).catch(function () { ch.close(); });
            } else if (ch.label === 'portal-rgb-v1' || ch.label === 'portal-still-rgb-v1' || ch.label === 'portal-motion-v3') {
                var stillOnly = ch.label === 'portal-still-rgb-v1';
                if (stillOnly) {
                    if (workerDraw || hybridDisabled) return ch.close();
                    hybridMode = true;
                }
                var split = ch.protocol === 'portal-mask-br-v3-dual';
                if (ch.label === 'portal-motion-v3' && !split) return ch.close();
                if (split) {
                    maskOnly = true;
                    if (workerDraw || (ch.label === 'portal-motion-v3' ? motionLane : anchorLane)) {
                        ch.close();
                        return endMedia('双通道 RGB 协商失败。');
                    }
                    if (ch.label === 'portal-motion-v3') motionLane = ch;
                    else anchorLane = ch;
                    if (!motionLane || !anchorLane) return;
                    ch = anchorLane;
                }
                var confirmed = split || ch.protocol === 'portal-mask-br-v3';
                if (workerDraw && !confirmed && ch.protocol !== 'portal-mask-br-v2') {
                    ch.close();
                    return endMedia('解码线程直绘要求整窗 RGB v2 通道。');
                }
                var owner = pc;
                var temporal = confirmed || ch.protocol === 'portal-mask-br-v2' || ch.protocol === 'portal-mask-br-v1';
                maskOnly = temporal;
                function channelFailed() {
                    if (mediaEnded || rdpActive || fallbackTriggered || pc !== owner) return;
                    if (stillOnly) return;
                    if (temporal) {
                        endMedia(workerDraw && !confirmed ? '整窗 RGB v2 直绘不可用或通道中断。' : '整窗 RGB 通道中断或解码器加载失败。');
                    } else {
                        showToast('RGB 通道已关闭，正在切换 H.264 兼容模式');
                    }
                }
                // Do not acknowledge the still channel before its visibility
                // controller is ready. An early canvas could otherwise stay on top.
                Promise.all([import('./stream-rgb.js'), stillOnly ? ensureHybridController() : null])
                    .then(function ([mod]) {
                    if (owner !== pc || mediaEnded || rdpActive || rgbViewer || (stillOnly && !hybridController)) {
                        ch.close();
                        return;
                    }
                    if (ch.readyState !== 'open' && ch.readyState !== 'connecting') return channelFailed();
                    rgbViewer = mod.attach(ch, videoEl, function (active, width, height) {
                        rgbActive = active;
                        rgbWidth = width || 0;
                        rgbHeight = height || 0;
                        if (active) {
                            firstFrame();
                        } else {
                            rgbViewer = null;
                            nativeWidth = nativeHeight = 0;
                            channelFailed();
                        }
                        fitVideo();
                    }, split ? motionLane : null, function () {
                        if (hybridMode && videoEl.videoWidth && videoEl.videoHeight
                            && !aspectMatches(rgbWidth, rgbHeight, videoEl.videoWidth, videoEl.videoHeight)) {
                            if (rgbViewer && rgbViewer.setVisible) rgbViewer.setVisible(false);
                            return;
                        }
                        if (hybridController) hybridController.onRgbFrame();
                    });
                }).catch(function () { ch.close(); channelFailed(); });
            }
        };

        pc.onicecandidate = function (event) {
            if (event.candidate && ws && ws.readyState === WebSocket.OPEN) {
                ws.send(JSON.stringify({
                    type: 'ice_candidate',
                    candidate: event.candidate.toJSON ? event.candidate.toJSON() : event.candidate,
                }));
            }
        };

        pc.oniceconnectionstatechange = function () {
            if (!pc || fallbackTriggered) return;
            var state = pc.iceConnectionState;
            clearTimeout(disconnectTimer);
            if (state === 'disconnected') {
                releaseAllPressedKeys();
                disconnectTimer = setTimeout(function () {
                    if (pc && pc.iceConnectionState === 'disconnected') {
                        triggerGuacamoleFallback('媒体连接中断超过 8 秒');
                    }
                }, 8000);
            }
            if (state === 'connected' || state === 'completed') {
                clearTimeout(iceTimeoutTimer);
                if (!allowGuacFallback && !rgbActive && (workerDraw || !videoEl.videoWidth)) {
                    statusTextEl.textContent = waitingForTransport()
                        ? '网络已连通，正在建立媒体连接…' : '已连接，等待应用首帧…';
                    if (!firstFrameTimer) firstFrameTimer = setTimeout(firstFrameTimeout, 10000);
                } else {
                    firstFrame();
                }
                startMetricsLoop();
            } else if (state === 'failed') {
                triggerGuacamoleFallback('实时画面通道连接失败');
            }
        };

        iceTimeoutTimer = setTimeout(function () {
            if (pc && pc.iceConnectionState !== 'connected' && pc.iceConnectionState !== 'completed') {
                triggerGuacamoleFallback('高清交互建连超过 ' + iceTimeoutSeconds + ' 秒超时');
            }
        }, Math.max(3, iceTimeoutSeconds || 5) * 1000);
    }

    // ---- 内嵌文件空间抽屉 (4 并发分片上传 + Nginx X-Accel 下载) ----
    function formatBytes(n) {
        if (!n) return '0 B';
        var units = ['B', 'KB', 'MB', 'GB'];
        var idx = Math.min(units.length - 1, Math.floor(Math.log(n) / Math.log(1024)));
        return (n / Math.pow(1024, idx)).toFixed(idx === 0 ? 0 : 1) + ' ' + units[idx];
    }

    async function loadFileList(path) {
        currentPath = path || '';
        document.getElementById('drawer-path').textContent = '/' + currentPath;
        var listEl = document.getElementById('file-list');
        listEl.innerHTML = '<div style="color:#94a3b8;font-size:12px;">加载中...</div>';
        try {
            var data = await apiFetch('/api/files/list?path=' + encodeURIComponent(currentPath));
            var items = data.items || [];
            if (!items.length) {
                listEl.innerHTML = '<div style="color:#64748b;font-size:12px;">当前目录为空</div>';
                return;
            }
            listEl.innerHTML = '';
            items.forEach(function (item) {
                var itemPath = item.path || (currentPath ? (currentPath + '/' + item.name) : item.name);
                var row = document.createElement('div');
                row.className = 'file-item';
                var nameEl = document.createElement('div');
                nameEl.className = 'file-name';
                nameEl.textContent = (item.is_dir ? '📁 ' : '📄 ') + item.name;
                if (item.is_dir) {
                    nameEl.style.cursor = 'pointer';
                    nameEl.onclick = function () { loadFileList(itemPath); };
                }
                row.appendChild(nameEl);

                var actions = document.createElement('div');
                actions.className = 'file-actions';
                if (!item.is_dir && policy.allow_download !== false) {
                    var dlBtn = document.createElement('button');
                    dlBtn.className = 'hud-btn';
                    dlBtn.textContent = '下载';
                    dlBtn.onclick = async function () {
                        try {
                            var tkRes = await apiFetch('/api/files/download-token', {
                                method: 'POST',
                                headers: { 'Content-Type': 'application/json' },
                                body: JSON.stringify({ path: itemPath }),
                            });
                            window.open('/api/files/download?path=' + encodeURIComponent(itemPath) + '&_token=' + encodeURIComponent(tkRes.token), '_blank');
                        } catch (err) {
                            showToast('下载失败：' + err.message);
                        }
                    };
                    actions.appendChild(dlBtn);
                    if (/\.(vtk|vtp|vtu|stl|obj)$/i.test(item.name)) {
                        var viewBtn = document.createElement('button');
                        viewBtn.className = 'hud-btn';
                        viewBtn.textContent = '3D预览';
                        viewBtn.onclick = function () {
                            window.open('/viewer.html?file=' + encodeURIComponent(itemPath), '_blank');
                        };
                        actions.appendChild(viewBtn);
                    }
                }
                row.appendChild(actions);
                listEl.appendChild(row);
            });
        } catch (err) {
            listEl.innerHTML = '<div style="color:#f87171;font-size:12px;">' + err.message + '</div>';
        }
    }

    async function uploadFileConcurrent(file) {
        if (policy.allow_upload === false) {
            showToast('当前应用策略已禁用浏览器上传');
            return;
        }
        var progEl = document.getElementById('upload-progress');
        var targetPath = currentPath ? (currentPath + '/' + file.name) : file.name;
        progEl.textContent = '初始化上传: ' + file.name + ' (' + formatBytes(file.size) + ')';
        var initForm = new FormData();
        initForm.append('path', targetPath);
        initForm.append('size', String(file.size));
        var initRes = await apiFetch('/api/files/upload/init', {
            method: 'POST',
            body: initForm,
        });
        var uploadId = initRes.upload_id;
        var chunkSize = initRes.chunk_size || (10 * 1024 * 1024);
        var offset = initRes.offset || 0;
        var totalSize = Math.max(1, file.size);

        while (offset < file.size) {
            var end = Math.min(file.size, offset + chunkSize);
            var blob = file.slice(offset, end);
            var chunkForm = new FormData();
            chunkForm.append('upload_id', uploadId);
            chunkForm.append('offset', String(offset));
            chunkForm.append('chunk', blob, file.name);
            var chunkRes = await apiFetch('/api/files/upload/chunk', {
                method: 'POST',
                body: chunkForm,
            });
            offset = chunkRes.offset;
            var pct = Math.min(100, Math.round((offset / totalSize) * 100));
            progEl.textContent = '上传中 ' + file.name + ' : ' + pct + '% (' + formatBytes(offset) + '/' + formatBytes(file.size) + ')';
            if (chunkRes.complete) break;
        }
        progEl.textContent = '已上传至 U:\\' + targetPath;
        showToast('上传完成：' + file.name + ' 已同步至 U:\\');
        loadFileList(currentPath);
    }

    function bindUiControls() {
        var drawer = document.getElementById('file-drawer');
        var fileInput = document.getElementById('file-input');
        var uploadZone = document.getElementById('upload-zone');
        var dropOverlay = document.getElementById('drop-overlay');

        document.getElementById('btn-files').onclick = function () {
            drawer.classList.toggle('open');
            if (drawer.classList.contains('open')) loadFileList(currentPath);
        };
        document.getElementById('btn-drawer-close').onclick = function () { drawer.classList.remove('open'); };
        document.getElementById('btn-dir-refresh').onclick = function () { loadFileList(currentPath); };
        document.getElementById('btn-dir-up').onclick = function () {
            var parts = currentPath.split('/').filter(Boolean);
            parts.pop();
            loadFileList(parts.join('/'));
        };
        uploadZone.onclick = function () { fileInput.click(); };
        fileInput.onchange = async function () {
            for (var i = 0; i < fileInput.files.length; i++) {
                try { await uploadFileConcurrent(fileInput.files[i]); } catch (err) { showToast('上传失败：' + err.message); }
            }
            fileInput.value = '';
        };

        // 全屏拖入文件即传
        window.addEventListener('dragover', function (e) {
            if (policy.allow_upload === false) return;
            e.preventDefault();
            dropOverlay.classList.add('visible');
        });
        window.addEventListener('dragleave', function (e) {
            if (e.relatedTarget === null) dropOverlay.classList.remove('visible');
        });
        window.addEventListener('drop', async function (e) {
            e.preventDefault();
            dropOverlay.classList.remove('visible');
            if (policy.allow_upload === false || !e.dataTransfer || !e.dataTransfer.files.length) return;
            drawer.classList.add('open');
            for (var i = 0; i < e.dataTransfer.files.length; i++) {
                try { await uploadFileConcurrent(e.dataTransfer.files[i]); } catch (err) { showToast('上传失败：' + err.message); }
            }
        });

        document.getElementById('btn-pointer-lock').onclick = function () {
            if (document.pointerLockElement === videoEl) {
                document.exitPointerLock();
            } else if (videoEl.requestPointerLock) {
                videoEl.requestPointerLock();
            }
        };
        document.addEventListener('pointerlockchange', function () {
            document.getElementById('btn-pointer-lock').classList.toggle('hud-btn--active', document.pointerLockElement === videoEl);
        });
        document.getElementById('btn-fullscreen').onclick = function () {
            if (!document.fullscreenElement) document.documentElement.requestFullscreen().catch(function () {});
            else document.exitFullscreen().catch(function () {});
        };
        fallbackBtn.onclick = function () { triggerGuacamoleFallback('用户手动切换至极速直连模式'); };
        document.getElementById('btn-exit').onclick = function () {
            if (supervisedExit && !fallbackTriggered && !mediaEnded) {
                if (!ws || ws.readyState !== WebSocket.OPEN) return showToast('信令连接不可用，尚未结束应用。');
                if (!window.confirm('确认结束远程应用？请先保存文件并确认没有正在运行的求解任务。仅关闭标签页不会结束应用。')) return;
                releaseAllPressedKeys();
                ws.send(JSON.stringify({type: 'terminate_remoteapp'}));
                showToast('已请求结束应用，等待服务器确认。');
                return;
            }
            mediaEnded = true;
            releaseAllPressedKeys();
            if (navigator.sendBeacon) {
                navigator.sendBeacon('/api/monitor/session-end', new Blob([JSON.stringify({ session_id: sessionId })], { type: 'application/json' }));
            }
            window.close();
            window.location.href = '/';
        };
    }

    async function boot() {
        bindInputHandlers();
        bindUiControls();
        startHeartbeatLoop();

        try {
            var bootstrapAbort = new AbortController();
            var bootstrapTimer = setTimeout(function () { bootstrapAbort.abort(); }, 45000);
            var meta;
            try {
                meta = await apiFetch('/api/webrtc/sessions/' + encodeURIComponent(sessionId) + '/bootstrap', { signal: bootstrapAbort.signal });
            } finally {
                clearTimeout(bootstrapTimer);
            }
            policy = meta.policy || policy;
            allowGuacFallback = !workerDraw && Boolean(meta.app_launch && meta.app_launch.allow_guac_fallback !== false);
            if (allowGuacFallback) fallbackBtn.style.display = 'inline-block';
            if (policy.allow_upload === false) document.getElementById('upload-zone').style.display = 'none';
            appNameEl.textContent = (meta.app_launch && meta.app_launch.app_name) || '高清交互工作台';
            document.title = appNameEl.textContent;
            // Only FreeCAD's PRESENT2 launcher runs the delayed Draft redraw.
            freeCadMotion = /\bfreecad\b/i.test(appNameEl.textContent);
            updateTierBadge(meta.tier);

            if (meta.remoteapp_url) attachRemoteApp(meta);
            if (meta.rdp_active && meta.remoteapp_url) {
                if (!allowGuacFallback) {
                    statusTextEl.textContent = '原 RDP 连接已关闭，无法恢复。';
                    return;
                }
                await triggerGuacamoleFallback('继续原有 RemoteApp 会话');
                return;
            }
            setupPeerConnection(meta.ice_servers, meta.ice_timeout_seconds);

            var recoveryMod = await recoveryApiPromise;
            if (recoveryMod && typeof recoveryMod.detectClientDecodeHints === 'function') {
                clientDecodeHints = await recoveryMod.detectClientDecodeHints();
            }
            var wsProto = window.location.protocol === 'https:' ? 'wss://' : 'ws://';
            var wsUrl = wsProto + window.location.host + '/api/webrtc/ws/client?session_id=' +
                encodeURIComponent(sessionId) + '&token=' + encodeURIComponent(token) +
                '&client_profile=' + encodeURIComponent(clientDecodeHints.profile || 'baseline') +
                '&client_cpu_only=' + (clientDecodeHints.cpu_only ? '1' : '0');
            ws = new WebSocket(wsUrl);

            // Agent gathering can start before its offer is signaled. WebSocket
            // callbacks also overlap while setRemoteDescription is pending.
            var pendingIce = [];
            function signalingStopped() {
                return mediaEnded || rdpActive || !pc || !ws;
            }
            async function addRemoteIce(candidate) {
                try {
                    await pc.addIceCandidate(new RTCIceCandidate(candidate));
                } catch (err) {
                    // One unusable route must not suppress other candidates.
                    console.warn('无法添加 ICE 候选', err.name);
                }
            }

            ws.onmessage = async function (event) {
                if (signalingStopped()) return;
                var msg = JSON.parse(event.data);
                if (msg.type === 'session_init') {
                    supervisedExit = msg.supervised_exit === true;
                    updateTierBadge(msg.tier);
                } else if (msg.type === 'tier_changed') {
                    updateTierBadge(msg.to_tier);
                    showToast('编码档位已自动切换为：' + (TIER_LABELS[msg.to_tier] ? TIER_LABELS[msg.to_tier].text : msg.to_tier) );
                } else if (msg.type === 'offer' && pc) {
                    await pc.setRemoteDescription(new RTCSessionDescription({ type: 'offer', sdp: msg.sdp }));
                    if (signalingStopped()) return;
                    recoveryApiPromise.then(function (recovery) {
                        if (!recovery || signalingStopped()) return;
                        recovery.cachedDecodingInfo(msg.sdp).then(function (result) {
                            if (result && (!result.supported || !result.smooth)) {
                                console.info('当前 SDP 的浏览器解码能力提示：', result);
                            }
                        });
                    });
                    await Promise.all(pendingIce.splice(0).map(addRemoteIce));
                    if (signalingStopped()) return;
                    var answer = await pc.createAnswer();
                    if (signalingStopped()) return;
                    await pc.setLocalDescription(answer);
                    if (signalingStopped()) return;
                    ws.send(JSON.stringify({ type: 'answer', sdp: answer.sdp }));
                } else if (msg.type === 'ice_candidate' && pc && msg.candidate) {
                    if (pc.remoteDescription) {
                        await addRemoteIce(msg.candidate);
                    } else if (pendingIce.length < 64) {
                        pendingIce.push(msg.candidate);
                    } else {
                        console.warn('等待远端描述的 ICE 候选过多');
                    }
                } else if (msg.type === 'file_output_created' && msg.filename) {
                    showToast('检测到新仿真结果：' + msg.filename + '，请在用户空间下载或 3D 预览', 9000);
                } else if (msg.type === 'session_closed' && msg.reason === 'application_exited'
                        && meta.remoteapp_url && msg.session_id === sessionId) {
                    fallbackTriggered = true;
                    clearTimeout(disconnectTimer);
                    clearTimeout(iceTimeoutTimer);
                    document.getElementById('btn-exit').click();
                } else if (msg.type === 'session_closed') {
                    triggerGuacamoleFallback('应用媒体通道已结束');
                } else if (msg.type === 'error') {
                    triggerGuacamoleFallback(msg.message || msg.code || '节点错误');
                }
            };
            ws.onclose = function (event) {
                if (event.code === 4409 && event.reason === 'reclaim_pending') {
                    allowGuacFallback = false;
                    fallbackBtn.style.display = 'none';
                    if (remoteappHost) remoteappHost.remove();
                    else remoteappFrame.removeAttribute('src');
                    return endMedia('已受理结束请求，服务器正在核实席位释放。');
                }
                if (event.code === 4409 && event.reason === 'session_closed') {
                    // A terminal portal release is not a transport failure or a reload.
                    allowGuacFallback = false;
                    fallbackBtn.style.display = 'none';
                    if (remoteappHost) remoteappHost.remove();
                    else remoteappFrame.removeAttribute('src');
                    endMedia('门户已回收该会话，请从应用卡片重新启动。');
                    return;
                }
                if (!fallbackTriggered) triggerGuacamoleFallback('信令连接已断开');
            };
            ws.onerror = function () {
                triggerGuacamoleFallback('信令 WebSocket 连接失败');
            };
        } catch (err) {
            statusTextEl.textContent = '会话初始化失败：' + err.message;
            triggerGuacamoleFallback(err.message);
        }
    }

    // Reload only detaches media. Explicit exit or the opener's close watcher
    // releases the session. If both windows disappear, stale cleanup owns it.
    window.addEventListener('beforeunload', releaseAllPressedKeys);
    window.addEventListener('pagehide', function () { mediaEnded = true; });

    boot();
})();
