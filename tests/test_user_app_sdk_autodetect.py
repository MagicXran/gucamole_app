import io
import struct
import tarfile
import time
import zipfile
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from backend.app_sdk_gateway_service import AppSdkGatewayService, sign_hmac_payload
from backend.domain_events import DomainError
from backend.models import UserInfo
from backend.package_inspector import detect_sdk_in_package
from backend.user_app_service import UserAppService, resolve_sdk_state


def _minimal_pe(extra: bytes = b"") -> bytes:
    buf = bytearray(128)
    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, 0x40)
    buf[0x40:0x44] = b"PE\x00\x00"
    struct.pack_into("<H", buf, 0x44, 0x8664)
    return bytes(buf) + extra


def test_detect_sdk_in_package_across_formats(tmp_path: Path):
    # 1. Plain H5 zip -> not detected
    plain_h5 = tmp_path / "plain_h5.zip"
    with zipfile.ZipFile(plain_h5, "w") as zf:
        zf.writestr("index.html", "<html><body>hello</body></html>")
    res_plain = detect_sdk_in_package(plain_h5, "plain_h5.zip", "static_h5")
    assert res_plain["detected"] is False
    assert res_plain["recommended_tier"] == "tier1_launch"

    # 2. H5 zip with JS SDK reference -> detected
    sdk_h5 = tmp_path / "sdk_h5.zip"
    with zipfile.ZipFile(sdk_h5, "w") as zf:
        zf.writestr("index.html", '<script src="/sdk/nercar-app-sdk.js"></script><script>NercarAppSDK.init()</script>')
    res_sdk = detect_sdk_in_package(sdk_h5, "sdk_h5.zip", "static_h5")
    assert res_sdk["detected"] is True
    assert res_sdk["recommended_tier"] == "tier2_sdk"
    assert "nercar-app-sdk.js" in res_sdk["markers"]

    # 3. Win exe plain vs UTF-8 vs UTF-16LE markers
    plain_exe = tmp_path / "plain.exe"
    plain_exe.write_bytes(_minimal_pe(b"normal solver strings"))
    assert detect_sdk_in_package(plain_exe, "plain.exe", "win_exe")["detected"] is False

    utf8_exe = tmp_path / "utf8_sdk.exe"
    utf8_exe.write_bytes(_minimal_pe(b"env=" + b"NERCAR_APP_TOKEN" + b";end"))
    res_utf8 = detect_sdk_in_package(utf8_exe, "utf8_sdk.exe", "win_exe")
    assert res_utf8["detected"] is True
    assert "NERCAR_APP_TOKEN" in res_utf8["markers"]

    utf16_exe = tmp_path / "utf16_sdk.exe"
    utf16_exe.write_bytes(_minimal_pe("NERCAR_SDK_ENDPOINT".encode("utf-16le")))
    res_utf16 = detect_sdk_in_package(utf16_exe, "utf16_sdk.exe", "win_exe")
    assert res_utf16["detected"] is True
    assert "NERCAR_SDK_ENDPOINT" in res_utf16["markers"]

    # 4. Linux tar.gz with script referencing NERCAR_STATUS_FILE -> detected
    linux_tar = tmp_path / "solver.tar.gz"
    with tarfile.open(linux_tar, "w:gz") as tf:
        payload = b"#!/bin/sh\necho ok > \"$NERCAR_STATUS_FILE\"\n"
        info = tarfile.TarInfo("run.sh")
        info.size = len(payload)
        info.mode = 0o755
        tf.addfile(info, io.BytesIO(payload))
    res_linux = detect_sdk_in_package(linux_tar, "solver.tar.gz", "linux_bin")
    assert res_linux["detected"] is True
    assert "NERCAR_STATUS_FILE" in res_linux["markers"]

    # 5. Linux tar.gz with .nercar-sdk marker file -> detected
    marker_tar = tmp_path / "marker.tar.gz"
    with tarfile.open(marker_tar, "w:gz") as tf:
        info = tarfile.TarInfo(".nercar-sdk")
        info.size = 0
        tf.addfile(info, io.BytesIO(b""))
    res_marker = detect_sdk_in_package(marker_tar, "marker.tar.gz", "linux_bin")
    assert res_marker["detected"] is True
    assert ".nercar-sdk" in res_marker["markers"]


