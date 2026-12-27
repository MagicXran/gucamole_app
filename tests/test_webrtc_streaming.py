"""
WebRTC 3D 流化控制面与异构 GPU/CPU 自动降级单元测试
"""

import base64
import hashlib
import hmac
import sys
import types

import pytest

from backend.models import AppAdminResponse, AppCreateRequest, LaunchOrQueueResponse


def _import_webrtc_router():
    """在未安装 fastapi/jwt/mysql-connector 的轻量环境中仍可测试核心纯函数与信令中心。"""
    try:
        import backend.webrtc_router as wr
        return wr
    except ModuleNotFoundError:
        class _DummyRouter:
            def __init__(self, *args, **kwargs): pass
            def get(self, *args, **kwargs): return lambda fn: fn
            def post(self, *args, **kwargs): return lambda fn: fn
            def websocket(self, *args, **kwargs): return lambda fn: fn

        fake_fastapi = types.ModuleType("fastapi")
        fake_fastapi.APIRouter = _DummyRouter
        fake_fastapi.Depends = lambda x=None: x
        fake_fastapi.HTTPException = Exception
        fake_fastapi.Query = lambda *a, **kw: None
        fake_fastapi.Request = object
        fake_fastapi.WebSocket = object
        fake_fastapi.WebSocketDisconnect = Exception
        fake_fastapi.status = types.SimpleNamespace(HTTP_401_UNAUTHORIZED=401, HTTP_404_NOT_FOUND=404, HTTP_409_CONFLICT=409, HTTP_502_BAD_GATEWAY=502)

        fake_jwt = types.ModuleType("jwt")
        fake_jwt.decode = lambda *a, **kw: {}

        fake_auth = types.ModuleType("backend.auth")
        fake_auth.JWT_ALGORITHM = "HS256"
        fake_auth.JWT_SECRET = "test-secret"
        fake_auth.get_current_user = lambda: None
        fake_auth.require_admin = lambda: None

        fake_db = types.ModuleType("backend.database")
        fake_db.db = types.SimpleNamespace(execute_query=lambda *a, **kw: None, execute_update=lambda *a, **kw: 1)

        sys.modules.setdefault("fastapi", fake_fastapi)
        sys.modules.setdefault("jwt", fake_jwt)
        sys.modules.setdefault("backend.auth", fake_auth)
        sys.modules.setdefault("backend.database", fake_db)
        import backend.webrtc_router as wr
        return wr


wr = _import_webrtc_router()


def test_compute_node_effective_tier_all_levels():
    # 1. 纯 CPU Windows Server -> CPU_WARP_SOFT
    assert wr.compute_node_effective_tier({"gpu_adapters": []}) == wr.TIER_CPU_WARP_SOFT
    # 2. 物理 GPU + 有空闲 NVENC -> GPU_HW_ZEROCOPY
    caps_gpu = {
        "gpu_adapters": [
            {
                "name": "NVIDIA RTX A4000",
                "is_software": False,
                "hw_encoders": ["h264_nvenc"],
                "nvenc_max_sessions": 999,
                "nvenc_active_sessions": 2,
            }
        ]
    }
    assert wr.compute_node_effective_tier(caps_gpu) == wr.TIER_GPU_HW_ZEROCOPY
    # 3. GeForce 达到 8 路 NVENC 上限 -> 自动降级 GPU_RENDER_CPU_ENC
    caps_full = {
        "gpu_adapters": [
            {
                "name": "NVIDIA GeForce RTX 4090",
                "is_software": False,
                "hw_encoders": ["h264_nvenc"],
                "nvenc_max_sessions": 8,
                "nvenc_active_sessions": 8,
            }
        ]
    }
    assert wr.compute_node_effective_tier(caps_full) == wr.TIER_GPU_RENDER_CPU_ENC


