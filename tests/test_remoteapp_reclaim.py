"""No real portal, RDS logoff, or desktop is needed by these contract tests."""
import asyncio
from pathlib import Path
import sqlite3
import subprocess
import sys
from unittest.mock import AsyncMock

import pytest

from backend import monitor, remoteapp_reclaim as reclaim
from backend.resource_pool_service import ResourcePoolService


class LeaseDB:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.create_function("NOW", 0, lambda: "now")
        self.db.create_function("CONCAT", 2, lambda a, b: a + b)
        self.db.execute("""CREATE TABLE active_session (
            session_id TEXT, user_id INTEGER, app_id INTEGER,
            status TEXT, reclaim_reason TEXT, ended_at TEXT)""")
        self.db.execute("INSERT INTO active_session VALUES ('run',2,4,'active',NULL,NULL)")

    def execute_update(self, query, params):
        import re
        sql = re.sub(r"%\((\w+)\)s", r":\1", query.replace("<=>", "IS"))
        return self.db.execute(sql, params).rowcount

    def state(self):
        return self.db.execute("SELECT status, reclaim_reason, ended_at FROM active_session").fetchone()


@pytest.fixture
def managed(monkeypatch):
    wr = pytest.importorskip("backend.webrtc_router")
    hub = wr.WebRTCSignalingHub()
    db = LeaseDB()
    monkeypatch.setattr(wr, "signaling_hub", hub)
    monkeypatch.setattr(monitor, "db", db)
    binding = wr.StreamSessionBinding("run", 2, 4, "session_run", "CPU_WARP_SOFT",
        app_launch=dict(remoteapp_sidecar=True, sidecar_alias="portal-lab"), target_pid=42)
    hub.bind_session(binding)
    agent = AsyncMock()
    hub.register_agent(binding.agent_id, "", agent)
    assert not reclaim.mark_owned(db, binding, {})
    assert reclaim.mark_owned(db, binding, {"managed_reclaim_aliases": ["portal-lab"]})
    return db, binding, hub, agent


@pytest.mark.parametrize("reason", ["admin", "idle"])
def test_detach_and_stale_never_finish_a_managed_lease(managed, reason):
    db, binding, hub, agent = managed
    pool = ResourcePoolService(db=db)
    end = monitor.SessionEndRequest(session_id="run")
    asyncio.run(monitor.session_end(end))
    assert hub.get_session("run") is binding
    assert not pool._mark_session_reclaimed(session_id="run", reason="stale", ended_at="now")
    assert db.state() == ("active", "rds_owned", None)
    agent.close.assert_not_awaited()
    assert pool._mark_session_reclaimed(session_id="run", reason=reason, ended_at="now",
                                        target_status="reclaim_pending")
    assert asyncio.run(reclaim.request_termination("run"))
    agent.close.assert_awaited_once_with(code=4410, reason="rds_reclaim:42")
    asyncio.run(monitor.session_end(end))
    assert not pool._mark_session_reclaimed(session_id="run", reason="stale", ended_at="now")
    assert db.state() == ("reclaim_pending", "rds_" + reason, None)
    assert binding.terminating
    lease = dict(session_id="run", user_id=2, app_id=4, login_instance="one",
                 target_pid=42, owner_sid="owner")
    evidence = dict(lease, processes_empty=True, rds_absent=True)
    for field in evidence:
        with pytest.raises(ValueError):
            reclaim.confirm_departure(db, lease, {**evidence, field: False})
    assert not reclaim.confirm_departure(db, dict(lease, app_id=7), dict(evidence, app_id=7))
    assert reclaim.confirm_departure(db, lease, evidence)
    assert not reclaim.confirm_departure(db, lease, evidence)
    assert db.state() == ("reclaimed", "rds_" + reason, "now")


def test_agent_loss_or_replaced_scope_does_not_release(managed):
    db, binding, hub, agent = managed
    hub.unregister_agent(binding.agent_id, agent)
    assert not asyncio.run(reclaim.request_termination("run"))
    assert db.state() == ("active", "rds_owned", None)
    binding.agent_id = "shared"
    assert not asyncio.run(reclaim.request_termination("run"))
    agent.close.assert_not_awaited()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows framework compiler")
def test_disposable_job_cannot_be_enabled_for_normal_app(tmp_path):
    import os
    build = Path(__file__).resolve().parents[1] / "scripts/windows/build-published-launcher.ps1"
    exe = tmp_path / "FreeCAD-lab/bin/FreeCAD.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(build),
           "-Executable", str(exe), "-OutputDirectory", str(tmp_path), "-SupervisedReclaim"]
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    for alias, flags, ok in (("portal-safe", [], True), ("portal-bad", ["-DisposableJob"], False),
                              ("portal-test", ["-FreeCadPresentLab", "-DisposableJob"], True)):
        result = subprocess.run(cmd + ["-Alias", alias] + flags, capture_output=True, timeout=30, env=env)
        assert (result.returncode == 0) == ok, result.stderr
        if ok:
            binary = (tmp_path / (alias + ".exe")).read_bytes()
            assert (b"TerminateJobObject" in binary) == (alias == "portal-test")