def test_resolve_sdk_state_rules():
    assert resolve_sdk_state(
        business_category="compute_tool",
        sdk_mode="auto",
        legacy_integration_tier=None,
        detection={"detected": True, "markers": ["nercar-app-sdk.js"]},
    ) == ("disabled", "tier1_launch", "l1_only", "none")

    with pytest.raises(DomainError) as exc:
        resolve_sdk_state(business_category="compute_tool", sdk_mode="enabled", legacy_integration_tier=None)
    assert exc.value.code == "compute_tool_l1_only"

    assert resolve_sdk_state(
        business_category="simulation_app",
        sdk_mode="auto",
        legacy_integration_tier=None,
        detection={"detected": False},
    ) == ("auto", "tier1_launch", "l1_only", "none")

    assert resolve_sdk_state(
        business_category="simulation_app",
        sdk_mode="auto",
        legacy_integration_tier=None,
        detection={"detected": True, "markers": ["NERCAR_APP_TOKEN"]},
    ) == ("auto", "tier2_sdk", "l2_detected", "auto_inspect")

    # Explicit override disables auto detection
    assert resolve_sdk_state(
        business_category="simulation_app",
        sdk_mode="disabled",
        legacy_integration_tier=None,
        detection={"detected": True, "markers": ["NERCAR_APP_TOKEN"]},
    ) == ("disabled", "tier1_launch", "l1_only", "none")

    # Editing metadata without re-uploading keeps previous auto-inspect / verified state
    assert resolve_sdk_state(
        business_category="simulation_app",
        sdk_mode="auto",
        legacy_integration_tier=None,
        detection=None,
        existing_sdk_status="l2_detected",
        existing_detection_source="auto_inspect",
    ) == ("auto", "tier2_sdk", "l2_detected", "auto_inspect")

    assert resolve_sdk_state(
        business_category="simulation_app",
        sdk_mode="auto",
        legacy_integration_tier=None,
        detection=None,
        existing_sdk_status="l2_verified",
        existing_detection_source="runtime",
    ) == ("auto", "tier2_sdk", "l2_verified", "runtime")


class _MemRepo:
    def __init__(self):
        self.apps = {}
        self.versions = {}
        self._id = 1

    from contextlib import contextmanager

    @contextmanager
    def dedup_lock(self):
        yield None

    def get_user_department(self, user_id):
        return "研发部"

    def find_duplicate_name(self, *args, **kwargs):
        return None

    def find_duplicate_artifact(self, *args, **kwargs):
        return None

    def find_app_by_code(self, code, **kwargs):
        return None

    def create_app(self, payload, conn=None):
        aid = self._id
        self._id += 1
        row = {"id": aid, "is_active": 1, **payload}
        self.apps[aid] = row
        return dict(row)

    def update_app(self, app_id, fields, conn=None):
        self.apps[app_id].update(fields)
        return dict(self.apps[app_id])

    def get_app(self, app_id, conn=None):
        row = self.apps.get(app_id)
        return dict(row) if row else None

    def create_version(self, payload, conn=None):
        vid = self._id
        self._id += 1
        row = {"id": vid, **payload}
        self.versions[vid] = row
        return dict(row)

    def get_version(self, version_id, conn=None):
        row = self.versions.get(version_id)
        return dict(row) if row else None


class _MemPolicy:
    def get_policies(self):
        return {
            "disallow_duplicate_name": False,
            "duplicate_name_scope": "global",
            "disallow_duplicate_artifact": False,
            "version_coexistence_mode": "single_replace",
            "auto_purge_superseded_packages": False,
            "private_h5_auto_publish": False,
        }


