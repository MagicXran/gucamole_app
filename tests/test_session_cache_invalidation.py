import asyncio
import json
import sys
import types
from contextlib import nullcontext
from datetime import timedelta

import httpx
import pytest
from fastapi import FastAPI

import backend.admin_pool_router as admin_pool_router
import backend.monitor as monitor
import backend.resource_pool_service as resource_pool_service
from backend.models import UserInfo
from backend.resource_pool_service import ResourcePoolService


class FakeSessionDB:
    def __init__(self, active_sessions_by_user=None):
        self.active_sessions_by_user = {
            user_id: set(session_ids)
            for user_id, session_ids in (active_sessions_by_user or {}).items()
        }

    def execute_query(self, query: str, params=None, fetch_one: bool = False):
        params = params or {}
        if "FROM active_session" in query and "status = 'active'" in query:
            user_id = params["uid"]
            exclude_sid = params.get("exclude_sid")
            candidates = {
                sid for sid in self.active_sessions_by_user.get(user_id, set())
                if sid != exclude_sid
            }
            row = {"exists": 1} if candidates else None
            if fetch_one:
                return row
            return [row] if row else []
        if fetch_one:
            return None
        return []


class FakeGuacService:
    def __init__(self):
        self.invalidated = []

    def invalidate_user_session(self, username: str):
        self.invalidated.append(username)


class FakeMonitorPoolService:
    def __init__(self, reclaimed_items):
        self.reclaimed_items = reclaimed_items

    def reclaim_stale_sessions(self):
        return list(self.reclaimed_items)

    def reclaim_idle_sessions(self):
        return list(self.reclaimed_items)

    def dispatch_ready_entries(self):
        return []


class FakeAdminPoolService:
    def __init__(self, result):
        self.result = result

    def reclaim_session(self, session_id: str):
        return dict(self.result)


class FakeResourcePoolReclaimDB:
    def __init__(self, *, stale_rows=None, idle_rows=None):
        self.stale_rows = list(stale_rows or [])
        self.idle_rows = list(idle_rows or [])
        self.marked = []
        self.fallback_stale_timeout_seconds = None
        self.fallback_idle_timeout_seconds = None

    def execute_query(self, query: str, params=None, fetch_one: bool = False):
        if "/* rps:list_stale_sessions */" in query:
            if "LEFT JOIN resource_pool" in query and "COALESCE(p.stale_timeout_seconds" in query:
                self.fallback_stale_timeout_seconds = params.get("fallback_stale_timeout_seconds")
                return list(self.stale_rows)
            return []
        if "/* rps:list_idle_sessions */" in query:
            if "LEFT JOIN resource_pool" in query and "COALESCE(p.idle_timeout_seconds" in query:
                self.fallback_idle_timeout_seconds = params.get("fallback_idle_timeout_seconds")
                return list(self.idle_rows)
            return []
        if fetch_one:
            return None
        return []

    def execute_update(self, query: str, params=None) -> int:
        params = params or {}
        if "/* rps:session_mark_reclaimed */" not in query:
            return 0
        session_id = str(params.get("session_id") or "")
        known_ids = {str(row["session_id"]) for row in (self.stale_rows + self.idle_rows)}
        if session_id not in known_ids:
            return 0
        self.marked.append(
            (session_id, str(params.get("reason")), str(params.get("target_status")))
        )
        return 1


class FakePrepareLaunchDB:
    def __init__(self, user_app_live_count: int = 0):
        self.user_app_live_count = user_app_live_count

    def execute_query(self, query: str, params=None, fetch_one: bool = False):
        if "/* rps:get_launch_target */" in query:
            row = {
                "requested_app_id": 1,
                "pool_id": 1,
                "pool_name": "记事本",
            }
            if fetch_one:
                return row
            return [row]
        if "/* rps:get_user_app_live_count */" in query:
            row = {"live_count": self.user_app_live_count}
            if fetch_one:
                return row
            return [row]
        if fetch_one:
            return None
        return []


