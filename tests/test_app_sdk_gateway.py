import time
from pathlib import Path

import pytest

from backend.app_sdk_gateway_service import AppSdkGatewayService, hash_secret, sign_hmac_payload
from backend.domain_events import DomainError


class FakeGatewayDB:
    def __init__(self):
        self.credentials = {}
        self.launch_codes = {}
        self.tasks = {}
        self.logs = []
        self.artifacts = []
        self._next_task_pk = 1

    def execute_query(self, query: str, params=None, fetch_one: bool = False):
        params = params or {}
        if "FROM app_sdk_credential" in query:
            if "WHERE client_id" in query:
                row = self.credentials.get(params["client_id"])
                if row and row["status"] == "active":
                    return row
                return None
            for row in self.credentials.values():
                if row["app_id"] == params.get("aid") and row["status"] == "active":
                    return row
            return None
        if "FROM app_launch_code" in query:
            return self.launch_codes.get(params["code_hash"])
        if "FROM platform_task_log" in query:
            return [l for l in self.logs if l["task_pk"] == params["task_pk"]]
        if "FROM platform_task_artifact" in query:
            return [a for a in self.artifacts if a["task_pk"] == params["task_pk"]]
        if "FROM platform_task" in query and "WHERE task_id" in query:
            return self.tasks.get(params["tid"])
        return None if fetch_one else []

    def execute_update(self, query: str, params=None) -> int:
        params = params or {}
        if "INSERT INTO app_sdk_credential" in query:
            self.credentials[params["client_id"]] = {
                "id": len(self.credentials) + 1,
                "app_id": params["app_id"],
                "client_id": params["client_id"],
                "secret_hash": params["secret_hash"],
                "signing_secret_enc": params["signing_secret_enc"],
                "status": "active",
            }
            return 1
        if "INSERT INTO app_launch_code" in query:
            self.launch_codes[params["code_hash"]] = {
                **params,
                "consumed_at": None,
            }
            return 1
        if "UPDATE app_launch_code" in query:
            row = self.launch_codes.get(params["code_hash"])
            if row and row["consumed_at"] is None:
                row["consumed_at"] = "2027-01-01 10:30:00"
                return 1
            return 0
        if "UPDATE app_sdk_credential" in query:
            return 1
        if "INSERT INTO platform_task (" in query:
            self.tasks[params["task_id"]] = {
                "id": self._next_task_pk,
                "task_id": params["task_id"],
                "user_id": params["user_id"],
                "app_id": params["app_id"],
                "task_kind": params["task_kind"],
                "status": "submitted",
                "cancel_requested": 0,
                "progress_percent": 0,
                "stage_label": "已提交",
            }
            self._next_task_pk += 1
            return 1
        if "UPDATE platform_task" in query:
            row = self.tasks.get(params["tid"])
            if not row:
                return 0
            if "cancel_requested = 1" in query:
                row["cancel_requested"] = 1
                row["stage_label"] = "正在取消"
            elif "status = 'succeeded'" in query:
                row["status"] = "succeeded"
                row["progress_percent"] = 100
            elif "status = 'failed'" in query:
                row["status"] = "failed"
            else:
                row["status"] = params["status"]
                row["progress_percent"] = params["pct"]
                row["stage_label"] = params["stage"]
            return 1
        if "INSERT IGNORE INTO platform_task_log" in query:
            key = (params["task_pk"], params["seq_no"])
            if not any((l["task_pk"], l["seq_no"]) == key for l in self.logs):
                self.logs.append(dict(params))
            return 1
        if "INSERT INTO platform_task_artifact" in query:
            self.artifacts.append(dict(params))
            return 1
        return 0


