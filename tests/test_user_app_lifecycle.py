from contextlib import nullcontext
from pathlib import Path

import pytest

from backend.domain_events import DomainError
from backend.user_app_service import UserAppService


class FakePolicyService:
    def __init__(self, **overrides):
        self.data = {
            "disallow_duplicate_name": True,
            "duplicate_name_scope": "global",
            "disallow_duplicate_artifact": True,
            "version_coexistence_mode": "single_replace",
            "auto_purge_superseded_packages": True,
            "private_h5_auto_publish": False,
        }
        self.data.update(overrides)

    def get_policies(self):
        return dict(self.data)


class FakeUserAppRepo:
    def __init__(self):
        self.apps: dict[int, dict] = {}
        self.versions: dict[int, dict] = {}
        self.departments: dict[int, str] = {1: "平台组", 2: "热轧室", 3: "冷轧室"}
        self.active_task_counts: dict[int, int] = {}
        self.cancelled_apps: list[int] = []
        self._next_app_id = 1
        self._next_ver_id = 1

    def dedup_lock(self, lock_name="catalog_app:dedup"):
        return nullcontext(None)

    def get_user_department(self, user_id: int) -> str:
        return self.departments.get(user_id, "")

    def find_duplicate_name(self, normalized_name: str, *, business_category=None, exclude_app_id=None, conn=None):
        for app in self.apps.values():
            if app["review_status"] == "archived" or not app.get("is_active", 1):
                continue
            if exclude_app_id is not None and app["id"] == exclude_app_id:
                continue
            if business_category and app["business_category"] != business_category:
                continue
            if app["normalized_name"] == normalized_name:
                return app
        return None

    def find_app_by_code(self, app_code: str, *, exclude_app_id=None, conn=None):
        for app in self.apps.values():
            if app["review_status"] == "archived":
                continue
            if exclude_app_id is not None and app["id"] == exclude_app_id:
                continue
            if app["app_code"] == app_code:
                return app
        return None

    def find_duplicate_artifact(self, *, package_sha256=None, normalized_entry_url=None, exclude_app_id=None, conn=None):
        for ver in self.versions.values():
            if ver["review_status"] == "archived":
                continue
            app = self.apps.get(ver["app_id"])
            if not app or app["review_status"] == "archived":
                continue
            if exclude_app_id is not None and app["id"] == exclude_app_id:
                continue
            if package_sha256 and ver.get("package_sha256") == package_sha256:
                return {"id": app["id"], "name": app["name"], "match_kind": "sha256"}
            if normalized_entry_url and ver.get("normalized_entry_url") == normalized_entry_url:
                return {"id": app["id"], "name": app["name"], "match_kind": "entry_url"}
        return None

    def get_app(self, app_id: int, *, conn=None):
        app = self.apps.get(app_id)
        return dict(app) if app else None

    def get_version(self, version_id: int, *, conn=None):
        ver = self.versions.get(version_id)
        return dict(ver) if ver else None

    def list_app_versions(self, app_id: int, *, include_archived: bool = True):
        out = [
            dict(v)
            for v in self.versions.values()
            if v["app_id"] == app_id and (include_archived or v["review_status"] != "archived")
        ]
        out.sort(key=lambda r: r["id"], reverse=True)
        return out

    def create_app(self, payload: dict, *, conn=None):
        aid = self._next_app_id
        self._next_app_id += 1
        row = {"id": aid, "published_version_id": None, "editing_version_id": None, "unpublished_by": None, "unpublished_reason": None, **payload}
        self.apps[aid] = row
        return dict(row)

    def update_app(self, app_id: int, fields: dict, *, conn=None):
        self.apps[app_id].update(fields)
        return dict(self.apps[app_id])

    def create_version(self, payload: dict, *, conn=None):
        vid = self._next_ver_id
        self._next_ver_id += 1
        row = {"id": vid, "purge_pending": 0, "purged_at": None, "reject_reason": None, **payload}
        self.versions[vid] = row
        return dict(row)

    def update_version(self, version_id: int, fields: dict, *, conn=None):
        self.versions[version_id].update(fields)
        return dict(self.versions[version_id])

    def archive_other_published_versions(self, app_id: int, keep_version_id: int, *, mark_purge_pending: bool, conn=None):
        for ver in self.versions.values():
            if ver["app_id"] == app_id and ver["id"] != keep_version_id and ver["review_status"] in {"published", "approved"}:
                ver["review_status"] = "archived"
                if mark_purge_pending:
                    ver["purge_pending"] = 1
        return 1

    def list_apps_for_plaza(self):
        out = []
        for app in self.apps.values():
            if app.get("is_active", 1) and app["review_status"] == "published" and app.get("published_version_id"):
                pv = self.versions[app["published_version_id"]]
                out.append({**app, "published_version": pv["version"], "owner_department": self.departments.get(app["owner_user_id"], "")})
        return out

    def cancel_active_tasks_for_app(self, app_id: int) -> int:
        self.cancelled_apps.append(app_id)
        return self.active_task_counts.get(app_id, 0)

    def count_active_tasks_for_app(self, app_id: int) -> int:
        return self.active_task_counts.get(app_id, 0)

    def list_purge_pending_versions(self):
        return [v for v in self.versions.values() if v.get("purge_pending") == 1 and not v.get("purged_at") and v["review_status"] == "archived"]

    def mark_version_purged(self, version_id: int) -> None:
        self.versions[version_id]["purge_pending"] = 0
        self.versions[version_id]["purged_at"] = "2027-01-01 12:00:00"


