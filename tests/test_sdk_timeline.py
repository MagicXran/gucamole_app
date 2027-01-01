import asyncio
import json

import httpx
import pytest
from fastapi import FastAPI

import backend.admin_sdk_router as admin_sdk_router
import backend.sdk_center_router as sdk_center_router
from backend.models import UserInfo
from backend.sdk_center_service import SdkCenterService, SdkCenterServiceError


class FakeSdkDB:
    def __init__(self):
        self.packages = [
            {
                "id": 1,
                "package_kind": "cloud_platform",
                "name": "仿真云平台迭代日志与 SDK",
                "summary": "平台迭代说明",
                "homepage_url": "",
                "is_active": 1,
            }
        ]
        self.versions = [
            {
                "id": 10,
                "package_id": 1,
                "version": "2.0.0",
                "release_notes": "初版发布",
                "change_tags_json": json.dumps(["架构升级"], ensure_ascii=False),
                "is_current_platform": 1,
                "released_at": "2027-01-01 00:00:00",
                "is_active": 1,
            }
        ]
        self.assets = []
        self._next_version_id = 11
        self._next_asset_id = 100

    def execute_query(self, query: str, params=None, fetch_one: bool = False):
        params = params or {}
        if "FROM sdk_package" in query:
            rows = [p for p in self.packages if p["is_active"] == 1]
            if "package_kind = 'cloud_platform'" in query:
                rows = [p for p in rows if p["package_kind"] == "cloud_platform"]
            return rows[0] if (fetch_one and rows) else (None if fetch_one else rows)
        if "FROM sdk_version" in query:
            rows = list(self.versions)
            if "WHERE id =" in query:
                rows = [v for v in rows if v["id"] == params.get("id")]
            elif "AND version =" in query:
                rows = [v for v in rows if v["package_id"] == params.get("package_id") and v["version"] == params.get("version")]
            else:
                if "package_id =" in query:
                    rows = [v for v in rows if v["package_id"] == params.get("package_id")]
                if "AND is_active = 1" in query:
                    rows = [v for v in rows if v["is_active"] == 1]
                rows.sort(key=lambda r: (r["is_current_platform"], r["released_at"] or "", r["id"]), reverse=True)
            return rows[0] if (fetch_one and rows) else (None if fetch_one else rows)
        if "FROM sdk_asset" in query:
            rows = [a for a in self.assets if a["version_id"] == params.get("version_id") and a["is_active"] == 1]
            return rows[0] if (fetch_one and rows) else (None if fetch_one else rows)
        return None if fetch_one else []

    def execute_update(self, query: str, params=None) -> int:
        params = params or {}
        if "UPDATE sdk_version SET is_current_platform = 0" in query:
            for v in self.versions:
                if v["package_id"] == params.get("package_id"):
                    v["is_current_platform"] = 0
            return 1
        if "INSERT INTO sdk_version" in query:
            self.versions.append(
                {
                    "id": self._next_version_id,
                    "package_id": params["package_id"],
                    "version": params["version"],
                    "release_notes": params["release_notes"],
                    "change_tags_json": params["change_tags_json"],
                    "is_current_platform": params["is_current_platform"],
                    "released_at": params["released_at"],
                    "is_active": 1,
                }
            )
            self._next_version_id += 1
            return 1
        if "UPDATE sdk_version" in query:
            for v in self.versions:
                if v["id"] == params["id"]:
                    v["release_notes"] = params["release_notes"]
                    v["change_tags_json"] = params["change_tags_json"]
                    v["is_current_platform"] = params["is_current_platform"]
                    v["released_at"] = params["released_at"]
                    v["is_active"] = params["is_active"]
                    return 1
            return 0
        if "INSERT INTO sdk_asset" in query:
            self.assets.append(
                {
                    "id": self._next_asset_id,
                    "version_id": params["version_id"],
                    "asset_kind": params["asset_kind"],
                    "display_name": params["display_name"],
                    "download_url": params["download_url"],
                    "size_bytes": params["size_bytes"],
                    "is_active": 1,
                    "sort_order": 10,
                }
            )
            self._next_asset_id += 1
            return 1
        return 0


def _request(app: FastAPI, method: str, path: str, payload=None) -> httpx.Response:
    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.request(method, path, json=payload)

    return asyncio.run(_run())


def test_platform_timeline_switches_current_marker_and_rejects_unsafe_asset_url():
    service = SdkCenterService(db=FakeSdkDB())

    created = service.create_platform_version(
        version="2.1.0",
        release_notes="上线三卡片上传与 L2 网关",
        change_tags=["新增能力", "SDK 协议"],
        is_current_platform=True,
        released_at="2027-01-15 10:00:00",
    )
    assert created["version"] == "2.1.0"
    assert created["is_current_platform"] is True
    assert created["change_tags"] == ["新增能力", "SDK 协议"]

    asset = service.add_version_asset(
        created["id"],
        asset_kind="archive",
        display_name="nercar-app-sdk.js",
        download_url="/sdk/nercar-app-sdk.js",
        size_bytes=2048,
    )
    assert asset["download_url"] == "/sdk/nercar-app-sdk.js"

    with pytest.raises(SdkCenterServiceError):
        service.add_version_asset(
            created["id"],
            asset_kind="archive",
            display_name="bad.js",
            download_url="javascript:alert(1)",
        )

    timeline = service.list_platform_timeline()
    assert timeline["current_version"] == "2.1.0"
    assert [item["version"] for item in timeline["items"]] == ["2.1.0", "2.0.0"]
    assert timeline["items"][1]["is_current_platform"] is False
    assert timeline["items"][0]["assets"][0]["display_name"] == "nercar-app-sdk.js"


def test_sdk_public_and_admin_endpoints(monkeypatch):
    fake_service = SdkCenterService(db=FakeSdkDB())
    monkeypatch.setattr(sdk_center_router, "service", fake_service)
    monkeypatch.setattr(admin_sdk_router, "service", fake_service)
    monkeypatch.setattr(admin_sdk_router, "log_action", lambda *args, **kwargs: None)

    app = FastAPI()
    app.include_router(sdk_center_router.router)
    app.include_router(admin_sdk_router.router)
    app.dependency_overrides[sdk_center_router.get_current_user] = lambda: UserInfo(
        user_id=2, username="eng", display_name="工程师", is_admin=False
    )
    app.dependency_overrides[admin_sdk_router.require_admin] = lambda: UserInfo(
        user_id=1, username="admin", display_name="管理员", is_admin=True
    )

    spec_resp = _request(app, "GET", "/api/sdks/simulation-app/spec")
    assert spec_resp.status_code == 200
    spec_data = spec_resp.json()
    assert {item["runtime_kind"] for item in spec_data["runtime_matrix"]} == {
        "static_h5",
        "external_web",
        "win_exe",
        "linux_bin",
    }

    create_resp = _request(
        app,
        "POST",
        "/api/admin/sdk/timeline",
        {
            "version": "2.2.0",
            "release_notes": "支持 Linux 容器运行",
            "change_tags": ["Linux"],
            "is_current_platform": True,
        },
    )
    assert create_resp.status_code == 201

    timeline_resp = _request(app, "GET", "/api/sdks/platform/timeline")
    assert timeline_resp.status_code == 200
    assert timeline_resp.json()["current_version"] == "2.2.0"