def test_create_draft_auto_detects_sdk_and_credentials_route(tmp_path: Path, monkeypatch):
    import backend.user_app_router as uar
    import backend.app_sdk_gateway_router as gwr
    import asyncio

    repo = _MemRepo()
    svc = UserAppService(repo=repo, policy_service=_MemPolicy(), packages_root=tmp_path)

    # Create staged H5 zip with SDK marker
    tok = "a" * 32
    staged_sdk = svc.staging_dir / f"{tok}.zip"
    with zipfile.ZipFile(staged_sdk, "w") as zf:
        zf.writestr("index.html", '<script src="/sdk/nercar-app-sdk.js"></script>')

    res_sdk = svc.create_draft(
        owner_user_id=2,
        payload={
            "business_category": "simulation_app",
            "runtime_kind": "static_h5",
            "sdk_mode": "auto",
            "name": "带SDK应用",
            "version": "1.0.0",
            "entry_file": "index.html",
            "staged_upload_token": tok,
        },
    )
    assert res_sdk["app"]["integration_tier"] == "tier2_sdk"
    assert res_sdk["app"]["sdk_status"] == "l2_detected"
    assert res_sdk["app"]["sdk_detection_source"] == "auto_inspect"

    # External web app starts as pure L1 with auto mode
    res_ext = svc.create_draft(
        owner_user_id=2,
        payload={
            "business_category": "simulation_app",
            "runtime_kind": "external_web",
            "sdk_mode": "auto",
            "name": "外部Web应用",
            "version": "1.0.0",
            "entry_url": "https://sim.example.internal/web",
        },
    )
    ext_id = res_ext["app"]["id"]
    assert res_ext["app"]["integration_tier"] == "tier1_launch"
    assert res_ext["app"]["sdk_status"] == "l1_only"

    # Forced disabled app cannot rotate credentials
    res_dis = svc.create_draft(
        owner_user_id=2,
        payload={
            "business_category": "simulation_app",
            "runtime_kind": "external_web",
            "sdk_mode": "disabled",
            "name": "强制L1应用",
            "version": "1.0.0",
            "entry_url": "https://sim.example.internal/l1only",
        },
    )
    dis_id = res_dis["app"]["id"]

    # Rotate credentials endpoint allows auto/tier1 external_web, rejects disabled
    fake_gw = type("FakeGW", (), {"rotate_credentials": lambda self, aid: {"client_id": f"app_{aid}", "client_secret": "sec"}})()
    monkeypatch.setattr(uar, "app_repo", repo)
    monkeypatch.setattr(uar, "user_app_service", svc)
    monkeypatch.setattr(uar, "log_action", lambda *args, **kwargs: None)
    monkeypatch.setattr(gwr, "gateway_service", fake_gw)

    api = FastAPI()
    api.include_router(uar.router)
    api.dependency_overrides[uar.get_current_user] = lambda: UserInfo(
        user_id=2, username="eng", display_name="Eng", is_admin=False
    )

    async def _run():
        transport = httpx.ASGITransport(app=api)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r1 = await client.post(f"/api/user-apps/{ext_id}/credentials/rotate")
            assert r1.status_code == 200
            assert r1.json()["sdk_status"] == "l2_detected"
            assert r1.json()["sdk_detection_source"] == "credentials"

            r2 = await client.post(f"/api/user-apps/{dis_id}/credentials/rotate")
            assert r2.status_code == 400
            assert r2.json()["detail"]["code"] == "sdk_disabled"

    asyncio.run(_run())