def test_dedup_name_and_artifact_and_category_scope(tmp_path: Path):
    repo = FakeUserAppRepo()
    service = UserAppService(repo=repo, policy_service=FakePolicyService(), packages_root=tmp_path)

    service.create_draft(
        owner_user_id=2,
        payload={
            "business_category": "simulation_app",
            "runtime_kind": "static_h5",
            "name": "热轧温度模型",
            "version": "1.0.0",
            "entry_file": "index.html",
            "package_sha256": "abc123",
        },
    )

    with pytest.raises(DomainError) as exc_name:
        service.create_draft(
            owner_user_id=3,
            payload={
                "business_category": "compute_tool",
                "runtime_kind": "static_h5",
                "name": "  热轧温度模型 ",
                "version": "1.0.0",
                "entry_file": "index.html",
                "package_sha256": "def456",
            },
        )
    assert exc_name.value.status_code == 409
    assert exc_name.value.code == "duplicate_app_name"

    with pytest.raises(DomainError) as exc_sha:
        service.create_draft(
            owner_user_id=3,
            payload={
                "business_category": "compute_tool",
                "runtime_kind": "static_h5",
                "name": "另一个工具",
                "version": "1.0.0",
                "entry_file": "index.html",
                "package_sha256": "abc123",
            },
        )
    assert exc_sha.value.code == "duplicate_artifact"


def test_seven_state_review_lock_replace_and_admin_force_unpublish(tmp_path: Path):
    invalidations = []
    repo = FakeUserAppRepo()
    service = UserAppService(
        repo=repo,
        policy_service=FakePolicyService(version_coexistence_mode="single_replace"),
        packages_root=tmp_path,
        on_runtime_catalog_changed=lambda kind: invalidations.append(kind),
    )

    created = service.create_draft(
        owner_user_id=2,
        payload={
            "business_category": "simulation_app",
            "runtime_kind": "win_exe",
            "name": "板坯求解器",
            "version": "1.0.0",
            "entry_file": "solver.exe",
            "package_rel_path": "slab/v1.0.0",
            "package_sha256": "111",
        },
    )
    app_id = created["app"]["id"]
    service.submit_for_review(app_id, actor_id=2, is_admin=False)

    # 待审锁定，禁止掉包编辑
    with pytest.raises(DomainError) as locked_exc:
        service.update_draft(app_id, actor_id=2, is_admin=False, payload={"entry_file": "evil.exe"})
    assert locked_exc.value.code == "review_locked"

    # 撤回 -> 重提 -> 驳回 -> 修改 -> 再提 -> 批准上架
    service.withdraw_review(app_id, actor_id=2, is_admin=False)
    service.submit_for_review(app_id, actor_id=2, is_admin=False)
    service.admin_reject(app_id, reason="缺少使用说明", admin_user_id=1)
    service.update_draft(app_id, actor_id=2, is_admin=False, payload={"manual_md": "# 使用说明"})
    service.submit_for_review(app_id, actor_id=2, is_admin=False)
    res_v1 = service.admin_approve(app_id, publish_immediately=True, admin_user_id=1)
    v1_id = res_v1["published_version"]["id"]
    assert res_v1["app"]["review_status"] == "published"
    assert "win_exe" in invalidations

    # 在线创建 1.1.0 修订，过审后原子替换 1.0.0，旧包进入优雅排空队列
    rev = service.create_revision(app_id, actor_id=2, is_admin=False, new_version="1.1.0")
    service.update_draft(app_id, actor_id=2, is_admin=False, payload={"manual_md": "# v1.1"})
    service.submit_for_review(app_id, actor_id=2, is_admin=False)
    diff = service.compute_version_diff(app_id)
    assert any(c["field"] == "version" for c in diff["changes"])
    service.admin_approve(app_id, publish_immediately=True, admin_user_id=1)
    assert repo.versions[v1_id]["review_status"] == "archived"
    assert repo.versions[v1_id]["purge_pending"] == 1
    assert repo.apps[app_id]["published_version_id"] == rev["editing_version"]["id"]

    # 活跃任务未归零时不物理清理旧包（P1 优雅排空）
    old_dir = tmp_path / "slab" / "v1.0.0"
    old_dir.mkdir(parents=True, exist_ok=True)
    (old_dir / "solver.exe").write_bytes(b"old")
    repo.active_task_counts[app_id] = 1
    assert service.purge_superseded_packages() == 0
    assert old_dir.exists()
    repo.active_task_counts[app_id] = 0
    assert service.purge_superseded_packages() == 1
    assert not old_dir.exists()

    # 管理员强制下架后，作者无权私自重新上架
    service.admin_force_unpublish(app_id, reason="漏洞整改", terminate_active_tasks=True, admin_user_id=1)
    assert app_id in repo.cancelled_apps
    with pytest.raises(DomainError) as repub_exc:
        service.author_republish(app_id, actor_id=2, is_admin=False)
    assert repub_exc.value.status_code == 403