def test_score_member_for_gpu_policy():
    # required: 纯 CPU 节点不可选中
    assert wr.score_member_for_gpu_policy("required", wr.TIER_CPU_WARP_SOFT)[0] is False
    assert wr.score_member_for_gpu_policy("required", wr.TIER_GPU_HW_ZEROCOPY)[0] is True

    # preferred: GPU硬编 > GPU渲染+软编 > 纯CPU
    _, p_gpu, _ = wr.score_member_for_gpu_policy("preferred", wr.TIER_GPU_HW_ZEROCOPY)
    _, p_hyb, _ = wr.score_member_for_gpu_policy("preferred", wr.TIER_GPU_RENDER_CPU_ENC)
    _, p_cpu, _ = wr.score_member_for_gpu_policy("preferred", wr.TIER_CPU_WARP_SOFT)
    assert p_gpu < p_hyb < p_cpu

    # none: 纯 CPU 优先，把 GPU 留给 3D 软件
    _, n_cpu, _ = wr.score_member_for_gpu_policy("none", wr.TIER_CPU_WARP_SOFT)
    _, n_gpu, _ = wr.score_member_for_gpu_policy("none", wr.TIER_GPU_HW_ZEROCOPY)
    assert n_cpu < n_gpu


def test_build_turn_ice_servers_hmac():
    cfg = {
        "stun_urls": ["stun:portal.internal:3478"],
        "turn_urls": ["turn:portal.internal:3478?transport=udp"],
        "turn_secret": "unit-test-secret",
        "turn_ttl_seconds": 600,
    }
    servers = wr.build_turn_ice_servers(user_id=7, config=cfg)
    assert len(servers) == 2
    assert servers[0] == {"urls": "stun:portal.internal:3478"}
    turn = servers[1]
    assert turn["username"].endswith(":portal_u7")
    expected = base64.b64encode(
        hmac.new(b"unit-test-secret", turn["username"].encode("utf-8"), hashlib.sha1).digest()
    ).decode("ascii")
    assert turn["credential"] == expected


def test_signaling_hub_agent_resolution():
    hub = wr.WebRTCSignalingHub()
    hub.register_agent(
        agent_id="win-cpu-01",
        hostname="192.168.56.6",
        websocket=object(),
        capabilities={"gpu_adapters": [], "max_tier": "CPU_WARP_SOFT"},
    )
    resolved_by_id = hub.resolve_agent(stream_agent_id="win-cpu-01")
    resolved_by_host = hub.resolve_agent(hostname="192.168.56.6")
    assert resolved_by_id is resolved_by_host
    assert resolved_by_id.effective_tier == wr.TIER_CPU_WARP_SOFT


def test_pydantic_streaming_models_defaults():
    req = AppCreateRequest(name="ANSYS Fluent", hostname="192.168.56.6", stream_engine="auto", gpu_policy="preferred")
    assert req.stream_engine == "auto"
    assert req.allow_guac_fallback is True
    assert req.max_fps == 60
    resp = LaunchOrQueueResponse(status="started", redirect_url="/stream.html?session_id=1", active_engine="webrtc", active_tier="CPU_WARP_SOFT")
    assert resp.active_engine == "webrtc"
    assert resp.active_tier == "CPU_WARP_SOFT"
    admin_resp = AppAdminResponse(
        id=1, name="ANSYS", icon="desktop", protocol="rdp", hostname="192.168.56.6", port=3389,
        stream_engine="auto", gpu_policy="preferred", allow_guac_fallback=True, max_fps=60,
        color_sampling="auto", is_active=True,
    )
    assert admin_resp.stream_engine == "auto"

class _WorkerSocket:
    def __init__(self, token="", messages=()):
        self.headers = {"x-stream-agent-token": token}
        self.messages = iter(messages)
        self.accepted = False
        self.closed = None
        self.sent = []

    async def accept(self):
        self.accepted = True

    async def close(self, code, reason):
        self.closed = (code, reason)

    async def receive_text(self):
        import json
        try:
            return json.dumps(next(self.messages))
        except StopIteration:
            raise wr.WebSocketDisconnect()

    async def send_text(self, message):
        import json
        self.sent.append(json.loads(message))


