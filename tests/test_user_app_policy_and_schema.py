import asyncio
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

import backend.admin_app_policy_router as admin_app_policy_router
from backend.models import UserInfo
from backend.user_app_policy_service import UserAppPolicyService
from scripts.verify_portal_schema import REQUIRED_COLUMNS, REQUIRED_TABLES


class FakePolicyDB:
    def __init__(self, initial=None, fail_read=False):
        self.rows = dict(initial or {})
        self.fail_read = fail_read

    def execute_query(self, query: str, params=None, fetch_one: bool = False):
        if "FROM portal_runtime_setting" not in query:
            return None if fetch_one else []
        if self.fail_read:
            raise RuntimeError("table missing")
        return [
            {
                "setting_key": k,
                "setting_value": v["value"],
                "updated_by": v.get("updated_by"),
                "updated_at": v.get("updated_at"),
            }
            for k, v in self.rows.items()
        ]

    def execute_update(self, query: str, params=None) -> int:
        if "INSERT INTO portal_runtime_setting" in query:
            self.rows[params["setting_key"]] = {
                "value": params["setting_value"],
                "updated_by": params["updated_by"],
                "updated_at": "2027-01-01 10:30:00",
            }
            return 1
        return 0


def _request(app: FastAPI, method: str, path: str, payload=None) -> httpx.Response:
    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.request(method, path, json=payload)

    return asyncio.run(_run())


def test_user_app_policy_defaults_update_and_validation():
    service = UserAppPolicyService(db=FakePolicyDB())

    defaults = service.get_policies()
    assert defaults["disallow_duplicate_name"] is True
    assert defaults["duplicate_name_scope"] == "global"
    assert defaults["disallow_duplicate_artifact"] is True
    assert defaults["version_coexistence_mode"] == "single_replace"
    assert defaults["auto_purge_superseded_packages"] is True
    assert defaults["private_h5_auto_publish"] is False

    updated = service.update_policies(
        {
            "disallow_duplicate_name": True,
            "duplicate_name_scope": "category",
            "disallow_duplicate_artifact": False,
            "version_coexistence_mode": "strict_overwrite",
            "auto_purge_superseded_packages": False,
            "private_h5_auto_publish": True,
        },
        updated_by="admin",
    )
    assert updated["duplicate_name_scope"] == "category"
    assert updated["disallow_duplicate_artifact"] is False
    assert updated["version_coexistence_mode"] == "strict_overwrite"
    assert updated["auto_purge_superseded_packages"] is False
    assert updated["private_h5_auto_publish"] is True
    assert updated["updated_by"] == "admin"

    with pytest.raises(ValueError):
        service.validate_policy_payload({"duplicate_name_scope": "invalid"})
    with pytest.raises(ValueError):
        service.validate_policy_payload({"duplicate_name_scope": "global", "version_coexistence_mode": "bad"})


def test_user_app_policy_fallback_when_setting_table_unavailable():
    service = UserAppPolicyService(db=FakePolicyDB(fail_read=True))
    result = service.get_policies()
    assert result["disallow_duplicate_name"] is True
    assert result["version_coexistence_mode"] == "single_replace"
    assert result["private_h5_auto_publish"] is False


def test_admin_app_policy_router_crud_and_audit(monkeypatch):
    fake_db = FakePolicyDB()
    fake_service = UserAppPolicyService(db=fake_db)
    audits = []

    monkeypatch.setattr(admin_app_policy_router, "policy_service", fake_service)
    monkeypatch.setattr(admin_app_policy_router, "log_action", lambda *args, **kwargs: audits.append((args, kwargs)))

    app = FastAPI()
    app.include_router(admin_app_policy_router.router)
    app.dependency_overrides[admin_app_policy_router.require_admin] = lambda: UserInfo(
        user_id=1, username="admin", display_name="管理员", is_admin=True
    )

    resp = _request(app, "GET", "/api/admin/app-policies")
    assert resp.status_code == 200
    assert resp.json()["version_coexistence_mode"] == "single_replace"

    put_resp = _request(
        app,
        "PUT",
        "/api/admin/app-policies",
        {
            "disallow_duplicate_name": True,
            "duplicate_name_scope": "category",
            "disallow_duplicate_artifact": True,
            "version_coexistence_mode": "multi_active",
            "auto_purge_superseded_packages": False,
            "private_h5_auto_publish": False,
        },
    )
    assert put_resp.status_code == 200
    assert put_resp.json()["version_coexistence_mode"] == "multi_active"
    assert audits and audits[0][0][2] == "admin_update_user_app_policies"


def test_migration_sql_and_schema_verifier_cover_new_objects():
    sql = Path("database/migrate_user_app_catalog_and_sdk.sql").read_text(encoding="utf-8")
    raw = Path("database/migrate_user_app_catalog_and_sdk.sql").read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")

    for table in ("catalog_app_version", "app_sdk_credential", "app_launch_code"):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql
        assert table in REQUIRED_TABLES
        assert table in REQUIRED_COLUMNS

    assert "progress_percent" in REQUIRED_COLUMNS["platform_task"]
    assert "stage_label" in REQUIRED_COLUMNS["platform_task"]
    assert "change_tags_json" in REQUIRED_COLUMNS["sdk_version"]
    assert "is_current_platform" in REQUIRED_COLUMNS["sdk_version"]
    assert "app_version_coexistence_mode" in sql
    assert "app_disallow_duplicate_name" in sql