def test_mysql_dedup_lock_commits_and_rolls_back_transactions():
    from backend.user_app_repository import MySQLUserAppRepository

    events: list[str] = []

    class FakeCursor:
        def __init__(self, lock_result: int):
            self._lock_result = lock_result
            self._last_sql = ""

        def execute(self, sql, params=None):
            self._last_sql = sql
            if "GET_LOCK" in sql:
                events.append("get_lock")
            elif "RELEASE_LOCK" in sql:
                events.append("release_lock")

        def fetchone(self):
            if "GET_LOCK" in self._last_sql:
                return {"locked": self._lock_result}
            return {"released": 1}

        def close(self):
            events.append("cursor_close")

    class FakeConn:
        def __init__(self, lock_result: int = 1):
            self._lock_result = lock_result

        def cursor(self, dictionary: bool = False):
            return FakeCursor(self._lock_result)

        def commit(self):
            events.append("commit")

        def rollback(self):
            events.append("rollback")

        def close(self):
            events.append("conn_close")

    class FakePoolDB:
        def __init__(self, lock_result: int = 1):
            self._lock_result = lock_result

        def get_connection(self):
            return FakeConn(self._lock_result)

    repo = MySQLUserAppRepository(FakePoolDB(lock_result=1))
    with repo.dedup_lock() as conn:
        assert conn is not None
        events.append("work")
    assert events == ["get_lock", "work", "commit", "release_lock", "cursor_close", "conn_close"]

    events.clear()
    with pytest.raises(RuntimeError, match="boom"):
        with repo.dedup_lock():
            raise RuntimeError("boom")
    assert events == ["get_lock", "rollback", "release_lock", "cursor_close", "conn_close"]

    events.clear()
    busy_repo = MySQLUserAppRepository(FakePoolDB(lock_result=0))
    with pytest.raises(RuntimeError, match="繁忙"):
        with busy_repo.dedup_lock():
            events.append("should_not_run")
    assert events == ["get_lock", "rollback", "cursor_close", "conn_close"]


def test_compute_tool_rejects_tier2_sdk(tmp_path: Path):
    svc = UserAppService(repo=FakeUserAppRepo(), policy_service=FakePolicyService(), packages_root=tmp_path)
    with pytest.raises(DomainError) as exc:
        svc.create_draft(
            owner_user_id=2,
            payload={
                "business_category": "compute_tool",
                "runtime_kind": "static_h5",
                "integration_tier": "tier2_sdk",
                "name": "计算工具L2拦截测试",
                "version": "1.0.0",
                "entry_file": "index.html",
            },
        )
    assert exc.value.status_code == 400
    assert exc.value.code == "compute_tool_l1_only"