class FakeStandaloneLaunchDB:
    def __init__(self, user_app_live_count: int = 0, active_count: int = 0):
        self.user_app_live_count = user_app_live_count
        self.active_count = active_count

    def execute_query(self, query: str, params=None, fetch_one: bool = False):
        if "/* rps:get_launch_target */" in query:
            row = {
                "requested_app_id": 9,
                "name": "独立实例",
                "pool_id": None,
                "member_max_concurrent": 2,
                "pool_name": "独立实例",
            }
            if fetch_one:
                return row
            return [row]
        if "/* rps:get_user_app_live_count */" in query:
            row = {"live_count": self.user_app_live_count}
            if fetch_one:
                return row
            return [row]
        if "/* rps:get_runtime_active_session_count */" in query:
            row = {"active_count": self.active_count}
            if fetch_one:
                return row
            return [row]
        if "/* rps:get_runtime_health */" in query:
            row = None
            if fetch_one:
                return row
            return []
        if fetch_one:
            return None
        return []


def _install_router_stub(monkeypatch, guac_service: FakeGuacService):
    module = types.ModuleType("backend.router")
    module.guac_service = guac_service
    monkeypatch.setitem(sys.modules, "backend.router", module)


def _build_admin_app() -> FastAPI:
    app = FastAPI()
    app.include_router(admin_pool_router.router)
    app.dependency_overrides[admin_pool_router.require_admin] = lambda: UserInfo(
        user_id=1,
        username="admin",
        display_name="管理员",
        is_admin=True,
    )
    return app


def _request(app: FastAPI, method: str, path: str) -> httpx.Response:
    async def _run() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.request(method, path)

    return asyncio.run(_run())


def test_cleanup_idle_sessions_skips_cache_invalidation_when_user_has_other_active_session(monkeypatch):
    guac = FakeGuacService()
    _install_router_stub(monkeypatch, guac)
    monkeypatch.setattr(
        monitor,
        "pool_service",
        FakeMonitorPoolService([
            {"session_id": "reclaimed-session", "user_id": 2},
        ]),
    )
    monkeypatch.setattr(
        monitor,
        "db",
        FakeSessionDB({2: {"reclaimed-session", "still-active"}}),
    )

    reclaimed_count = monitor.cleanup_idle_sessions()

    assert reclaimed_count == 1
    assert guac.invalidated == []


def test_cleanup_idle_sessions_invalidates_cache_when_reclaimed_session_is_last_active_one(monkeypatch):
    guac = FakeGuacService()
    _install_router_stub(monkeypatch, guac)
    monkeypatch.setattr(
        monitor,
        "pool_service",
        FakeMonitorPoolService([
            {"session_id": "reclaimed-session", "user_id": 2},
        ]),
    )
    monkeypatch.setattr(
        monitor,
        "db",
        FakeSessionDB({2: {"reclaimed-session"}}),
    )

    reclaimed_count = monitor.cleanup_idle_sessions()

    assert reclaimed_count == 1
    assert guac.invalidated == ["portal_u2"]


def test_cleanup_stale_sessions_skips_cache_invalidation_when_user_has_other_active_session(monkeypatch):
    guac = FakeGuacService()
    _install_router_stub(monkeypatch, guac)
    monkeypatch.setattr(
        monitor,
        "pool_service",
        FakeMonitorPoolService([
            {"session_id": "reclaimed-session", "user_id": 2},
        ]),
    )
    monkeypatch.setattr(
        monitor,
        "db",
        FakeSessionDB({2: {"reclaimed-session", "still-active"}}),
    )

    reclaimed_count = asyncio.run(monitor.cleanup_stale_sessions())

    assert reclaimed_count == 1
    assert guac.invalidated == []


class MediaSocket:
    def __init__(self):
        self.sent = []
        self.closed = []

    async def send_text(self, message):
        self.sent.append(json.loads(message))

    async def close(self, code, reason):
        self.closed.append((code, reason))


