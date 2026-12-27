"""Disposable Windows lab only. No dependency on a live portal or a user session."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
import threading

import pytest


ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "frontend/js"


def test_decoder_assets_shipped_together():
    assert (JS / "mask-br.wasm").read_bytes()[:8] == b"\x00asm\x01\x00\x00\x00"
    assert "createMask" in (JS / "mask-br.js").read_text(encoding="utf8")
    assert "Brotli" in (JS / "mask-br-LICENSE.txt").read_text(encoding="utf8")


def test_rgb_overlay_ships_the_strict_player_dependencies():
    recipe = (ROOT / "deploy/portal-rgb.Dockerfile").read_text(encoding="utf8")
    copies = {line.split()[-1] + Path(src).name: src
              for line in recipe.splitlines() if line.startswith("COPY ")
              for src in line.split()[1:-1]}
    for src in ("stream.html", "js/stream-client.js", "js/portal-session-control.js",
                "js/stream-rgb.js", "js/stream-mask-worker.js", "js/mask-br.js",
                "js/mask-br.wasm", "js/mask-br-LICENSE.txt"):
        assert copies.get("/app/frontend/" + src) == src
        assert (ROOT / "frontend" / src).stat().st_size > 0


@pytest.fixture
def player_page():
    playwright = pytest.importorskip("playwright.sync_api")
    handler = partial(SimpleHTTPRequestHandler, directory=str(ROOT / "frontend"))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with playwright.sync_playwright() as pw:
                browser = pw.chromium.launch(channel="msedge", headless=True)
                page = browser.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/js/stream-mask-worker.js")
                try:
                    yield page
                finally:
                    browser.close()
        finally:
            server.shutdown()
            thread.join()


def route_vue_build(page, origin, mode, case):
    """Use the built Vue shell and its real Axios calls, without a portal account."""
    root = Path(os.environ["PORTAL_LAB_VUE_BUILDS"]) / mode / "portal"
    assert (root / "index.html").is_file(), root
    page.route(origin + "/portal", lambda r: r.fulfill(path=root / "index.html"))
    for asset in (root / "assets").iterdir():
        if asset.is_file():
            page.route(origin + "/portal/assets/" + asset.name, lambda r, *, path=asset: r.fulfill(path=path))
    page.route(origin + "/api/session/bootstrap", lambda r: r.fulfill(json={
        "authenticated": True, "auth_source": "fixture", "user": {"is_admin": False, "username": "fixture"},
        "capabilities": [], "org_context": {}, "menu_tree": [{
            "key": "compute", "title": "应用", "children": [
                {"key": "commercial", "title": "软件", "path": "/compute/commercial"}
            ],
        }],
    }))
    page.route(origin + "/api/remote-apps/", lambda r: r.fulfill(json=[
        {"id": 8, "name": "FreeCAD", "protocol": "rdp", "has_capacity": True, "pool_id": 1},
    ]))
    page.route(origin + "/api/remote-apps/launch/8", lambda r: r.fulfill(json={
        "status": "started", "session_id": "fixture",
        "active_engine": "guacamole" if case == "guac" else "webrtc",
        "redirect_url": {"guac": "/guacamole/", "bad_redirect": "/stream.html?session_id=other"}.get(
            case, "/stream.html?session_id=fixture"),
    }))


@pytest.mark.parametrize("case", [
    "default", "direct", "queued", "guac", "bad_redirect", "old_protocol", "closed_before_response",
    "reclaimed", "reclaimed_direct", "missing_wasm",
    *(["vue_default", "vue_direct", "vue_guac", "vue_bad_redirect", "vue_old_protocol"]
      if os.environ.get("PORTAL_LAB_VUE_BUILDS") else []),
])
def test_portal_card_selects_strict_worker_without_rewriting_the_player(player_page, case):
    # Real index, popup and player. No credentials, server application or live network.
    page = player_page
    origin = page.url.split("/js/")[0]
    vue = case.startswith("vue_")
    case = case.removeprefix("vue_")
    page.context.add_init_script("""
        localStorage.setItem('portal_token', 'local-fixture');
        window.ended = [];
        navigator.sendBeacon = (url, body) => {
            body.text().then(text => ended.push([url, JSON.parse(text).session_id]));
            return true;
        };
        window.fetch = async (url, init) => {
            const reply = data => new Response(JSON.stringify(data));
            if (url === '/api/remote-apps/') return reply([{id: 8, name: 'App', protocol: 'rdp'}]);
            if (url === '/api/remote-apps/launch/8') {
                if (window.scenario === 'queued' && !init.body) return reply({status:'ready', queue_id:7});
                if (window.scenario === 'closed_before_response') {
                    await new Promise(resolve => window.resumeLaunch = resolve);
                }
                return reply({
                    status:'started', session_id:'fixture',
                    active_engine: window.scenario === 'guac' ? 'guacamole' : 'webrtc',
                    redirect_url: window.scenario === 'bad_redirect' ? '/stream.html?session_id=other'
                        : window.scenario === 'guac' ? '/guacamole/' : '/stream.html?session_id=fixture'
                });
            }
            if (url.endsWith('/bootstrap')) return reply({
                app_launch:{allow_guac_fallback:true},
                remoteapp_url: window.opener?.scenario?.startsWith('reclaimed') ? 'about:blank' : ''
            });
            if (url.endsWith('/fallback-guacamole')) window.fallbackRequested = true;
            return reply({});
        };
        window.WebSocket = class {
            constructor() { window.signal = this; }
            close() {}
        };
        window.RTCPeerConnection = class {
            constructor() { window.peer = this; }
            close() {}
        };
    """)
    direct = case not in ("default", "reclaimed")
    query = "?rgbDraw=worker&session_id=other&ignored=1" if direct else "?rgbDraw=unknown"
    if vue:
        route_vue_build(page, origin, "worker" if direct else "default", case)
        page.goto(origin + "/portal")
        assert page.locator(".app-card h2").inner_text(timeout=5000) == "FreeCAD"
    else:
        page.goto(origin + "/index.html" + query)
    page.evaluate("name => window.scenario = name", case)
    with page.expect_popup(timeout=5000) as popup:
        page.locator(".app-card").click(timeout=5000)
    player = popup.value
    if case == "closed_before_response":
        player.close()
        page.evaluate("resumeLaunch()")
        page.wait_for_function("ended.length > 0", timeout=3000)
        assert page.evaluate("ended") == [["/api/monitor/session-end", "fixture"]]
        return
    if case == "queued":
        page.locator(".queue-ticket__btn--primary").click(timeout=5000)
    if case in ("guac", "bad_redirect"):
        player.get_by_text("未获得指定的 WebRTC 会话", exact=False).wait_for(timeout=3000)
        assert player.locator("iframe").count() == 0
    else:
        player.wait_for_function("!!window.peer?.ondatachannel", timeout=5000)
        expected = origin + "/stream.html?session_id=fixture" + ("&rgbDraw=worker" if direct else "")
        assert player.url == expected
        assert player.locator("#btn-fallback").is_visible() is not direct
        if case.startswith("reclaimed"):
            page.evaluate("document.body.appendChild(document.createElement('div')).id = 'remoteapp-other'")
            assert page.locator("#remoteapp-fixture iframe").count() == 1
            player.evaluate("signal.onclose({code:4409, reason:'session_closed'})")
            assert not player.evaluate("!!window.fallbackRequested")
            assert page.locator("#remoteapp-fixture").count() == 0
            assert page.locator("#remoteapp-other").count() == 1
            assert not player.locator("#btn-fallback").is_visible()
            assert "已回收" in player.locator("#status-sub").inner_text()
        if case == "missing_wasm":
            player.route("**/mask-br.wasm", lambda route: route.fulfill(status=404))
            player.evaluate("""() => peer.ondatachannel({channel:{
                label:'portal-rgb-v1', protocol:'portal-mask-br-v2', readyState:'open',
                send() { window.unexpectedHandshake = true; },
                close() { window.channelClosed = true; }
            }})""")
            player.wait_for_function("window.channelClosed === true", timeout=7000)
            assert "整窗 RGB v2 直绘不可用" in player.locator("#status-sub").inner_text()
            assert not player.evaluate("!!(window.unexpectedHandshake || window.fallbackRequested)")
            assert player.locator("#remote-rgb").count() == 0
        if case == "direct":
            player.reload()
            player.wait_for_function("!!window.peer?.ondatachannel", timeout=5000)
            assert player.url == expected
            # Require the shipped decoder to take ownership of the Canvas before MSK2.
            player.evaluate("""() => {
                const transfer = HTMLCanvasElement.prototype.transferControlToOffscreen;
                HTMLCanvasElement.prototype.transferControlToOffscreen = function () {
                    const surface = transfer.call(this);
                    window.surfaceSize = [surface.width, surface.height];
                    return surface;
                };
                window.rgbChannel = {
                    label:'portal-rgb-v1', protocol:'portal-mask-br-v2', readyState:'open',
                    send(buf) { window.handshake = [new Uint32Array(buf)[0], window.surfaceSize]; },
                    close() { this.readyState = 'closed'; }
                };
                peer.ondatachannel({channel:rgbChannel});
            }""")
            player.wait_for_function("!!window.handshake", timeout=5000)
            assert player.evaluate("handshake") == [0x324B534D, [1920, 1080]]
            # Use a real mask frame and the fitted player, not mocked video dimensions.
            player.set_viewport_size({"width": 1920, "height": 1200})
            player.evaluate("""() => {
                const hex = '5b85f4837fdce00a9224499281f892e5b240e00dfb00e1cbe90e';
                const packet = new Uint8Array(8 + hex.length / 2);
                packet[0] = 1;
                packet.set(hex.match(/../g).map(v => parseInt(v, 16)), 8);
                const head = new DataView(new ArrayBuffer(8));
                head.setUint32(0, packet.length, true);
                head.setUint16(4, 1920, true);
                head.setUint16(6, 1080, true);
                rgbChannel.onmessage({data: head.buffer});
                rgbChannel.onmessage({data: packet.buffer});
            }""")
            player.wait_for_function("!!document.querySelector('#remote-rgb')", timeout=5000)
            assert player.evaluate("""() => {
                const packets = [];
                peer.ondatachannel({channel: {
                    label: 'input-reliable', readyState: 'open',
                    send(buf) { packets.push(Array.from(new Uint8Array(buf))); }
                }});
                // A key held from the loading screen cannot start a phantom press.
                window.dispatchEvent(new KeyboardEvent('keydown', {code:'KeyA', repeat:true}));
                window.dispatchEvent(new KeyboardEvent('keyup', {code:'KeyA'}));
                window.dispatchEvent(new KeyboardEvent('keydown', {code:'KeyA'}));
                window.dispatchEvent(new KeyboardEvent('keyup', {code:'KeyA'}));
                const rect = document.querySelector('#remote-rgb').getBoundingClientRect();
                for (const [type,x,y] of [['mousedown',480,270],['mouseup',1440,810]]) {
                    const clientX = rect.left + x, clientY = rect.top + y;
                    const target = document.elementFromPoint(clientX,clientY);
                    target.dispatchEvent(new MouseEvent(type, {bubbles:true, clientX, clientY}));
                }
                return [rect.width,rect.height,packets];
            }""") == [1920, 1080, [
                [4, 30, 0, 1, 0], [4, 30, 0, 0, 0],
                [1, 0, 0, 0, 64, 0, 64, 0, 0], [2, 1, 1, 0],
                [1, 1, 0, 255, 191, 255, 191, 0, 0], [2, 1, 0, 0],
            ]]
        if case == "old_protocol":
            player.evaluate("""() => peer.ondatachannel({channel:{
                label:'portal-rgb-v1', protocol:'portal-mask-br-v1', close() {}
            }})""")
            assert "要求整窗 RGB v2" in player.locator("#status-sub").inner_text()
        assert page.evaluate("ended") == []
    player.close()
    page.wait_for_function("ended.length > 0", timeout=3000)
    assert page.evaluate("ended") == [["/api/monitor/session-end", "fixture"]]


@pytest.mark.parametrize("stage, reason", [
    ("connecting", "安全连接未完成"),
    ("connected", "整窗 RGB 通道未就绪"),
    ("failed", "媒体连接失败"),
])
def test_strict_player_waits_for_pixels_not_ice(player_page, stage, reason):
    page = player_page
    page.add_init_script("""
        localStorage.setItem('portal_token', 'local-fixture');
        window.fallback = 0;
        window.fetch = async url => {
            if (url.endsWith('/fallback-guacamole')) fallback++;
            return new Response(JSON.stringify({app_launch:{allow_guac_fallback:true}}));
        };
        window.WebSocket = class {
            constructor() { window.signal = this; this.closes = 0; }
            close() { this.closes++; }
        };
        window.RTCPeerConnection = class {
            constructor() { window.peer = this; this.closes = 0; }
            close() { this.closes++; }
        };
        const timer = window.setTimeout;
        window.setTimeout = (fn, delay, ...args) => {
            if (delay === 10000) window.deadline = fn;
            return timer(fn, delay, ...args);
        };
    """)
    page.goto(page.url.split('/js/')[0] + '/stream.html?session_id=fixture&rgbDraw=worker')
    page.wait_for_function("!!window.signal?.onmessage")
    result = page.evaluate("""stage => {
        const video = document.querySelector('#remote-video');
        const sent = [];
        function act() {
            window.dispatchEvent(new KeyboardEvent('keydown', {code:'KeyA'}));
            window.dispatchEvent(new KeyboardEvent('keyup', {code:'KeyA'}));
            video.dispatchEvent(new MouseEvent('mousedown', {bubbles:true}));
            video.dispatchEvent(new MouseEvent('mouseup', {bubbles:true}));
            video.dispatchEvent(new WheelEvent('wheel', {deltaY:10}));
        }
        peer.iceConnectionState = 'connected';
        peer.connectionState = 'connecting';
        peer.oniceconnectionstatechange();
        const waiting = document.querySelector('#status-text').textContent;
        peer.connectionState = stage;
        peer.onconnectionstatechange?.();
        const immediate = peer.closes;
        peer.ondatachannel({channel: {
            label:'input-reliable', readyState:'open', close() {},
            send(buf) { if (typeof buf !== 'string') sent.push(new Uint8Array(buf)[0]); }
        }});
        act();
        window.deadline();
        act();
        peer.onconnectionstatechange?.();
        return {sent,waiting,immediate,closes:[peer.closes,signal.closes],fallback,
                detail:document.querySelector('#status-sub').textContent};
    }""", stage)
    assert result["sent"] == []
    assert result["immediate"] == int(stage == "failed")
    assert "建立媒体连接" in result["waiting"]
    assert reason in result["detail"]
    assert result["closes"] == [1, 1] and result["fallback"] == 0


@pytest.mark.parametrize("name,hide", [("freecad", True), ("ElmerGUI", False)])
def test_hybrid_camera_does_not_freeze_behind_still(player_page, name, hide):
    page = player_page
    page.add_init_script("""
        localStorage.setItem('portal_token', crypto.randomUUID());
        window.fetch = async () => new Response(JSON.stringify({
            app_launch: {app_name: 'APP', allow_guac_fallback: false}, ice_servers: []
        }));
        window.WebSocket = class { close() {} };
        window.RTCPeerConnection = class {
            constructor() { window.peer = this; }
            getStats() { return [{type:'inbound-rtp',kind:'video',framesPerSecond:5}]; }
            close() {}
        };
        window.requests = 0;
    """.replace("'APP'", repr(name)))
    if hide:
        # Force the RGB module to load first. Attaching it before the controller
        # used to leave an untracked canvas over the video until the next still.
        slow_controller = "await new Promise(resolve => setTimeout(resolve, 600));\n" + (
            JS / "stream-hybrid.js").read_text(encoding="utf8")
        page.route("**/js/stream-hybrid.js*", lambda route: route.fulfill(
            content_type="text/javascript", body=slow_controller))
    page.route("**/js/stream-rgb.js", lambda route: route.fulfill(content_type="text/javascript", body="""
        export function attach(ch, video, ready, lane, frame) {
            window.still = () => { ready(true, 1920, 1080); frame(1); };
            return {resize() {}, setVisible(value) { window.visible = value; }};
        }
    """))
    page.goto(page.url.split('/js/')[0] + '/stream.html?session_id=fixture')
    page.wait_for_function("!!window.peer?.ondatachannel", timeout=5000)
    page.evaluate("""() => {
        const v = document.querySelector('#remote-video');
        Object.defineProperties(v, {videoWidth:{value:1920}, videoHeight:{value:1080}});
        v.requestVideoFrameCallback = cb => window.frame = cb;
        peer.ondatachannel({channel:{label:'input-reliable',readyState:'open',send(msg) {
            if (typeof msg === 'string' && JSON.parse(msg).type === 'request_still_rgb') requests++;
        }}});
        peer.ondatachannel({channel:{label:'portal-still-rgb-v1',readyState:'open',close() {}}});
        peer.ontrack({receiver:{},streams:[new MediaStream()]});
        peer.iceConnectionState = 'connected';
        peer.oniceconnectionstatechange();
    }""")
    page.wait_for_function("!!window.still && !!window.frame")
    page.evaluate("() => window.still()")
    page.wait_for_function("document.querySelector('#hud-metrics').textContent.includes('后台视频 5 FPS')", timeout=5000)
    result = page.evaluate("""() => {
        for (const mediaTime of [0, .21, .42, .63]) frame(performance.now(), {mediaTime});
        const idle = visible;
        for (const mediaTime of [.65, .67, .69]) frame(performance.now(), {mediaTime});
        still();
        return [idle, visible];
    }""")
    assert result == [True, not hide]
    if hide:
        page.wait_for_function("window.requests === 1", timeout=3000)
        assert page.evaluate("() => { still(); return visible; }")


def test_drag_endpoint_is_reliable_but_blur_and_outside_only_release(player_page):
    # Local player and mock channels only: never send input to a desktop.
    page = player_page
    page.add_init_script("""
        localStorage.setItem('portal_token', 'local-fixture');
        window.fetch = async () => new Response(JSON.stringify({
            app_launch: {allow_guac_fallback: false}, ice_servers: []
        }));
        window.WebSocket = class { close() {} };
        window.RTCPeerConnection = class { constructor() { window.peer = this; } close() {} };
    """)
    page.goto(page.url.split('/js/')[0] + '/stream.html?session_id=fixture')
    page.wait_for_function("!!window.peer?.ondatachannel", timeout=5000)
    packets = page.evaluate("""() => {
        const v = document.querySelector('#remote-video');
        Object.defineProperties(v, {videoWidth:{value:1920}, videoHeight:{value:1080}});
        v.getBoundingClientRect = () => ({left:10, top:20, width:960, height:640});
        const packets = [];
        for (const lane of ['reliable','unreliable']) {
            peer.ondatachannel({channel: {
                label: 'input-' + lane, readyState: 'open',
                send(buf) {
                    if (typeof buf === 'string') return;
                    const view = new DataView(buf);
                    packets.push(view.getUint8(0) === 1 ?
                        [lane, 'move', ...[1,3,5].map(i=>view.getUint16(i,true))] :
                        [lane, 'button', view.getUint8(1), view.getUint8(2)]);
                }
            }});
        }
        function mouse(type, x, y) {
            v.dispatchEvent(new MouseEvent(type, {bubbles:true, button:1, clientX:x, clientY:y}));
        }
        mouse('mousedown',250,205);
        mouse('mousemove',490,340);
        mouse('mouseup',730,475);
        mouse('mouseup',730,475);
        mouse('mousedown',250,205);
        mouse('mouseup',490,35); // top letterbox
        mouse('mousedown',250,205);
        window.dispatchEvent(new Event('blur'));
        mouse('mousedown',250,205);
        mouse('mouseup',250,205); // plain click: no extra endpoint
        mouse('mousedown',250,205);
        mouse('mousemove',490,340);
        mouse('mouseup',250,205); // return to the press point
        return packets;
    }""")
    down = ["reliable", "button", 2, 1]
    up = ["reliable", "button", 2, 0]
    assert packets == [
        ["reliable", "move", 0, 16384, 16384], down,
        ["unreliable", "move", 1, 32768, 32768],
        ["reliable", "move", 2, 49151, 49151], up,
        ["reliable", "move", 3, 16384, 16384], down, up,
        ["reliable", "move", 4, 16384, 16384], down, up,
        ["reliable", "move", 5, 16384, 16384], down, up,
        ["reliable", "move", 6, 16384, 16384], down,
        ["unreliable", "move", 7, 32768, 32768],
        ["reliable", "move", 8, 16384, 16384], up,
    ]


@pytest.mark.parametrize("case", ["early", "limit", "closed", "closed_during_answer"])
def test_ice_arriving_before_offer_or_during_sdp_is_not_lost(player_page, case):
    # No live portal. Hold setRemoteDescription open to force both races.
    page = player_page
    page.add_init_script("""
        localStorage.setItem('portal_token', 'local-fixture');
        window.fetch = async () => new Response(JSON.stringify({
            app_launch: {allow_guac_fallback: false}, ice_servers: []
        }));
        window.WebSocket = class {
            constructor() { window.signal = this; }
            send(data) { if (JSON.parse(data).type === 'answer') window.answered = true; }
        };
        window.calls = [];
        window.RTCPeerConnection = class {
            async setRemoteDescription(desc) {
                await new Promise(resolve => window.resumeOffer = resolve);
                this.remoteDescription = desc;
            }
            async addIceCandidate(c) {
                if (!this.remoteDescription) throw new DOMException('early', 'InvalidStateError');
                if (c.sdpMid === 'invalid') throw new DOMException('bad mid', 'OperationError');
                calls.push(c.sdpMid);
            }
            async createAnswer() {
                if (window.closeAtAnswer) window.dispatchEvent(new Event('pagehide'));
                return {type: 'answer', sdp: ''};
            }
            async setLocalDescription() {}
        };
    """)
    page.goto(page.url.split('/js/')[0] + '/stream.html?session_id=fixture')
    page.wait_for_function("!!window.signal?.onmessage")
    result = page.evaluate("""async scenario => {
        window.closeAtAnswer = scenario === 'closed_during_answer';
        const deliver = msg => signal.onmessage({data: JSON.stringify(msg)});
        const candidate = sdpMid => deliver({
            type:'ice_candidate', candidate:{candidate:'', sdpMid}
        });
        await candidate('first');
        await candidate('invalid');
        const offer = deliver({type:'offer', sdp:'v=0'});
        await candidate('during');
        if (scenario === 'limit') {
            for (let i = 0; i < 64; i++) await candidate(String(i));
        }
        if (scenario === 'closed') window.dispatchEvent(new Event('pagehide'));
        resumeOffer();
        await offer;
        await candidate('last');
        return [!!window.answered, calls];
    }""", case)
    if case == "closed":
        assert result == [False, []]
    elif case == "closed_during_answer":
        assert result == [False, ["first", "during"]]
    else:
        # Three queued entries, including one invalid mid, consume capacity.
        extra = [str(i) for i in range(61)] if case == "limit" else []
        assert result == [True, ["first", "during", *extra, "last"]]


def test_portal_worker_decodes_first_and_last_pixel_and_rejects_wrong_base(player_page):
    page = player_page
    # Real Brotli payloads: 259200-byte bitmap followed by changed BGR triples.
    result = page.evaluate("""() => new Promise((resolve, reject) => {
        const worker = new Worker('/js/stream-mask-worker.js');
        const timer = setTimeout(() => reject(Error('decoder timeout')), 5000);
        const samples = [];
        function send(id, base, hex) {
            const packet = new ArrayBuffer(8 + hex.length / 2);
            const header = new DataView(packet);
            header.setUint32(0, id, true);
            header.setUint32(4, base, true);
            new Uint8Array(packet, 8).set(hex.match(/../g).map(v => parseInt(v,16)));
            const buffer = new ArrayBuffer(1920*1080*4);
            worker.postMessage({packet, buffer}, [packet, buffer]);
        }
        worker.onerror = () => reject(Error('decoder unavailable'));
        worker.onmessage = ({data}) => {
            const delta = '5b82f4837f6022d7224d2e2f4d2e0b04e2b00f8876';
            if (data.ready && data.mask)
                return send(1, 0, '5b85f4837fdce00a9224499281f892e5b240e00dfb00e1cbe90e');
            if (data.error) {
                worker.terminate();
                clearTimeout(timer);
                return resolve([samples, data.error]);
            }
            const pixels = new Uint8Array(data.buffer);
            samples.push([...pixels.slice(0,8), ...pixels.slice(-4)]);
            if (data.id === 1) return send(2,1,delta);
            if (data.id === 2) return send(3,1,delta);
            reject(Error('accepted stale reference'));
        };
    })""")
    assert result == [[
        [15, 10, 5, 255, 0, 0, 0, 255, 30, 25, 20, 255],
        [15, 10, 5, 255, 45, 40, 35, 255, 30, 25, 20, 255],
    ], "Mask reconstruction failed: -1"]


@pytest.mark.skipif(not os.environ.get("PDE_CONFIRMED_FIXTURE"), reason="run Rust export_confirmed_contract first")
@pytest.mark.parametrize("direct", [False, True])
def test_confirmed_mask_contract(player_page, direct):
    import base64

    fixture = Path(os.environ["PDE_CONFIRMED_FIXTURE"]).read_bytes()
    check = (ROOT / "scripts/pde_wasm/check-confirmed.js").read_text(encoding="utf8")
    result = player_page.evaluate(check, {"fixture": base64.b64encode(fixture).decode("ascii"),
                                          "direct": direct})
    assert result == {"frames": 18, "maximum": 2, "rejected": 9}


def test_mask_decoder_sparse_dense_and_wrong_color_counts(player_page):
    # Bits 33*i for i=0..31 exercise every bit in a 32-bit word, plus the last
    # pixel. Brotli payloads contain 33, 32, or 34 copies of BGR (15,25,35).
    packets = {
        "sparse": "5be2f483ff482dd68cf14e0c06170cdbeb36e18cc7481b72186810ea031c80011a4cbf0e241a8bc343e2ae0f98fe1a00",
        "short": "5bdff483ff482dd68cf14e0c06170cdbeb36e18cc7481b72186810ea031c80011a4cbf0e241a8bc343e2ae0fd8fd1a00",
        "long": "5be5f483ff482dd68cf14e0c06170cdbeb36e18cc7481b72186810ea031c80011a4cbf0e241a8bc343e2ae0f58ff1a00",
        "dense": "9b7fe062f8a515283cfed5639fd50108c8611ff8db712f0c",
        "empty": "5b7ff4837f02201e0b0472d80700",
    }
    player_page.evaluate("""async packets => {
        const n = 1920 * 1080;
        for (const invalid of ['short', 'long']) {
            const worker = new Worker('/js/stream-mask-worker.js');
            function receive() {
                return new Promise((resolve, reject) => {
                    const timer = setTimeout(() => reject(Error('Missing decoder reply')), 5000);
                    worker.onmessage = e => { clearTimeout(timer); resolve(e.data); };
                    worker.onerror = () => { clearTimeout(timer); reject(Error('Worker error')); };
                });
            }
            try {
                if (!(await receive()).mask) throw Error('No decoder');
                let id = 0;
                for (const kind of ['sparse', 'empty', 'dense', invalid]) {
                    const body = Uint8Array.from(packets[kind].match(/../g), v => parseInt(v, 16));
                    const packet = new ArrayBuffer(body.length + 8), buffer = new ArrayBuffer(n*4);
                    new Uint32Array(packet, 0, 2).set([id+1, id]);
                    new Uint8Array(packet, 8).set(body);
                    const reply = receive();
                    worker.postMessage({packet, buffer}, [packet, buffer]);
                    const data = await reply;
                    if (kind === invalid) {
                        if (data.error !== 'Mask reconstruction failed: -5') throw Error('Color count accepted');
                        break;
                    }
                    if (data.id !== ++id || data.buffer.byteLength !== n*4) throw Error('Wrong output');
                    const image = new Uint32Array(data.buffer);
                    for (let i = 0; i < n; i++) {
                        const marked = (i <= 33*31 && i%33 === 0) || i === n-1;
                        const expected = kind === 'dense' ? 0xff0a141e : marked ? 0xff0f1923 : 0xff000000;
                        if (image[i] !== expected) throw Error(kind + ' pixel ' + i);
                    }
                }
            } finally { worker.terminate(); }
        }
    }""", packets)


def test_rejected_mask_reset_preserves_confirmed_pixels_and_reference(player_page):
    # Test the shipped WASM directly: the player still terminates on any bad packet.
    with player_page.expect_worker(timeout=5000) as started:
        player_page.evaluate("() => { window.decoder = new Worker('/js/mask-br.js'); }")
    try:
        result = started.value.evaluate("""async () => {
            const wasm = await createMask();
            const pixels = new Uint32Array(wasm.HEAPU8.buffer, wasm._mask_output(), 1920*1080);
            function apply(id, base, hex) {
                const bytes = Uint8Array.from(hex.match(/../g), v => parseInt(v,16));
                wasm.HEAPU8.set(bytes, wasm._mask_input());
                return wasm._decode_mask(id, base, bytes.length);
            }
            const dense = '9b7fe062f8a515283cfed5639fd50108c8611ff8db712f0c';
            const short = '5bdff483ff482dd68cf14e0c06170cdbeb36e18cc7481b72186810ea031c80011a4cbf0e241a8bc343e2ae0fd8fd1a00';
            const empty = '5b7ff4837f02201e0b0472d80700';
            const intact = () => pixels.every(v => v === 0xff0a141e);
            return [apply(1,0,dense), intact(), apply(2,0,short), intact(),
                    apply(3,1,empty), intact(), apply(4,0,empty), pixels.every(v => v === 0xff000000)];
        }""")
        assert result == [0, True, -5, True, 0, True, 0, True]
    finally:
        player_page.evaluate("decoder.terminate()")


def test_worker_draw_v2_burst_and_resize_failure(player_page):
    result = player_page.evaluate("""async () => {
        history.replaceState(null, '', '?rgbDraw=worker');
        const {attach} = await import('/js/stream-rgb.js');
        const video = document.body.appendChild(document.createElement('video'));
        const feedback = [], states = [];
        function send(id, width = 1920) {
            const hex = id === 1 ? '5b85f4837fdce00a9224499281f892e5b240e00dfb00e1cbe90e'
                : '5b82f4837f6022d7224d2e2f4d2e0b04e2b00f8876';
            const body = new Uint8Array(8 + hex.length / 2);
            body.set(hex.match(/../g).map(v => parseInt(v, 16)), 8);
            new DataView(body.buffer).setUint32(0, id, true);
            new DataView(body.buffer).setUint32(4, id - 1, true);
            const header = new DataView(new ArrayBuffer(8));
            header.setUint32(0, body.length, true);
            header.setUint16(4, width, true);
            header.setUint16(6, 1080, true);
            channel.onmessage({data: header.buffer});
            channel.onmessage({data: body.buffer});
        }
        const channel = {
            protocol: 'portal-mask-br-v2', readyState: 'open',
            send(buffer) { feedback.push(Array.from(new Uint32Array(buffer))); },
            close() { this.readyState = 'closed'; }
        };
        const stream = attach(channel, video, active => states.push(active));
        const wait = async count => {
            const until = performance.now() + 5000;
            while (feedback.length < count) {
                if (performance.now() > until || channel.readyState !== 'open') throw Error('Missing ACK');
                await new Promise(r => setTimeout(r, 5));
            }
        };
        try {
            await wait(1);
            send(1); send(2); send(3);
            await wait(7);
            const canvas = document.querySelector('#remote-rgb');
            let transferred = false;
            try { canvas.getContext('2d'); } catch (e) { transferred = e.name === 'InvalidStateError'; }
            send(4, 1280);
            return [feedback, states, transferred, canvas.isConnected, channel.readyState];
        } finally { stream.close(); }
    }""")
    assert result == [
        [[0x324B534D], [1, 0x32564352], [2, 0x32564352], [3, 0x32564352], [1], [2], [3]],
        [True, False], True, False, 'closed',
    ]


@pytest.mark.parametrize("symbols", [
    "PRESENT_RGB_LAB", "PRESENT_RGB_LAB;MANAGED_APP",
    "PRESENT_RGB_LAB;MANAGED_APP;FREECAD_PRESENT_LAB",
])
def test_launcher_binds_only_a_live_independent_provider(tmp_path, symbols):
    compiler = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")
    if not compiler.exists():
        pytest.skip("Windows .NET Framework compiler required")
    harness = tmp_path / "Probe.cs"
    harness.write_text(r"""