@pytest.mark.parametrize("name,expected", [
    ("||portal-freecad", "portal-freecad"),
    ("||portal-drawing", "portal-drawing"),
    ("||portal-not-published", None),
    ("portal-drawing", None),
    ("||portal-../drawing", None),
    ("||portal-DRAWING", None),
    ("||portal-drawing\n", None),
])
def test_published_remoteapp_aliases(name, expected):
    cfg = {"remoteapp_sidecar_enabled": True,
           "remoteapp_sidecar_aliases": ["portal-drawing", "portal-../drawing", "portal-DRAWING"]}
    assert wr.managed_remoteapp_alias(name, cfg) == expected
    assert wr.managed_remoteapp_alias(name, {}) is None
    cfg["remoteapp_sidecar_enabled"] = False
    assert wr.managed_remoteapp_alias(name, cfg) is None


def test_two_app_bootstraps_write_separate_requests(tmp_path, monkeypatch):
    import asyncio
    import sys

    hub = wr.WebRTCSignalingHub()
    cfg = {"remoteapp_sidecar_enabled": True, "remoteapp_sidecar_aliases": ["portal-editor"]}
    monkeypatch.setattr(wr, "_webrtc_config", lambda: cfg)
    monkeypatch.setattr(wr, "signaling_hub", hub)
    monkeypatch.setitem(sys.modules, "backend.drive_quota", types.SimpleNamespace(DRIVE_BASE=tmp_path))
    calls = []

    async def launch(**kwargs):
        calls.append(kwargs["target_connection_name"])
        await asyncio.sleep(0)
        return "/guacamole/test"

    # Bootstrap imports from backend.router lazily, so patch that exact lookup.
    monkeypatch.setitem(sys.modules, "backend.router", types.SimpleNamespace(
        _build_all_connections_with_errors=lambda uid: ({"app_6": {}, "app_7": {}}, {}),
        guac_service=types.SimpleNamespace(launch_connection=launch),
    ))
    for app, alias in [(6, "portal-freecad"), (7, "portal-editor")]:
        hub.bind_session(wr.StreamSessionBinding(
            session_id=f"session-{app}", user_id=7, app_id=app, agent_id=f"agent-{app}",
            tier=wr.TIER_CPU_WARP_SOFT, app_launch={
                "remoteapp_sidecar": True, "remote_app": "||" + alias, "sidecar_alias": alias,
            }))

    async def launch_both():
        user = types.SimpleNamespace(user_id=7, is_admin=False)
        req = types.SimpleNamespace(headers={})
        await asyncio.gather(*(wr.get_session_bootstrap(f"session-{app}", req, user) for app in (6, 7, 7)))

    asyncio.run(launch_both())
    folder = tmp_path / "portal_u7" / ".portal-stream"
    assert sorted(calls) == ["app_6", "app_7"]
    assert {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()} == {
        "session-6.request", "portal-editor/session-7.request",
    }


def _worker_binding():
    return wr.StreamSessionBinding(
        session_id="test-session", user_id=7, app_id=6,
        agent_id="session_test-session", tier=wr.TIER_CPU_WARP_SOFT,
        app_launch={"remoteapp_sidecar": True},
    )


def _worker_token(binding, **overrides):
    import time
    claims = {
        "aud": "portal-stream-worker", "sid": binding.session_id,
        "user_id": binding.user_id, "app_id": binding.app_id,
        "agent_id": binding.agent_id, "exp": int(time.time()) + 60,
    }
    claims.update(overrides)
    return wr.jwt.encode(claims, wr.JWT_SECRET, algorithm=wr.JWT_ALGORITHM)


