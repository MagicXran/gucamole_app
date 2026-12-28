import importlib
import sys
import types
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request


def _make_request(client_host: str, headers: dict[str, str] | None = None, state: dict | None = None):
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": raw_headers,
        "client": (client_host, 12345),
        "app": SimpleNamespace(state=SimpleNamespace(**(state or {}))),
    }
    return Request(scope)


def test_request_utils_trusted_proxy_and_fail_closed():
    from backend.request_utils import get_client_ip, is_trusted_proxy

    assert is_trusted_proxy("172.19.0.3", ("127.0.0.1", "172.16.0.0/12")) is True
    assert is_trusted_proxy("203.0.113.5", ("127.0.0.1", "172.16.0.0/12")) is False

    # Trusted proxy + X-Forwarded-For chain -> pick rightmost untrusted IP
    req = _make_request(
        "172.19.0.3",
        {"x-forwarded-for": "198.51.100.9, 10.0.9.50, 172.19.0.3"},
        {"trust_proxy_headers": True, "forwarded_allow_ips": ("127.0.0.1", "172.16.0.0/12")},
    )
    assert get_client_ip(req) == "10.0.9.50"

    # Untrusted direct client spoofing X-Forwarded-For -> ignored
    spoof = _make_request(
        "203.0.113.7",
        {"x-forwarded-for": "10.0.0.1"},
        {"trust_proxy_headers": True, "forwarded_allow_ips": ("127.0.0.1", "172.16.0.0/12")},
    )
    assert get_client_ip(spoof) == "203.0.113.7"

    # Malformed X-Forwarded-For -> fail closed to direct proxy IP
    bad = _make_request(
        "172.19.0.3",
        {"x-forwarded-for": "not-an-ip, 10.0.9.50"},
        {"trust_proxy_headers": True, "forwarded_allow_ips": ("172.16.0.0/12",)},
    )
    assert get_client_ip(bad) == "172.19.0.3"

    # Single intranet user IP behind Docker Nginx must NOT be mistaken for a trusted proxy
    intranet = _make_request(
        "172.19.0.5",
        {"x-forwarded-for": "10.0.9.200"},
        {"trust_proxy_headers": True, "forwarded_allow_ips": ("127.0.0.1", "::1", "172.16.0.0/12")},
    )
    assert get_client_ip(intranet) == "10.0.9.200"


def test_request_utils_trust_disabled_and_x_real_ip():
    from backend.request_utils import get_client_ip

    disabled = _make_request(
        "172.19.0.3",
        {"x-real-ip": "10.0.9.88"},
        {"trust_proxy_headers": False, "forwarded_allow_ips": ("172.16.0.0/12",)},
    )
    assert get_client_ip(disabled) == "172.19.0.3"

    real_ip = _make_request(
        "172.19.0.3",
        {"x-real-ip": "10.0.9.88"},
        {"trust_proxy_headers": True, "forwarded_allow_ips": ("172.16.0.0/12",)},
    )
    assert get_client_ip(real_ip) == "10.0.9.88"


def test_auth_version_invalidation_and_noop_update(monkeypatch):
    fake_db_mod = types.ModuleType("backend.database")
    state = {
        "user": {
            "id": 7,
            "username": "alice",
            "display_name": "Alice",
            "department": "R&D",
            "is_admin": 0,
            "is_active": 1,
            "auth_version": 2,
        }
    }

    class FakeDB:
        def execute_query(self, query, params=None, fetch_one=False):
            if "FROM portal_user" in query:
                return dict(state["user"])
            return []

        def execute_update(self, query, params=None, conn=None):
            if "auth_version = auth_version + 1" in query:
                state["user"]["auth_version"] += 1
            if "is_admin = %(is_admin)s" in query:
                state["user"]["is_admin"] = params["is_admin"]
            if "is_active = %(is_active)s" in query:
                state["user"]["is_active"] = params["is_active"]
            return 1

    fake_db_mod.db = FakeDB()
    fake_db_mod.CONFIG = {
        "auth": {"jwt_secret": "test-secret-key-for-auth-version-32b", "token_expire_minutes": 60},
        "api": {"trust_proxy_headers": False, "forwarded_allow_ips": []},
    }
    monkeypatch.setitem(sys.modules, "backend.database", fake_db_mod)
    sys.modules.pop("backend.auth", None)
    auth_mod = importlib.import_module("backend.auth")

    token = auth_mod._create_token(7, "alice", "Alice", False, auth_version=2)
    creds = SimpleNamespace(credentials=token)
    user = auth_mod.get_current_user(creds)
    assert user.user_id == 7
    assert user.is_admin is False

    # Stale token rejected after auth_version bump
    state["user"]["auth_version"] = 3
    with pytest.raises(HTTPException) as exc:
        auth_mod.get_current_user(creds)
    assert exc.value.status_code == 401

    # Disabled user rejected even when auth_version matches
    state["user"]["auth_version"] = 2
    state["user"]["is_active"] = 0
    with pytest.raises(HTTPException) as exc:
        auth_mod.get_current_user(creds)
    assert exc.value.status_code == 401