class StubAppRepo:
    def get_app(self, app_id: int):
        if app_id != 10:
            return None
        return {
            "id": 10,
            "name": "外部冷却系统",
            "owner_user_id": 2,
            "runtime_kind": "external_web",
            "integration_tier": "tier2_sdk",
            "review_status": "published",
            "published_version_id": 101,
            "is_active": 1,
        }

    def get_version(self, version_id: int):
        return {
            "id": version_id,
            "version": "1.0.0",
            "normalized_entry_url": "https://sim.example.internal/cool",
            "entry_file": "",
            "package_rel_path": "",
            "form_config_json": {"open_mode": "embedded"},
        }

    def get_user_department(self, user_id: int):
        return "热轧室"


def test_launch_code_exchange_blocks_replay_and_bad_hmac(tmp_path: Path):
    db = FakeGatewayDB()
    service = AppSdkGatewayService(db=db, app_repo=StubAppRepo(), drive_root=tmp_path)
    creds = service.issue_credentials(app_id=10)

    ctx = service.issue_launch_context(
        app_id=10,
        user_id=2,
        username="eng1",
        is_admin=False,
        portal_host="10.0.9.93:8880",
    )
    assert "launch_code=" in ctx["launch_url"]

    ts = int(time.time())
    good_sig = sign_hmac_payload(creds["client_secret"], client_id=creds["client_id"], timestamp=ts, launch_code=ctx["launch_code"])

    with pytest.raises(DomainError) as bad_sig:
        service.exchange_launch_code(client_id=creds["client_id"], timestamp=ts, signature="0" * 64, launch_code=ctx["launch_code"])
    assert bad_sig.value.status_code == 401

    token_res = service.exchange_launch_code(
        client_id=creds["client_id"], timestamp=ts, signature=good_sig, launch_code=ctx["launch_code"]
    )
    decoded = service.verify_app_session_token(token_res["app_session_token"])
    assert decoded["app_id"] == 10
    assert decoded["user_id"] == 2

    # 单次消费防重放
    with pytest.raises(DomainError) as replay:
        service.exchange_launch_code(
            client_id=creds["client_id"], timestamp=ts, signature=good_sig, launch_code=ctx["launch_code"]
        )
    assert replay.value.code == "invalid_launch_code"


def test_sdk_task_lifecycle_logs_artifacts_and_cancel_flag(tmp_path: Path):
    db = FakeGatewayDB()
    service = AppSdkGatewayService(db=db, app_repo=StubAppRepo(), drive_root=tmp_path)

    task = service.create_task(app_id=10, user_id=2, title="冷却测试")
    tid = task["task_id"]

    prog = service.report_progress(tid, app_id=10, status="running", progress_percent=42, stage_label="求解中")
    assert prog == {"ok": True, "cancel_requested": False}

    # 跨应用越权拦截
    with pytest.raises(DomainError) as cross_app:
        service.report_progress(tid, app_id=99, status="running", progress_percent=50)
    assert cross_app.value.status_code == 403

    # 幂等日志
    service.append_logs(tid, app_id=10, items=[{"seq_no": 1, "level": "info", "message": "step 1"}])
    service.append_logs(tid, app_id=10, items=[{"seq_no": 1, "level": "info", "message": "step 1 dup"}])
    assert len(db.logs) == 1

    # 产物路径防穿越
    with pytest.raises(DomainError):
        service.register_artifact(tid, app_id=10, artifact_kind="workspace_output", display_name="evil", relative_path="../secret")
    service.register_artifact(tid, app_id=10, artifact_kind="workspace_output", display_name="field.vtp", relative_path=f"Output/{tid}/field.vtp")

    # 用户取消后，下次进度上报立即回传 cancel_requested=True
    service.request_cancel_by_user(tid, user_id=2)
    prog2 = service.report_progress(tid, app_id=10, status="running", progress_percent=50, stage_label="求解中")
    assert prog2["cancel_requested"] is True

    detail = service.get_task_detail_for_user(tid, user_id=2)
    assert detail["artifacts"][0]["name"] == "field.vtp"

    service.complete_task(tid, app_id=10, result_summary={"ok": True})
    assert db.tasks[tid]["status"] == "succeeded"
    assert hash_secret("x") != "x"