using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
namespace NercarPortal {
    internal static class PublishedApplication {
        internal const string Alias = "portal-lab";
        internal const string Executable = "unused.exe";
    }
    class Probe {
        static void Reject(Action action) {
            try { action(); } catch (InvalidOperationException) { return; }
            throw new Exception("Invalid lab profile accepted");
        }
        static int Main(string[] args) {
            if (args.Length != 0) {
                string id = Environment.GetEnvironmentVariable("PORTAL_PRESENT_LAB");
                using (var ready = new EventWaitHandle(false, EventResetMode.AutoReset,
                                                       @"Local\PortalPresent-" + id + "-ready")) {
                    Thread.Sleep(100);
                    ready.Set();
                    Console.ReadLine();
                }
                return 0;
            }
#if FREECAD_PRESENT_LAB
            foreach (var alias in new[] { "portal-freecad", "portal-", "portal-x/y", "portal-X" })
                Reject(() => PortalFreeCADLauncher.LabRequestDirectory(alias));
            if (PortalFreeCADLauncher.LabRequestDirectory("portal-lab") != @"U:\.portal-stream\portal-lab")
                return 4;
            string bin = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, @"FreeCAD-lab\bin");
            Directory.CreateDirectory(bin);
            string exe = Path.Combine(bin, "FreeCAD.exe");
            var cad = new ProcessStartInfo(exe) { UseShellExecute = false };
            PortalFreeCADLauncher.PreparePresentLab(cad);
            // These files are empty. Never run any CAD executable in this test.
            foreach (var file in new[] { "FreeCAD.exe", "opengl32.dll", "libgallium_wgl.dll",
                                          "qt_present_lab.py", "portal_present.FCMacro" }) {
                Reject(() => PortalFreeCADLauncher.ConfigureFreeCadProvider(cad));
                File.WriteAllText(Path.Combine(bin, file), "");
            }
            foreach (var name in new[] { "PDE_RGB_REPLAY", "PDE_FREECAD_TEST", "PORTAL_CPU_TEST_DIR" }) {
                cad.EnvironmentVariables[name] = "1";
                Reject(() => PortalFreeCADLauncher.ConfigureFreeCadProvider(cad));
                cad.EnvironmentVariables.Remove(name);
            }
            cad.FileName = Path.Combine(bin, @".\FreeCAD.exe");
            Reject(() => PortalFreeCADLauncher.ConfigureFreeCadProvider(cad));
            cad.FileName = exe;
            cad.EnvironmentVariables["QT_OPENGL_DLL"] = "unexpected.dll";
            PortalFreeCADLauncher.ConfigureFreeCadProvider(cad);
            if (cad.EnvironmentVariables["QT_OPENGL_DLL"] != Path.Combine(bin, "opengl32.dll")) return 5;
            if (cad.Arguments != "\"" + Path.Combine(bin, "portal_present.FCMacro") + "\"") return 3;
            Reject(() => PortalFreeCADLauncher.ConfigureFreeCadProvider(cad));
#endif
            var app = new ProcessStartInfo(Environment.GetCommandLineArgs()[0], "child");
            app.UseShellExecute = false;
            app.RedirectStandardInput = true;
            var worker = new ProcessStartInfo { UseShellExecute = false };
            worker.EnvironmentVariables.Remove("PDE_RGB_REPLAY");
            app.EnvironmentVariables["PORTAL_PRESENT_LAB"] = "bad";
            Reject(() => PortalFreeCADLauncher.BindPresentLab(worker, app));
            PortalFreeCADLauncher.PreparePresentLab(app);
            string first = app.EnvironmentVariables["PORTAL_PRESENT_LAB"];
            PortalFreeCADLauncher.PreparePresentLab(app);
            using (var p = Process.Start(app)) {
                try {
                    PortalFreeCADLauncher.BindPresentLab(worker, p.StartInfo);
                    string id = worker.EnvironmentVariables["PORTAL_PRESENT_LAB"];
                    if (id == first || id.Length != 32 || worker.EnvironmentVariables["PDE_RGB_RECEIPT"] != "1"
                        || worker.EnvironmentVariables["PORTAL_STREAM_REQUIRE_PRESENT_V2"] != "1") return 1;
                    Reject(() => PortalFreeCADLauncher.WaitForPresentLab(p,0));
                    PortalFreeCADLauncher.WaitForPresentLab(p,5000);
                    using (var ev = EventWaitHandle.OpenExisting(@"Local\PortalPresent-" + id + "-ready"))
                        if (!ev.WaitOne(0)) return 2;
                    worker.EnvironmentVariables["PDE_RGB_REPLAY"] = "blocked";
                    Reject(() => PortalFreeCADLauncher.BindPresentLab(worker, app));
                } finally {
                    p.StandardInput.Close();
                    if (!p.WaitForExit(3000)) p.Kill();
                }
            }
            return 0;
        }
    }
}
""", encoding="utf8")
    exe = tmp_path / "probe.exe"
    subprocess.run([compiler, "/nologo", "/codepage:65001", "/main:NercarPortal.Probe",
                    f"/define:{symbols}", f"/out:{exe}", ROOT / "scripts/windows/PortalFreeCADLauncher.cs",
                    harness], check=True)
    subprocess.run([exe], check=True, timeout=15)


@pytest.mark.skipif(not os.environ.get('PDE_MOTION_FIXTURE'), reason='export Rust motion fixture first')
def test_motion_mask_contract(player_page):
    import base64
    wire = Path(os.environ['PDE_MOTION_FIXTURE']).read_bytes()
    check = (ROOT / 'scripts/pde_wasm/check-motion.js').read_text(encoding='utf8')
    report = player_page.evaluate(check, base64.b64encode(wire).decode('ascii'))
    print('motion contract', report)
    assert report['errors'][0] == report['errors'][-1] == 0
    assert max(report['errors']) <= 2
    assert report['stats']['complete'] == 1


@pytest.mark.parametrize('probe', ['count', 'worker', 'main', 'timeout', 'error', 'skipped'])
def test_lab_video_probe_completion_and_worker_transfer(player_page, probe):
    # Edge instrumentation contract only, never a performance sample.
    page = player_page
    mode = probe if probe in ('main', 'count') else 'worker'
    trace = (ROOT / 'scripts/webrtc_lab_trace.js').read_text(encoding='utf8')
    origin = page.url.split('/js/')[0]
    page.route(origin + '/stream.html', lambda route: route.fulfill(
        content_type='text/html', body='<video id="remote-video" muted autoplay></video>'))
    page.add_init_script(script=f"window.labVideoProbe = '{mode}';\n" + trace)
    page.goto(origin + '/stream.html')
    result = page.evaluate('''async scenario => {
        const video = document.querySelector('video');
        const canvas = document.createElement('canvas');
        canvas.width = 1920; canvas.height = 1080;
        const ctx = canvas.getContext('2d');
        let reads = 0;
        const original = CanvasRenderingContext2D.prototype.getImageData;
        CanvasRenderingContext2D.prototype.getImageData = function(...a) {
            reads++; return original.apply(this, a);
        };
        video.srcObject = canvas.captureStream(0);
        const track = video.srcObject.getVideoTracks()[0];
        const playback = video.play();
        for (let i = 0; i < 3; i++) {
            await new Promise(r => setTimeout(r, 75));
            ctx.fillRect(0, 0, 1920, 1080);
            track.requestFrame();
        }
        await playback;
        await new Promise(r => setTimeout(r, 100));
        if (['timeout', 'skipped'].includes(scenario)) {
            const post = Worker.prototype.postMessage;
            Worker.prototype.postMessage = function (msg, ...rest) {
                if (msg.image && scenario === 'timeout') { msg.image.close(); return; }
                if (msg.image) return setTimeout(() => post.call(this, msg, ...rest), 250);
                return post.call(this, msg, ...rest);
            };
        }
        if (scenario === 'error') window.VideoFrame = class { constructor() { throw Error('fixture'); } };
        labTrace.active = true;
        const count = scenario === 'timeout' || scenario === 'error' ? 1 : 4;
        for (let i = 0; i < count; ++i) {
            ctx.fillStyle = i % 2 ? 'white' : 'black';
            ctx.fillRect(0, 0, 1920, 1080);
            track.requestFrame();
            const until = performance.now() + 2500;
            while (labTrace.frames.length <= i || (scenario === 'worker' && labTrace.pendingSamples)) {
                if (performance.now() > until) throw Error('No callback or worker reply');
                await new Promise(resolve => setTimeout(resolve, 8));
            }
        }
        const result = await labFinish();
        track.stop();
        return {reads, error: result.probeError, status: result.sampleStatus, pending: result.pendingSamples,
                samples: result.frames.map(r => r[2]), invalid: result.invalid || null};
    }''', probe)
    assert not result['invalid']
    assert result['status'] == ('complete' if probe in ('main', 'worker') else probe), result
    assert (result['reads'] > 0) == (probe == 'main')
    if probe == 'count':
        assert all(x is None for x in result['samples'])
    if probe in ('main', 'worker'):
        assert max(result['samples']) == 128 * 72 and not result['pending']