@pytest.fixture
def media_pool(monkeypatch):
    wr = pytest.importorskip("backend.webrtc_router")
    hub = wr.WebRTCSignalingHub()
    monkeypatch.setattr(wr, "signaling_hub", hub)
    guac = FakeGuacService()
    _install_router_stub(monkeypatch, guac)
    pool = FakeMonitorPoolService([])
    monkeypatch.setattr(monitor, "pool_service", pool)
    monkeypatch.setattr(monitor, "db", FakeSessionDB({2: {"other"}}))

    def bind(sid, agent_id):
        binding = wr.StreamSessionBinding(
            session_id=sid, user_id=2, app_id=7, tier="CPU_WARP_SOFT", agent_id=agent_id,
            app_launch={"remoteapp_sidecar": agent_id.startswith("session_")},
            start_message={"type": "start_session"}, client_ws=MediaSocket(),
        )
        hub.bind_session(binding)
        if not hub.resolve_agent(stream_agent_id=agent_id):
            hub.register_agent(agent_id, "", MediaSocket())
        return binding

    return hub, pool, guac, bind


@pytest.mark.parametrize("agent_id", ["session_stale", "shared"])
def test_stale_release_stops_only_its_media_and_keeps_other_tabs(media_pool, agent_id):
    hub, pool, guac, bind = media_pool
    stale = bind("stale", agent_id)
    other = bind("other", "shared")
    agent = hub.resolve_agent(stream_agent_id=agent_id).websocket
    client = stale.client_ws
    pool.reclaimed_items = [{"session_id": "stale", "user_id": 2}]

    assert asyncio.run(monitor.cleanup_stale_sessions()) == 1
    assert hub.get_session("stale") is None
    assert stale.client_ws is None and not stale.start_message
    assert agent.sent == [{"type": "stop_session", "session_id": "stale"}]
    assert client.closed == [(4409, "session_closed")]
    assert agent.closed == ([(4409, "session_closed")] if agent_id == "session_stale" else [])
    if agent_id == "session_stale":
        assert hub.resolve_agent(stream_agent_id=agent_id) is None
    assert hub.get_session("other") is other and not other.client_ws.closed
    assert hub.resolve_agent(stream_agent_id="shared") and not guac.invalidated


def test_terminal_release_serializes_with_start_and_duplicate_beacon(media_pool, monkeypatch):
    hub, pool, _, bind = media_pool
    binding = bind("stale", "shared")
    agent = hub.resolve_agent(stream_agent_id="shared").websocket
    pool.reclaimed_items = [{"session_id": "stale", "user_id": 2}]
    monkeypatch.setattr(monitor.db, "execute_update", lambda *args: 0, raising=False)

    async def run():
        async with binding.media_lock:
            cleanup = asyncio.create_task(monitor.cleanup_stale_sessions())
            for _ in range(10):
                await asyncio.sleep(0)
                if hub.get_session("stale") is None:
                    break
            assert hub.get_session("stale") is None
            await monitor.session_end(monitor.SessionEndRequest(session_id="stale"))
            assert not agent.sent
            await hub.send_to_agent("shared", {"type": "start_session", "session_id": "stale"})
        await asyncio.wait_for(cleanup, 2)
        assert [m["type"] for m in agent.sent] == ["start_session", "stop_session"]
    asyncio.run(run())


def test_stuck_agent_does_not_hold_browser_or_another_session(media_pool, monkeypatch, caplog):
    hub, pool, _, bind = media_pool
    slow = bind("slow", "session_slow")
    client = slow.client_ws
    bind("fast", "shared")
    agent = hub.resolve_agent(stream_agent_id="session_slow").websocket
    pool.reclaimed_items = [{"session_id": sid, "user_id": 2} for sid in ("slow", "fast")]
    monkeypatch.setattr(monitor, "MEDIA_CLEANUP_TIMEOUT", 0.1)
    observed = []

    async def stall(message):
        try:
            await asyncio.Event().wait()
        finally:
            observed.append((bool(client.closed), hub.get_session("fast") is None))

    agent.send_text = stall
    assert asyncio.run(monitor.cleanup_stale_sessions()) == 2
    assert observed == [(True, True)]
    assert "停流超时" in caplog.text
    assert agent.closed == [(4409, "session_closed")]
    assert hub.resolve_agent(stream_agent_id="shared").websocket.sent == [
        {"type": "stop_session", "session_id": "fast"}
    ]