def test_external_witness_is_required_before_releasing_capacity(managed, tmp_path, monkeypatch):
    import json
    import time
    from uuid import uuid4
    db, binding, hub, agent = managed
    sid = str(uuid4())
    hub.release_session('run')
    hub.unregister_agent(binding.agent_id)
    binding.session_id = sid
    binding.agent_id = 'session_' + sid
    hub.bind_session(binding)
    hub.register_agent(binding.agent_id, '', agent)
    db.db.execute("UPDATE active_session SET session_id=?, status='reclaim_pending', reclaim_reason='rds_idle'", (sid,))
    monkeypatch.setattr(db, 'execute_query', lambda sql: [dict(session_id=sid, user_id=2, app_id=4)], raising=False)
    monkeypatch.setattr(reclaim, 'PROOF_ROOT', tmp_path)
    assert asyncio.run(reclaim.request_termination(sid))
    assert not asyncio.run(reclaim.reconcile_departures())
    start = dict(session_id=sid, owner_sid='owner', login_instance='4/123', target_pid=42,
                 host='test-host', at=time.time() - 1, bound=True)
    end = dict(start, at=time.time(), processes_empty=True, rds_absent=True)
    (tmp_path / f'{sid}.start.json').write_text(json.dumps(start))
    proof = tmp_path / f'{sid}.end.json'
    for invalid in [dict(end, target_pid=43), dict(end, at=start['at']), dict(end, rds_absent=False),
                    dict(end, host='other'), dict(end, session_id=str(uuid4())), dict(end, login_instance='4/124')]:
        proof.write_text(json.dumps(invalid))
        assert not asyncio.run(reclaim.reconcile_departures())
        assert db.state()[0] == 'reclaim_pending' and hub.get_session(sid) is binding
    proof.write_text(json.dumps(end))
    assert asyncio.run(reclaim.reconcile_departures()) == 1
    assert db.state()[0] == 'reclaimed' and not hub.get_session(sid)
    assert not asyncio.run(reclaim.reconcile_departures())


@pytest.mark.parametrize('owner,explicit,expected', [(True, True, True), (False, True, False), (True, False, False)])
def test_only_current_owner_can_explicitly_end_supervised_app(managed, monkeypatch, owner, explicit, expected):
    from types import SimpleNamespace
    import json
    from backend import webrtc_router as wr
    db, binding, hub, agent = managed
    monkeypatch.setattr(wr, 'db', db)
    monkeypatch.setattr(wr, '_decode_ws_user', lambda _: SimpleNamespace(
        user_id=2 if owner else 9, username='fixture', is_admin=not owner))
    monkeypatch.setattr(wr, 'build_turn_ice_servers', lambda *args, **kwargs: [])
    agent.headers = {}
    sock = AsyncMock()
    sock.headers = {}
    msg = {'type': 'terminate_remoteapp'} if explicit else {'type': 'stop_session'}
    sock.receive_text.side_effect = [json.dumps(msg), wr.WebSocketDisconnect()]
    asyncio.run(wr.client_signaling_ws(sock, 'run', 'fixture'))
    assert binding.terminating is expected
    assert db.state() == (('reclaim_pending', 'rds_exit', None) if expected else ('active', 'rds_owned', None))
    assert all('terminate_remoteapp' not in call.args[0] for call in agent.send_text.await_args_list)
    if expected:
        agent.close.assert_awaited_once_with(code=4410, reason='rds_reclaim:42')
        sock.close.assert_awaited_once_with(code=4409, reason='reclaim_pending')
    else:
        agent.close.assert_not_awaited()


@pytest.mark.parametrize('reason', ['admin', 'idle', 'exit'])
def test_pending_reclaim_does_not_claim_capacity_is_free(monkeypatch, reason):
    import json
    from types import SimpleNamespace
    monkeypatch.setattr(monitor, 'db', SimpleNamespace(execute_query=lambda *args, **kwargs: {
        'reclaim_reason': 'rds_' + reason}))
    pending = monitor._get_reclaim_pending_reason('run', 2)
    response = monitor._reclaimed_response(pending)
    body = json.loads(response.body)
    assert response.status_code == 409 and body['reason'] == reason
    assert '尚未确认' in body['detail'] and body['code'] == 'session_reclaimed'