@pytest.mark.parametrize("overrides", [
    {"sid": "other-session"}, {"user_id": 8}, {"app_id": 9},
    {"agent_id": "session_other"}, {"aud": "other-audience"}, {"exp": 1},
])
def test_scoped_worker_rejects_invalid_claims(monkeypatch, overrides):
    import asyncio
    hub = wr.WebRTCSignalingHub()
    binding = _worker_binding()
    hub.bind_session(binding)
    monkeypatch.setattr(wr, "signaling_hub", hub)
    monkeypatch.setattr(wr, "_webrtc_config", lambda: {})
    socket = _WorkerSocket(_worker_token(binding, **overrides))
    asyncio.run(wr.agent_signaling_ws(socket, binding.agent_id, "vm", ""))
    assert socket.closed[0] == 4401
    assert not socket.accepted
    assert hub.list_online_agents() == []


@pytest.mark.parametrize("scope,pid,accepted", [
    ("test-session", 1234, True), ("other-session", 1234, False),
    ("test-session", 0, False), ("test-session", "invalid", False),
])
def test_scoped_registration_validates_process_and_scope(monkeypatch, scope, pid, accepted):
    import asyncio
    hub = wr.WebRTCSignalingHub()
    binding = _worker_binding()
    binding.start_message = {"type": "start_session", "session_id": binding.session_id}
    binding.client_ws = _WorkerSocket()
    hub.bind_session(binding)
    monkeypatch.setattr(wr, "signaling_hub", hub)
    monkeypatch.setattr(wr, "_webrtc_config", lambda: {})
    socket = _WorkerSocket(_worker_token(binding), [{
        "type": "register", "session_scope": scope, "target_pid": pid,
        "capabilities": {"gpu_adapters": []},
    }])
    asyncio.run(wr.agent_signaling_ws(socket, binding.agent_id, "vm", ""))
    assert any(m.get("type") == "start_session" for m in socket.sent) == accepted
    assert hub.resolve_agent(hostname="vm") is None
    if accepted:
        assert binding.target_pid == pid
    else:
        assert socket.closed[0] == 4403


def test_old_agent_disconnect_preserves_replacement():
    hub = wr.WebRTCSignalingHub()
    old, new = object(), object()
    hub.register_agent("agent", "vm", old)
    hub.register_agent("agent", "vm", new)
    hub.unregister_agent("agent", websocket=old)
    assert hub.resolve_agent(stream_agent_id="agent").websocket is new


def test_remoteapp_fallback_reuses_existing_session(monkeypatch):
    import asyncio
    hub = wr.WebRTCSignalingHub()
    binding = _worker_binding()
    binding.remoteapp_url = "/guacamole/#/client/existing"
    hub.bind_session(binding)
    socket = _WorkerSocket()
    hub.register_agent(binding.agent_id, "", socket)
    monkeypatch.setattr(wr, "signaling_hub", hub)
    monkeypatch.setattr(wr, "db", types.SimpleNamespace(execute_query=lambda *a, **k: {
        "user_id": 7, "app_id": 6, "allow_guac_fallback": 1,
    }))
    writes = []
    monkeypatch.setattr(wr, "_persist_session_tier", lambda *a, **k: writes.append((a, k)))
    user = types.SimpleNamespace(user_id=7, is_admin=False)
    async def run():
        for _ in range(2):
            response = await wr.fallback_session_to_guacamole(binding.session_id, None, user)
            assert response["reuse_remoteapp"] is True
            assert response["redirect_url"] == binding.remoteapp_url
    asyncio.run(run())
    assert binding.rdp_active
    assert hub.get_session(binding.session_id) is binding
    assert all(m["type"] == "stop_session" for m in socket.sent)
    assert len(writes) == 2


def test_replaced_agent_cannot_forward_signaling(monkeypatch):
    import asyncio
    hub = wr.WebRTCSignalingHub()
    binding = _worker_binding()
    hub.bind_session(binding)
    client = _WorkerSocket()
    binding.client_ws = client
    replacement = _WorkerSocket()
    class ReplacedSocket(_WorkerSocket):
        async def receive_text(self):
            hub.register_agent(binding.agent_id, "", replacement)
            return '{"type":"offer","session_id":"test-session","sdp":"stale"}'
    socket = ReplacedSocket(_worker_token(binding))
    monkeypatch.setattr(wr, "signaling_hub", hub)
    monkeypatch.setattr(wr, "_webrtc_config", lambda: {})
    asyncio.run(wr.agent_signaling_ws(socket, binding.agent_id, "vm", ""))
    assert socket.closed == (4409, "agent_replaced")
    assert client.sent == []
    assert hub.resolve_agent(stream_agent_id=binding.agent_id).websocket is replacement