def test_explicit_exit_closes_media_once_but_pending_idle_is_not_terminal(media_pool, monkeypatch):
    hub, pool, _, bind = media_pool
    binding = bind("idle", "session_idle")
    pool.reclaimed_items = [{"session_id": "idle", "user_id": 2}]
    agent = hub.resolve_agent(stream_agent_id="session_idle").websocket
    results = iter([1, 0])
    monkeypatch.setattr(monitor.db, "execute_update", lambda *args: next(results), raising=False)
    assert monitor.cleanup_idle_sessions() == 1
    assert hub.get_session("idle") is binding and not agent.sent
    for _ in range(2):
        assert asyncio.run(monitor.session_end(monitor.SessionEndRequest(session_id="idle"))) == {"ok": True}
    assert agent.sent == [{"type": "stop_session", "session_id": "idle"}]
    assert agent.closed == [(4409, "session_closed")]
    assert hub.get_session("idle") is None


def test_admin_reclaim_skips_cache_invalidation_when_user_has_other_active_session(monkeypatch):
    guac = FakeGuacService()
    _install_router_stub(monkeypatch, guac)
    monkeypatch.setattr(
        admin_pool_router,
        "pool_service",
        FakeAdminPoolService({
            "session_id": "reclaimed-session",
            "status": "reclaim_pending",
            "user_id": 2,
        }),
    )
    monkeypatch.setattr(
        admin_pool_router,
        "db",
        FakeSessionDB({2: {"reclaimed-session", "still-active"}}),
    )
    monkeypatch.setattr(admin_pool_router, "log_action", lambda *args, **kwargs: None)
    app = _build_admin_app()

    response = _request(app, "POST", "/api/admin/pools/sessions/reclaimed-session/reclaim")

    assert response.status_code == 200
    assert guac.invalidated == []


def test_reclaim_stale_sessions_handles_orphan_rows_with_null_pool_id():
    db = FakeResourcePoolReclaimDB(
        stale_rows=[
            {"session_id": "stale-null-pool", "user_id": 9, "pool_id": None},
        ]
    )
    service = ResourcePoolService(db=db)

    reclaimed = service.reclaim_stale_sessions()

    assert reclaimed == [{"session_id": "stale-null-pool", "user_id": 9}]
    assert db.marked == [("stale-null-pool", "stale", "reclaimed")]
    assert db.fallback_stale_timeout_seconds == ResourcePoolService.DEFAULT_STALE_TIMEOUT_SECONDS


def test_reclaim_idle_sessions_handles_orphan_rows_with_null_pool_id():
    db = FakeResourcePoolReclaimDB(
        idle_rows=[
            {"session_id": "idle-null-pool", "user_id": 11, "pool_id": None},
        ]
    )
    service = ResourcePoolService(db=db)

    reclaimed = service.reclaim_idle_sessions()

    assert reclaimed == [{"session_id": "idle-null-pool", "user_id": 11}]
    assert db.marked == [("idle-null-pool", "idle", "reclaim_pending")]
    assert db.fallback_idle_timeout_seconds == ResourcePoolService.DEFAULT_ORPHAN_IDLE_TIMEOUT_SECONDS


def test_default_orphan_timeouts_follow_monitor_session_timeout_config():
    assert ResourcePoolService.DEFAULT_STALE_TIMEOUT_SECONDS == monitor.SESSION_TIMEOUT_SECONDS
    assert ResourcePoolService.DEFAULT_ORPHAN_IDLE_TIMEOUT_SECONDS == monitor.SESSION_TIMEOUT_SECONDS