def test_config_loader_proxy_env_overrides(monkeypatch):
    from backend.config_loader import load_config

    monkeypatch.setenv("PORTAL_TRUST_PROXY_HEADERS", "true")
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "127.0.0.1, 172.16.0.0/12")
    monkeypatch.setenv("PORTAL_ORPHAN_IDLE_TIMEOUT_SECONDS", "0")
    cfg = load_config()
    assert cfg["api"]["trust_proxy_headers"] is True
    assert cfg["api"]["forwarded_allow_ips"] == ["127.0.0.1", "172.16.0.0/12"]
    assert cfg["monitor"]["orphan_idle_timeout_seconds"] == 0


def test_guacamole_service_reuses_http_client(monkeypatch):
    import asyncio
    import httpx

    sys.modules.pop("backend.guacamole_service", None)
    from backend.guacamole_service import GuacamoleService

    created = []
    real_async_client = httpx.AsyncClient

    class CountingClient(real_async_client):
        def __init__(self, *args, **kwargs):
            created.append(1)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", CountingClient)

    class NullDB:
        def execute_query(self, *a, **k):
            return None

        def execute_update(self, *a, **k):
            return 1

    async def run():
        svc = GuacamoleService(
            secret_key_hex="00112233445566778899aabbccddeeff",
            internal_url="http://guac-web:8080/guacamole",
            external_url="http://portal/guacamole",
            expire_minutes=60,
            db=NullDB(),
        )
        c1 = svc._get_http_client()
        c2 = svc._get_http_client()
        assert c1 is c2
        assert len(created) == 1
        await svc.aclose()
        assert c1.is_closed

    asyncio.run(run())


def test_identity_bootstrap_rejects_stale_auth_version(monkeypatch):
    import jwt

    fake_db_mod = types.ModuleType("backend.database")
    state = {
        "user": {
            "id": 9,
            "username": "bob",
            "display_name": "Bob",
            "is_admin": 1,
            "is_active": 1,
            "auth_version": 1,
        }
    }

    class FakeDB:
        def execute_query(self, query, params=None, fetch_one=False):
            return dict(state["user"])

    fake_db_mod.db = FakeDB()
    fake_db_mod.CONFIG = {
        "auth": {
            "mode": "local",
            "jwt_secret": "test-secret-key-for-bootstrap-32b",
            "token_expire_minutes": 60,
        },
        "api": {"trust_proxy_headers": False, "forwarded_allow_ips": []},
    }
    monkeypatch.setitem(sys.modules, "backend.database", fake_db_mod)
    sys.modules.pop("backend.auth", None)
    sys.modules.pop("backend.identity_access", None)
    id_mod = importlib.import_module("backend.identity_access")

    # Legacy token without auth_version claim -> must be treated as unauthenticated
    legacy_token = jwt.encode(
        {"user_id": 9, "username": "bob", "is_admin": True},
        fake_db_mod.CONFIG["auth"]["jwt_secret"],
        algorithm="HS256",
    )
    req_legacy = _make_request("127.0.0.1", {"authorization": f"Bearer {legacy_token}"})
    assert id_mod.resolve_session_context(req_legacy)["authenticated"] is False

    # Matching auth_version -> authenticated
    fresh_token = jwt.encode(
        {"user_id": 9, "username": "bob", "is_admin": True, "auth_version": 1},
        fake_db_mod.CONFIG["auth"]["jwt_secret"],
        algorithm="HS256",
    )
    req_fresh = _make_request("127.0.0.1", {"authorization": f"Bearer {fresh_token}"})
    assert id_mod.resolve_session_context(req_fresh)["authenticated"] is True

    # Bumped auth_version -> rejected
    state["user"]["auth_version"] = 2
    assert id_mod.resolve_session_context(req_fresh)["authenticated"] is False
