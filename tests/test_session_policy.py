import asyncio

import httpx
import pytest
from fastapi import FastAPI

import backend.admin_pool_router as admin_pool_router
import backend.monitor as monitor
from backend.config_loader import load_config
from backend.models import UserInfo
from backend.resource_pool_service import ResourcePoolService


class FakeSettingDB:
    def __init__(self, initial=None, fail_read=False):
        self.settings = dict(initial or {})
        self.fail_read = fail_read
        self.queries = []
        self.updated_pool_payload = None

    def execute_query(self, query: str, params=None, fetch_one: bool = False):
        self.queries.append((query, dict(params or {})))
        if "FROM portal_runtime_setting" in query:
            if self.fail_read:
                raise RuntimeError("Table portal_runtime_setting doesn't exist")
            rows = [
                {
                    "setting_key": key,
                    "setting_value": str(meta["value"]),
                    "updated_by": meta.get("updated_by"),
                    "updated_at": meta.get("updated_at"),
                }
                for key, meta in self.settings.items()
            ]
            return rows[0] if (fetch_one and rows) else (None if fetch_one else rows)
        if "SELECT id, name, icon FROM remote_app" in query:
            return [{"id": 7, "name": "freecad", "icon": "desktop"}]
        if "GROUP BY app_id" in query:
            return [{"app_id": 7, "cnt": 1}]
        if "COUNT(DISTINCT user_id)" in query:
            return {"cnt": 1}
        if "SELECT s.session_id" in query:
            return [
                {
                    "session_id": "sid-1",
                    "user_id": 1,
                    "username": "admin",
                    "display_name": "管理员",
                    "app_name": "freecad",
                    "started_at": "2026-12-31 15:15:00",
                    "last_heartbeat": "2026-12-31 15:15:00",
                    "status": "active",
                    "duration_seconds": 36000,
                }
            ]
        return None if fetch_one else []

    def execute_update(self, query: str, params=None) -> int:
        self.queries.append((query, dict(params or {})))
        if "INSERT INTO portal_runtime_setting" in query:
            self.settings[params["setting_key"]] = {
                "value": params["setting_value"],
                "updated_by": params["updated_by"],
                "updated_at": "2026-12-31 18:45:00",
            }
            return 1
        return 0


def _request(app: FastAPI, method: str, path: str, payload=None) -> httpx.Response:
    async def _run() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            kwargs = {"json": payload} if payload is not None else {}
            return await client.request(method, path, **kwargs)

    return asyncio.run(_run())