def test_rdp_session_rejects_media_restart(monkeypatch):
    import asyncio
    hub = wr.WebRTCSignalingHub()
    binding = _worker_binding()
    binding.rdp_active = True
    hub.bind_session(binding)
    monkeypatch.setattr(wr, "signaling_hub", hub)
    monkeypatch.setattr(wr, "_decode_ws_user", lambda token: types.SimpleNamespace(user_id=7, is_admin=False))
    socket = _WorkerSocket()
    asyncio.run(wr.client_signaling_ws(socket, binding.session_id, "test"))
    assert socket.closed == (4409, "rdp_active")
    assert not socket.accepted
    assert binding.start_message == {}


def test_worker_cannot_restart_released_binding(monkeypatch):
    import asyncio
    hub = wr.WebRTCSignalingHub()
    binding = _worker_binding()
    binding.start_message = {"type": "start_session"}
    hub.bind_session(binding)
    class ReleasedSocket(_WorkerSocket):
        async def receive_text(self):
            hub.release_session(binding.session_id)
            return '{"type":"register","session_scope":"test-session","target_pid":1234}'
    socket = ReleasedSocket(_worker_token(binding))
    monkeypatch.setattr(wr, "signaling_hub", hub)
    monkeypatch.setattr(wr, "_webrtc_config", lambda: {})
    asyncio.run(wr.agent_signaling_ws(socket, binding.agent_id, "vm", ""))
    assert socket.closed == (4409, "session_closed")
    assert socket.sent == []


def test_fallback_during_client_accept_prevents_start(monkeypatch):
    import asyncio
    hub = wr.WebRTCSignalingHub()
    binding = _worker_binding()
    hub.bind_session(binding)
    class FallbackSocket(_WorkerSocket):
        async def accept(self):
            self.accepted = True
            binding.rdp_active = True
    socket = FallbackSocket()
    monkeypatch.setattr(wr, "signaling_hub", hub)
    monkeypatch.setattr(wr, "_decode_ws_user", lambda token: types.SimpleNamespace(user_id=7, is_admin=False))
    asyncio.run(wr.client_signaling_ws(socket, binding.session_id, "test"))
    assert socket.closed == (4409, "session_closed_or_rdp_active")
    assert binding.client_ws is None
    assert binding.start_message == {}


def test_client_initial_send_failure_clears_binding(monkeypatch):
    import asyncio
    hub = wr.WebRTCSignalingHub()
    binding = _worker_binding()
    hub.bind_session(binding)
    class BrokenSocket(_WorkerSocket):
        async def send_text(self, message):
            raise wr.WebSocketDisconnect()
    monkeypatch.setattr(wr, "signaling_hub", hub)
    monkeypatch.setattr(wr, "_webrtc_config", lambda: {})
    monkeypatch.setattr(wr, "_decode_ws_user", lambda token: types.SimpleNamespace(user_id=7, is_admin=False))
    asyncio.run(wr.client_signaling_ws(BrokenSocket(), binding.session_id, "test"))
    assert binding.client_ws is None
    assert binding.start_message == {}