def test_external_web_clean_url_and_runtime_verification_upgrade(tmp_path: Path):
    class _GatewayDB:
        def __init__(self, app_row):
            self.app_row = app_row
            self.creds = {}
            self.codes = {}

        def execute_query(self, query, params=None, fetch_one=False):
            params = params or {}
            if "FROM app_sdk_credential" in query:
                if "WHERE client_id" in query:
                    c = self.creds.get(params["client_id"])
                    return c if c and c["status"] == "active" else None
                for c in self.creds.values():
                    if c["app_id"] == params.get("app_id") and c["status"] == "active":
                        return c
                return None
            if "FROM app_launch_code" in query:
                return self.codes.get(params["code_hash"])
            return None if fetch_one else []

        def execute_update(self, query, params=None):
            params = params or {}
            if "INSERT INTO app_sdk_credential" in query:
                self.creds[params["client_id"]] = {
                    "id": 1,
                    "app_id": params["app_id"],
                    "client_id": params["client_id"],
                    "secret_hash": params["secret_hash"],
                    "signing_secret_enc": params["signing_secret_enc"],
                    "status": "active",
                }
                return 1
            if "INSERT INTO app_launch_code" in query:
                self.codes[params["code_hash"]] = {**params, "consumed_at": None}
                return 1
            if "UPDATE app_launch_code" in query:
                row = self.codes.get(params["code_hash"])
                if row and row["consumed_at"] is None:
                    row["consumed_at"] = "now"
                    return 1
                return 0
            if "UPDATE catalog_app" in query:
                if self.app_row["business_category"] != "compute_tool" and self.app_row["sdk_mode"] != "disabled":
                    self.app_row["integration_tier"] = "tier2_sdk"
                    self.app_row["sdk_status"] = "l2_verified"
                    self.app_row["sdk_detection_source"] = params["src"]
                    return 1
                return 0
            return 1

    app_row = {
        "id": 22,
        "name": "外部仿真",
        "business_category": "simulation_app",
        "owner_user_id": 2,
        "runtime_kind": "external_web",
        "integration_tier": "tier1_launch",
        "sdk_mode": "auto",
        "sdk_status": "l1_only",
        "sdk_detection_source": "none",
        "review_status": "published",
        "published_version_id": 201,
        "is_active": 1,
    }
    repo = type(
        "Repo",
        (),
        {
            "get_app": lambda self, aid: app_row if aid == 22 else None,
            "get_version": lambda self, vid: {
                "id": vid,
                "normalized_entry_url": "https://sim.example.internal/app",
                "form_config_json": {"open_mode": "new_tab"},
            },
            "get_user_department": lambda self, uid: "热轧室",
        },
    )()
    gdb = _GatewayDB(app_row)
    gw = AppSdkGatewayService(db=gdb, app_repo=repo, drive_root=tmp_path)

    # Pure L1 external_web produces a clean URL without launch_code
    ctx_l1 = gw.issue_launch_context(app_id=22, user_id=2, username="eng", is_admin=False, portal_host="10.0.9.93:8880")
    assert ctx_l1["launch_url"] == "https://sim.example.internal/app"
    assert ctx_l1["launch_code"] == ""
    assert len(gdb.codes) == 0

    # Issuing credentials enables launch_code on launch
    creds = gw.issue_credentials(app_id=22)
    ctx_l2 = gw.issue_launch_context(app_id=22, user_id=2, username="eng", is_admin=False, portal_host="10.0.9.93:8880")
    assert "launch_code=" in ctx_l2["launch_url"]
    assert ctx_l2["launch_code"] != ""

    # Successful HMAC exchange promotes app to l2_verified
    ts = int(time.time())
    sig = sign_hmac_payload(creds["client_secret"], client_id=creds["client_id"], timestamp=ts, launch_code=ctx_l2["launch_code"])
    gw.exchange_launch_code(client_id=creds["client_id"], timestamp=ts, signature=sig, launch_code=ctx_l2["launch_code"])
    assert app_row["integration_tier"] == "tier2_sdk"
    assert app_row["sdk_status"] == "l2_verified"
    assert app_row["sdk_detection_source"] == "runtime"