def test_chunked_upload_instant_hit_and_signed_runtime_package_pull(tmp_path: Path, monkeypatch):
    import asyncio
    import os
    import struct
    import httpx
    from fastapi import FastAPI

    import backend.user_app_router as uar
    from backend.models import UserInfo

    repo = FakeUserAppRepo()
    svc = UserAppService(repo=repo, policy_service=FakePolicyService(), packages_root=tmp_path)
    monkeypatch.setattr(uar, "app_repo", repo)
    monkeypatch.setattr(uar, "user_app_service", svc)

    app = FastAPI()
    app.include_router(uar.router)
    app.dependency_overrides[uar.get_current_user] = lambda: UserInfo(
        user_id=7, username="dev", display_name="Dev", is_admin=True
    )

    # Minimal valid x64 PE bytes
    pe = bytearray(2048)
    pe[0:2] = b"MZ"
    struct.pack_into("<I", pe, 0x3C, 0x40)
    pe[0x40:0x44] = b"PE\x00\x00"
    struct.pack_into("<H", pe, 0x44, 0x8664)
    pe_bytes = bytes(pe)

    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Init chunked upload
            r_init = await client.post(
                "/api/user-apps/upload/init",
                json={
                    "runtime_kind": "win_exe",
                    "filename": "Solver.exe",
                    "size_bytes": len(pe_bytes),
                    "fast_fingerprint": "fp-demo-1",
                },
            )
            assert r_init.status_code == 200
            upload_id = r_init.json()["upload_id"]
            assert r_init.json()["offset"] == 0
            assert r_init.json()["already_complete"] is False

            # 2. Upload in 2 chunks
            r_c1 = await client.post(
                "/api/user-apps/upload/chunk",
                data={"upload_id": upload_id, "offset": "0"},
                files={"chunk": ("Solver.exe", pe_bytes[:1024], "application/octet-stream")},
            )
            assert r_c1.status_code == 200
            assert r_c1.json()["offset"] == 1024
            assert r_c1.json()["complete"] is False

            r_c2 = await client.post(
                "/api/user-apps/upload/chunk",
                data={"upload_id": upload_id, "offset": "1024"},
                files={"chunk": ("Solver.exe", pe_bytes[1024:], "application/octet-stream")},
            )
            assert r_c2.status_code == 200
            assert r_c2.json()["complete"] is True

            # 3. Complete & inspect
            r_done = await client.post("/api/user-apps/upload/complete", json={"upload_id": upload_id})
            assert r_done.status_code == 200
            body = r_done.json()
            assert body["staged_upload_token"] == upload_id
            assert body["suggested_entry"] == "Solver.exe"
            assert body["binary_info"]["arch"] == "x64"

            # 4. Second init with same fingerprint -> instant hit!
            r_hit = await client.post(
                "/api/user-apps/upload/init",
                json={
                    "runtime_kind": "win_exe",
                    "filename": "Solver.exe",
                    "size_bytes": len(pe_bytes),
                    "fast_fingerprint": "fp-demo-1",
                },
            )
            assert r_hit.status_code == 200
            assert r_hit.json()["already_complete"] is True
            assert r_hit.json()["staged_upload_token"] == upload_id

            # 5. Promote & approve -> signed runtime-packages pull succeeds, bad token fails 403
            created = svc.create_draft(
                owner_user_id=7,
                payload={
                    "business_category": "simulation_app",
                    "runtime_kind": "win_exe",
                    "integration_tier": "tier1_launch",
                    "name": "ChunkedSolver",
                    "version": "1.0.0",
                    "entry_file": "Solver.exe",
                    "staged_upload_token": upload_id,
                },
            )
            app_id = int(created["app"]["id"])
            app_code = str(created["app"]["app_code"])
            svc.submit_for_review(app_id, actor_id=7, is_admin=True)
            svc.admin_approve(app_id, publish_immediately=True, admin_user_id=7)

            sha = created["editing_version"]["package_sha256"]
            good_tok = uar.create_runtime_package_token(app_code, "1.0.0", sha)
            r_pull = await client.get(f"/api/user-apps/runtime-packages/{good_tok}/{app_code}/1.0.0")
            assert r_pull.status_code == 200
            assert r_pull.content == pe_bytes
            assert r_pull.headers.get("x-package-sha256") == sha

            r_bad = await client.get(f"/api/user-apps/runtime-packages/9999999999.{'a' * 32}/{app_code}/1.0.0")
            assert r_bad.status_code == 403

            # 6. Staging cleanup removes old files only
            old_file = svc.staging_dir / "old_leftover.exe"
            old_file.write_bytes(b"123")
            old_ts = 1000000000
            os.utime(old_file, (old_ts, old_ts))
            assert svc.cleanup_stale_staging_files(max_age_hours=24) >= 1
            assert not old_file.exists()

    asyncio.run(_run())