def test_client_cleanup_serializes_stop_before_replacement_start(monkeypatch):
    import asyncio
    hub = wr.WebRTCSignalingHub()
    binding = _worker_binding()
    hub.bind_session(binding)
    monkeypatch.setattr(wr, "signaling_hub", hub)
    monkeypatch.setattr(wr, "_webrtc_config", lambda: {})
    monkeypatch.setattr(wr, "_decode_ws_user", lambda token: types.SimpleNamespace(user_id=7, username="tester", is_admin=False))

    async def run():
        stop_entered = asyncio.Event()
        release_stop = asyncio.Event()
        replacement_ready = asyncio.Event()
        release_replacement = asyncio.Event()
        messages = []

        async def send(agent_id, message):
            if message["type"] == "stop_session" and not stop_entered.is_set():
                stop_entered.set()
                await release_stop.wait()
            messages.append(message["type"])
            return True

        class ReplacementSocket(_WorkerSocket):
            async def receive_text(self):
                replacement_ready.set()
                await release_replacement.wait()
                raise wr.WebSocketDisconnect()

        monkeypatch.setattr(hub, "send_to_agent", send)
        old_task = asyncio.create_task(wr.client_signaling_ws(_WorkerSocket(), binding.session_id, "test"))
        await asyncio.wait_for(stop_entered.wait(), 2)
        replacement = ReplacementSocket()
        new_task = asyncio.create_task(wr.client_signaling_ws(replacement, binding.session_id, "test"))
        await asyncio.sleep(0)
        assert messages == ["start_session"]
        release_stop.set()
        await asyncio.wait_for(replacement_ready.wait(), 2)
        assert messages == ["start_session", "stop_session", "start_session"]
        assert binding.client_ws is replacement
        release_replacement.set()
        await asyncio.wait_for(asyncio.gather(old_task, new_task), 2)
        assert binding.client_ws is None
        assert binding.start_message == {}
    asyncio.run(run())


def test_late_worker_does_not_replay_start_without_live_client(monkeypatch):
    import asyncio
    hub = wr.WebRTCSignalingHub()
    binding = _worker_binding()
    binding.start_message = {"type": "start_session", "session_id": binding.session_id}
    hub.bind_session(binding)
    socket = _WorkerSocket(_worker_token(binding), [
        {"type": "register", "session_scope": binding.session_id, "target_pid": 1234},
    ])
    monkeypatch.setattr(wr, "signaling_hub", hub)
    monkeypatch.setattr(wr, "_webrtc_config", lambda: {})
    asyncio.run(wr.agent_signaling_ws(socket, binding.agent_id, "vm", ""))
    assert [message["type"] for message in socket.sent] == ["heartbeat_ack"]


def test_replaced_worker_cannot_replay_or_overwrite_target_after_ack(monkeypatch):
    import asyncio
    import json
    hub = wr.WebRTCSignalingHub()
    binding = _worker_binding()
    binding.client_ws = _WorkerSocket()
    binding.start_message = {"type": "start_session", "session_id": binding.session_id}
    hub.bind_session(binding)
    monkeypatch.setattr(wr, "signaling_hub", hub)
    monkeypatch.setattr(wr, "_webrtc_config", lambda: {})

    async def run():
        ack_started = asyncio.Event()
        release_ack = asyncio.Event()

        class OldWorker(_WorkerSocket):
            async def send_text(self, message):
                await super().send_text(message)
                if json.loads(message)["type"] == "heartbeat_ack":
                    ack_started.set()
                    await release_ack.wait()

        old = OldWorker(_worker_token(binding), [
            {"type": "register", "session_scope": binding.session_id, "target_pid": 1111},
        ])
        task = asyncio.create_task(wr.agent_signaling_ws(old, binding.agent_id, "vm", ""))
        await asyncio.wait_for(ack_started.wait(), 2)
        replacement = _WorkerSocket()
        hub.register_agent(agent_id=binding.agent_id, hostname="", websocket=replacement)
        binding.target_pid = 2222
        release_ack.set()
        await asyncio.wait_for(task, 2)
        assert [message["type"] for message in old.sent] == ["heartbeat_ack"]
        assert old.closed == (4409, "agent_replaced")
        assert binding.target_pid == 2222
        assert hub.resolve_agent(stream_agent_id=binding.agent_id).websocket is replacement
    asyncio.run(run())
