"""Two-phase release of *opted in*, independently supervised RemoteApp seats.

The in-session Agent cannot witness its own RDS logoff. Only the trusted host
supervisor may complete a pending lease, never a browser beacon or a WS close.
No new HTTP endpoint and no executable or Windows user supplied by a client.
"""
import asyncio
import logging
import json
import time
from pathlib import Path
from uuid import UUID

logger = logging.getLogger(__name__)


def mark_owned(db, binding, cfg):
    alias = binding.app_launch.get("sidecar_alias")
    allowed = cfg.get("managed_reclaim_aliases")
    if (not isinstance(allowed, list) or not alias or alias not in allowed
            or not binding.app_launch.get("remoteapp_sidecar")
            or binding.agent_id != f"session_{binding.session_id}"):
        return False
    # Do this after all awaited launch work, before publishing the request.
    changed = db.execute_update(
        """UPDATE active_session SET reclaim_reason = 'rds_owned'
           WHERE session_id = %(sid)s AND user_id = %(uid)s AND app_id = %(aid)s
             AND status = 'active' AND reclaim_reason IS NULL""",
        {"sid": binding.session_id, "uid": binding.user_id, "aid": binding.app_id},
    )
    if changed != 1:
        raise RuntimeError("RemoteApp lease no longer available")
    binding.reclaim_owned = True
    return True


async def request_termination(session_id):
    """Called after the admin/idle compare-and-set. A send is NOT a release."""
    try:
        from backend.webrtc_router import signaling_hub as hub
    except ModuleNotFoundError as exc:
        if exc.name != "backend.webrtc_router":
            raise
        return False

    binding = hub.get_session(session_id)
    if (not binding or not getattr(binding, "reclaim_owned", False)
            or binding.agent_id != f"session_{session_id}"):
        return False
    binding.terminating = True
    async def close():
        async with binding.media_lock:
            if hub.get_session(session_id) is not binding:
                return False
            binding.start_message = {}
            conn = hub.resolve_agent(stream_agent_id=binding.agent_id)
            if not conn or not binding.target_pid:
                return False  # Register will retry, otherwise quarantine.
            # An RFC6455 control frame, not a JSON command forwarded from a tab.
            await conn.websocket.close(code=4410, reason=f"rds_reclaim:{binding.target_pid}")
            return True

    try:
        return await asyncio.wait_for(close(), 3)
    except Exception:
        logger.warning("RemoteApp 回收指令未确认，保留占用", exc_info=True)
        return False


def confirm_departure(db, lease, observed):
    """Host-only commit. An absent user process list alone is insufficient."""
    if (not isinstance(lease, dict) or not isinstance(observed, dict)
            or not all(lease.get(k) and lease[k] == observed.get(k) for k in
                       ("session_id", "app_id", "user_id", "login_instance", "owner_sid", "target_pid"))
            or observed.get("processes_empty") is not True
            or observed.get("rds_absent") is not True):
        raise ValueError("Missing or mismatched host departure evidence")
    return db.execute_update(
        """UPDATE active_session SET status = 'reclaimed', ended_at = NOW()
           WHERE session_id = %(session_id)s AND user_id = %(user_id)s AND app_id = %(app_id)s
             AND status = 'reclaim_pending' AND reclaim_reason IN ('rds_admin','rds_idle','rds_exit')""",
        {k: lease[k] for k in ("session_id", "app_id", "user_id")},
    ) == 1


# Local read-only mount from a trusted out-of-session supervisor. Never read
# evidence from the redirected user drive or accept a path from a browser.
PROOF_ROOT = Path("/run/portal-seat-proof")


def _read_proof(root, sid, phase):
    if str(UUID(sid)) != sid:
        raise ValueError("Expected canonical lease UUID")
    path = root / f"{sid}.{phase}.json"
    if path.is_symlink() or not path.is_file():
        return None
    with path.open("rb") as source:
        raw = source.read(4097)
    if len(raw) > 4096:
        raise ValueError("Oversized host evidence")
    return json.loads(raw)


async def reconcile_departures():
    """Only a pinned, authenticated launch and matching external witness can free a seat."""
    if PROOF_ROOT.is_symlink() or not PROOF_ROOT.is_dir():
        return 0
    from backend.monitor import db, _release_stream_session
    from backend.webrtc_router import signaling_hub as hub
    released = 0
    for row in db.execute_query(
        """SELECT session_id, user_id, app_id FROM active_session
           WHERE status='reclaim_pending' AND reclaim_reason IN ('rds_admin','rds_idle','rds_exit')"""
    ):
        sid = row["session_id"]
        binding = hub.get_session(sid)
        if (not binding or not binding.reclaim_owned or not binding.terminating
                or binding.agent_id != f"session_{sid}" or not binding.target_pid
                or binding.user_id != row["user_id"] or binding.app_id != row["app_id"]):
            continue
        try:
            start = _read_proof(PROOF_ROOT, sid, "start")
            end = _read_proof(PROOF_ROOT, sid, "end")
            if not isinstance(start, dict) or not isinstance(end, dict):
                continue
            if (start.get("bound") is not True or start.get("target_pid") != binding.target_pid
                    or start.get("session_id") != sid or end.get("session_id") != sid
                    or not isinstance(start.get("login_instance"), str)
                    or not isinstance(start.get("owner_sid"), str)
                    or not isinstance(start.get("host"), str) or not start["host"]
                    or start["host"] != end.get("host")
                    or not binding.created_at - 5 <= start["at"] < end["at"] <= time.time() + 5):
                continue
            # The host never dictates a portal user or application ID.
            lease = {**start, **row}
            observed = {**end, **row}
            async with binding.media_lock:
                if hub.get_session(sid) is not binding or not confirm_departure(db, lease, observed):
                    continue
            await _release_stream_session(sid)
            released += 1
        except (OSError, KeyError, ValueError, TypeError):
            logger.warning("宿主离席证据缺失或不匹配，继续保留席位")
    return released