def test_prepare_launch_allows_second_session_in_same_pool_when_capacity_remains(monkeypatch):
    service = ResourcePoolService(db=FakePrepareLaunchDB())

    monkeypatch.setattr(service, "_pool_lock", lambda pool_id: nullcontext())
    monkeypatch.setattr(service, "expire_ready_entries", lambda **kwargs: [])
    monkeypatch.setattr(
        resource_pool_service,
        "CONFIG",
        {"launch_policy": {"same_user_same_app_limit": 0}},
    )
    monkeypatch.setattr(
        service,
        "get_live_user_pool_state",
        lambda **kwargs: {"state_kind": "session", "id": "session-1", "status": "active"},
    )
    monkeypatch.setattr(
        service,
        "pick_launchable_member",
        lambda **kwargs: {"id": 1, "pool_id": 1, "member_max_concurrent": 3, "active_count": 1},
    )
    monkeypatch.setattr(service, "_count_pool_live_queue_entries", lambda pool_id: 0)
    monkeypatch.setattr(service, "_pool_has_capacity", lambda pool_id: True)
    monkeypatch.setattr(service, "_create_launch_reservation", lambda **kwargs: 77)

    decision = service.prepare_launch(user_id=2, requested_app_id=1)

    assert decision == {
        "status": "started",
        "pool_id": 1,
        "session_pool_id": 1,
        "member_app_id": 1,
        "requested_app_name": "记事本",
        "connection_name": "app_1",
        "queue_id": 77,
    }


def test_prepare_launch_blocks_same_user_same_app_when_config_limit_reached(monkeypatch):
    service = ResourcePoolService(db=FakePrepareLaunchDB(user_app_live_count=1))

    monkeypatch.setattr(service, "_pool_lock", lambda pool_id: nullcontext())
    monkeypatch.setattr(service, "expire_ready_entries", lambda **kwargs: [])
    monkeypatch.setattr(
        resource_pool_service,
        "CONFIG",
        {"launch_policy": {"same_user_same_app_limit": 1}},
    )
    monkeypatch.setattr(service, "get_live_user_pool_state", lambda **kwargs: None)
    monkeypatch.setattr(
        service,
        "pick_launchable_member",
        lambda **kwargs: {"id": 1, "pool_id": 1, "member_max_concurrent": 3, "active_count": 1},
    )
    monkeypatch.setattr(service, "_count_pool_live_queue_entries", lambda pool_id: 0)
    monkeypatch.setattr(service, "_pool_has_capacity", lambda pool_id: True)

    with pytest.raises(ValueError, match="同一用户最多同时打开 1 个“记事本”实例"):
        service.prepare_launch(user_id=2, requested_app_id=1)


def test_prepare_launch_allows_standalone_runtime_without_pool(monkeypatch):
    service = ResourcePoolService(db=FakeStandaloneLaunchDB())

    monkeypatch.setattr(service, "_runtime_lock", lambda runtime_id: nullcontext())
    monkeypatch.setattr(
        resource_pool_service,
        "CONFIG",
        {"launch_policy": {"same_user_same_app_limit": 0}},
    )

    decision = service.prepare_launch(user_id=2, requested_app_id=9)

    assert decision == {
        "status": "started",
        "pool_id": None,
        "session_pool_id": None,
        "member_app_id": 9,
        "requested_app_name": "独立实例",
        "connection_name": "app_9",
        "queue_id": None,
    }


def test_prepare_launch_blocks_standalone_runtime_during_cooldown(monkeypatch):
    service = ResourcePoolService(db=FakeStandaloneLaunchDB())

    monkeypatch.setattr(service, "_runtime_lock", lambda runtime_id: nullcontext())
    monkeypatch.setattr(
        service,
        "runtime_is_launchable",
        lambda runtime_id: (
            False,
            {
                "status": "cooldown",
                "cooldown_until": service._now() + timedelta(seconds=60),
            },
        ),
    )

    with pytest.raises(ValueError, match="冷却中"):
        service.prepare_launch(user_id=2, requested_app_id=9)