def test_config_loader_defaults_orphan_timeouts_to_zero(monkeypatch):
    monkeypatch.delenv("PORTAL_ORPHAN_IDLE_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("PORTAL_ORPHAN_STALE_TIMEOUT_SECONDS", raising=False)

    cfg = load_config()

    assert cfg["monitor"]["orphan_idle_timeout_seconds"] == 0
    assert cfg["monitor"]["orphan_stale_timeout_seconds"] == 0


def test_config_loader_supports_orphan_stale_env_override(monkeypatch):
    monkeypatch.setenv("PORTAL_ORPHAN_IDLE_TIMEOUT_SECONDS", "7200")
    monkeypatch.setenv("PORTAL_ORPHAN_STALE_TIMEOUT_SECONDS", "600")

    cfg = load_config()

    assert cfg["monitor"]["orphan_idle_timeout_seconds"] == 7200
    assert cfg["monitor"]["orphan_stale_timeout_seconds"] == 600


def test_session_policy_read_update_and_validation():
    fake_db = FakeSettingDB()
    service = ResourcePoolService(db=fake_db)

    default_policy = service.get_session_policy()
    assert default_policy["orphan_idle_timeout_seconds"] == 0
    assert default_policy["orphan_stale_timeout_seconds"] == 0

    saved = service.update_session_policy(
        orphan_idle_timeout_seconds=7200,
        orphan_stale_timeout_seconds=600,
        updated_by="admin",
    )
    assert saved["orphan_idle_timeout_seconds"] == 7200
    assert saved["orphan_stale_timeout_seconds"] == 600
    assert saved["updated_by"] == "admin"

    with pytest.raises(ValueError):
        service.update_session_policy(
            orphan_idle_timeout_seconds=30,
            orphan_stale_timeout_seconds=0,
            updated_by="admin",
        )
    with pytest.raises(ValueError):
        service.update_session_policy(
            orphan_idle_timeout_seconds=0,
            orphan_stale_timeout_seconds=2592001,
            updated_by="admin",
        )
    with pytest.raises(ValueError):
        service.update_session_policy(
            orphan_idle_timeout_seconds=-1,
            orphan_stale_timeout_seconds=0,
            updated_by="admin",
        )


def test_session_policy_falls_back_when_setting_table_missing():
    fake_db = FakeSettingDB(fail_read=True)
    service = ResourcePoolService(db=fake_db)

    policy = service.get_session_policy()
    assert policy["orphan_idle_timeout_seconds"] == 0
    assert policy["orphan_stale_timeout_seconds"] == 0


def test_reclaim_queries_pass_dynamic_policy_values():
    fake_db = FakeSettingDB(
        initial={
            "orphan_idle_timeout_seconds": {"value": "14400", "updated_by": "admin"},
            "orphan_stale_timeout_seconds": {"value": "0", "updated_by": "admin"},
        }
    )
    service = ResourcePoolService(db=fake_db)

    assert service.reclaim_idle_sessions() == []
    assert service.reclaim_stale_sessions() == []

    idle_query, idle_params = [q for q in fake_db.queries if "rps:list_idle_sessions" in q[0]][0]
    stale_query, stale_params = [q for q in fake_db.queries if "rps:list_stale_sessions" in q[0]][0]
    assert idle_params["fallback_idle_timeout_seconds"] == 14400
    assert stale_params["fallback_stale_timeout_seconds"] == 0
    assert "%(fallback_idle_timeout_seconds)s > 0" in idle_query
    assert "%(fallback_stale_timeout_seconds)s > 0" in stale_query


def test_admin_session_policy_endpoints_and_audit(monkeypatch):
    fake_db = FakeSettingDB()
    fake_service = ResourcePoolService(db=fake_db)
    audit_calls = []

    monkeypatch.setattr(admin_pool_router, "pool_service", fake_service)
    monkeypatch.setattr(admin_pool_router, "log_action", lambda *args, **kwargs: audit_calls.append((args, kwargs)))

    app = FastAPI()
    app.include_router(admin_pool_router.router)
    app.dependency_overrides[admin_pool_router.require_admin] = lambda: UserInfo(
        user_id=1, username="admin", display_name="管理员", is_admin=True
    )

    get_resp = _request(app, "GET", "/api/admin/pools/session-policy")
    assert get_resp.status_code == 200
    assert get_resp.json()["orphan_idle_timeout_seconds"] == 0

    bad_resp = _request(
        app,
        "PUT",
        "/api/admin/pools/session-policy",
        {"orphan_idle_timeout_seconds": 15, "orphan_stale_timeout_seconds": 0},
    )
    assert bad_resp.status_code == 400

    put_resp = _request(
        app,
        "PUT",
        "/api/admin/pools/session-policy",
        {"orphan_idle_timeout_seconds": 7200, "orphan_stale_timeout_seconds": 0},
    )
    assert put_resp.status_code == 200
    assert put_resp.json()["orphan_idle_timeout_seconds"] == 7200
    assert put_resp.json()["orphan_stale_timeout_seconds"] == 0
    assert audit_calls[0][0][2] == "admin_update_session_policy"


def test_admin_update_pool_preserves_explicit_null_idle_timeout(monkeypatch):
    captured = {}

    class StubPoolService:
        def update_pool(self, *, pool_id: int, payload: dict):
            captured["pool_id"] = pool_id
            captured["payload"] = payload
            return {
                "id": pool_id,
                "name": "求解池",
                "icon": "desktop",
                "max_concurrent": 1,
                "auto_dispatch_enabled": True,
                "dispatch_grace_seconds": 120,
                "stale_timeout_seconds": 120,
                "idle_timeout_seconds": payload.get("idle_timeout_seconds"),
                "is_active": True,
                "active_count": 0,
                "queued_count": 0,
            }

    monkeypatch.setattr(admin_pool_router, "pool_service", StubPoolService())
    monkeypatch.setattr(admin_pool_router, "log_action", lambda *args, **kwargs: None)

    app = FastAPI()
    app.include_router(admin_pool_router.router)
    app.dependency_overrides[admin_pool_router.require_admin] = lambda: UserInfo(
        user_id=1, username="admin", display_name="管理员", is_admin=True
    )

    resp = _request(app, "PUT", "/api/admin/pools/9", {"idle_timeout_seconds": None})
    assert resp.status_code == 200
    assert "idle_timeout_seconds" in captured["payload"]
    assert captured["payload"]["idle_timeout_seconds"] is None


def test_admin_monitor_uses_dynamic_zero_stale_timeout(monkeypatch):
    fake_db = FakeSettingDB(
        initial={"orphan_stale_timeout_seconds": {"value": "0", "updated_by": "admin"}}
    )
    monkeypatch.setattr(monitor, "db", fake_db)

    app = FastAPI()
    app.include_router(monitor.admin_monitor_router)
    app.dependency_overrides[monitor.require_admin] = lambda: UserInfo(
        user_id=1, username="admin", display_name="管理员", is_admin=True
    )

    overview_resp = _request(app, "GET", "/api/admin/monitor/overview")
    sessions_resp = _request(app, "GET", "/api/admin/monitor/sessions")
    assert overview_resp.status_code == 200
    assert sessions_resp.status_code == 200
    assert overview_resp.json()["total_sessions"] == 1
    assert len(sessions_resp.json()["sessions"]) == 1

    count_query, count_params = [q for q in fake_db.queries if "GROUP BY app_id" in q[0]][0]
    assert "COALESCE(p.stale_timeout_seconds, %(timeout)s) <= 0" in count_query
    assert count_params["timeout"] == 0
