"""
WebRTC 3D 仿真流化信令路由、异构节点能力注册表与 Guacamole 自动回退
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import time
from dataclasses import dataclass, field
from typing import Any, Optional

import jwt
from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect, status

from backend.auth import JWT_ALGORITHM, JWT_SECRET, get_current_user, require_admin
from backend.config_loader import get_config
from backend.database import db
from backend.models import UserInfo

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/webrtc", tags=["webrtc"])
fallback_router = APIRouter(prefix="/api/remote-apps", tags=["remote-apps"])

TIER_GPU_HW_ZEROCOPY = "GPU_HW_ZEROCOPY"
TIER_GPU_RENDER_CPU_ENC = "GPU_RENDER_CPU_ENC"
TIER_CPU_WARP_SOFT = "CPU_WARP_SOFT"
TIER_GUACAMOLE_FALLBACK = "GUACAMOLE_RDP_FALLBACK"

TIER_RANK = {
    TIER_GPU_HW_ZEROCOPY: 0,
    TIER_GPU_RENDER_CPU_ENC: 1,
    TIER_CPU_WARP_SOFT: 2,
    TIER_GUACAMOLE_FALLBACK: 3,
}


def _webrtc_config() -> dict[str, Any]:
    return dict(get_config().get("webrtc") or {})


def _is_valid_sidecar_alias(alias: str) -> bool:
    return bool(re.fullmatch(r"portal-[a-z0-9][a-z0-9-]{0,47}", str(alias or "")))


def managed_remoteapp_alias(remote_app: str, cfg: dict[str, Any]) -> str | None:
    """Resolve only administrator-published aliases, never an executable or request path."""
    if cfg.get("remoteapp_sidecar_enabled") is not True:
        return None
    alias_map = cfg.get("sidecar_alias_map")
    if isinstance(alias_map, dict):
        mapped = alias_map.get(remote_app)
        if isinstance(mapped, str) and _is_valid_sidecar_alias(mapped):
            return mapped
    if remote_app == "||portal-freecad":
        return "portal-freecad"
    aliases = cfg.get("remoteapp_sidecar_aliases", [])
    if not isinstance(aliases, list) or not re.fullmatch(r"\|\|portal-[a-z0-9][a-z0-9-]{0,47}", remote_app):
        return None
    alias = remote_app[2:]
    return alias if alias in aliases else None


def is_sidecar_mapped_alias(remote_app: str, cfg: dict[str, Any]) -> str | None:
    """Return companion wrapper alias when mapped separately from the native RemoteApp."""
    if cfg.get("remoteapp_sidecar_enabled") is not True:
        return None
    alias_map = cfg.get("sidecar_alias_map")
    if not isinstance(alias_map, dict):
        return None
    mapped = alias_map.get(remote_app)
    if isinstance(mapped, str) and _is_valid_sidecar_alias(mapped) and f"||{mapped}" != remote_app:
        return mapped
    return None


def build_turn_ice_servers(
    user_id: int,
    config: dict[str, Any] | None = None,
    public_host: str | None = None,
) -> list[dict[str, Any]]:
    """按 TURN REST API (RFC 5389 / coturn --use-auth-secret) 签发临时 ICE 配置。"""
    cfg = config if config is not None else _webrtc_config()
    host_override = (public_host or "").strip()

    def _rewrite(raw_url: str) -> str:
        url = raw_url.strip()
        if host_override and ":coturn:" in url:
            return url.replace(":coturn:", f":{host_override}:", 1)
        return url

    servers: list[dict[str, Any]] = []
    for stun_url in cfg.get("stun_urls") or []:
        url = _rewrite(str(stun_url))
        if url:
            servers.append({"urls": url})

    turn_urls = [_rewrite(str(u)) for u in (cfg.get("turn_urls") or []) if str(u).strip()]
    turn_secret = str(cfg.get("turn_secret") or "").strip()
    ttl = max(60, int(cfg.get("turn_ttl_seconds") or 3600))
    if turn_urls and turn_secret:
        expiry = int(time.time()) + ttl
        username = f"{expiry}:portal_u{user_id}"
        digest = hmac.new(
            turn_secret.encode("utf-8"),
            username.encode("utf-8"),
            hashlib.sha1,
        ).digest()
        credential = base64.b64encode(digest).decode("ascii")
        for turn_url in turn_urls:
            servers.append(
                {
                    "urls": turn_url,
                    "username": username,
                    "credential": credential,
                }
            )
    return servers


def compute_node_effective_tier(capabilities: dict[str, Any] | None) -> str:
    """根据节点上报的 GPU / NVENC / CPU 能力实时判定有效最高运行档位。"""
    if not capabilities:
        return TIER_CPU_WARP_SOFT
    adapters = capabilities.get("gpu_adapters") or []
    has_hw_gpu = False
    has_hw_encoder_slot = False
    for adapter in adapters:
        if not isinstance(adapter, dict):
            continue
        if adapter.get("is_software"):
            continue
        has_hw_gpu = True
        hw_encoders = adapter.get("hw_encoders") or []
        max_sessions = int(adapter.get("nvenc_max_sessions") or 0)
        active_sessions = int(adapter.get("nvenc_active_sessions") or 0)
        if hw_encoders and (max_sessions <= 0 or active_sessions < max_sessions):
            has_hw_encoder_slot = True
    if has_hw_gpu and has_hw_encoder_slot:
        return TIER_GPU_HW_ZEROCOPY
    if has_hw_gpu:
        return TIER_GPU_RENDER_CPU_ENC
    declared = str(capabilities.get("max_tier") or "").strip()
    if declared in TIER_RANK:
        return declared
    return TIER_CPU_WARP_SOFT


def score_member_for_gpu_policy(gpu_policy: str, effective_tier: str, cpu_usage_percent: float = 0.0) -> tuple[bool, int, int]:
    """
    依据应用 gpu_policy 对候选节点评分。
    返回 (is_eligible, tier_priority, load_bucket)。
    """
    policy = (gpu_policy or "preferred").strip().lower()
    tier = effective_tier if effective_tier in TIER_RANK else TIER_CPU_WARP_SOFT
    load_bucket = int(max(0.0, min(100.0, float(cpu_usage_percent or 0.0))) // 10)

    if policy == "required":
        if tier not in (TIER_GPU_HW_ZEROCOPY, TIER_GPU_RENDER_CPU_ENC):
            return (False, 99, load_bucket)
        return (True, 0 if tier == TIER_GPU_HW_ZEROCOPY else 1, load_bucket)

    if policy == "none":
        # 纯 CPU 优先，把 GPU 节点留给重度 3D 应用
        order = {
            TIER_CPU_WARP_SOFT: 0,
            TIER_GPU_RENDER_CPU_ENC: 1,
            TIER_GPU_HW_ZEROCOPY: 2,
            TIER_GUACAMOLE_FALLBACK: 3,
        }
        return (True, order.get(tier, 2), load_bucket)

    # preferred (默认): GPU硬编 > GPU渲染+软编 > 纯CPU WARP/Mesa 软渲染
    return (True, TIER_RANK.get(tier, 2), load_bucket)


@dataclass
class AgentConnection:
    agent_id: str
    hostname: str
    websocket: WebSocket
    capabilities: dict[str, Any] = field(default_factory=dict)
    connected_at: float = field(default_factory=time.time)
    last_heartbeat: float = field(default_factory=time.time)

    @property
    def effective_tier(self) -> str:
        return compute_node_effective_tier(self.capabilities)


@dataclass
class StreamSessionBinding:
    session_id: str
    user_id: int
    app_id: int
    agent_id: str
    tier: str
    policy: dict[str, Any] = field(default_factory=dict)
    app_launch: dict[str, Any] = field(default_factory=dict)
    client_ws: Optional[WebSocket] = None
    created_at: float = field(default_factory=time.time)
    remoteapp_url: str = ""
    rdp_active: bool = False
    start_message: dict[str, Any] = field(default_factory=dict)
    bootstrap_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    media_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    target_pid: int | None = None
    reclaim_owned: bool = False
    terminating: bool = False


class WebRTCSignalingHub:
    """内存信令交换中心：管理在线流化 Agent、会话路由与浏览器/Agent 双向消息转发。"""

    def __init__(self) -> None:
        self._agents: dict[str, AgentConnection] = {}
        self._hostname_to_agent: dict[str, str] = {}
        self._sessions: dict[str, StreamSessionBinding] = {}

    def register_agent(self, agent_id: str, hostname: str, websocket: WebSocket, capabilities: dict[str, Any] | None = None) -> AgentConnection:
        conn = AgentConnection(
            agent_id=agent_id,
            hostname=hostname,
            websocket=websocket,
            capabilities=dict(capabilities or {}),
        )
        self._agents[agent_id] = conn
        if hostname:
            self._hostname_to_agent[hostname.strip().lower()] = agent_id
        return conn

    def unregister_agent(self, agent_id: str, websocket: WebSocket | None = None) -> None:
        existing = self._agents.get(agent_id)
        if not existing:
            return
        if websocket is not None and existing.websocket is not websocket:
            return
        self._agents.pop(agent_id, None)
        host_key = existing.hostname.strip().lower()
        if host_key and self._hostname_to_agent.get(host_key) == agent_id:
            self._hostname_to_agent.pop(host_key, None)

    def update_agent_capabilities(self, agent_id: str, capabilities: dict[str, Any]) -> None:
        conn = self._agents.get(agent_id)
        if not conn:
            return
        conn.capabilities = dict(capabilities or {})
        conn.last_heartbeat = time.time()

    def resolve_agent(self, *, stream_agent_id: str | None = None, hostname: str | None = None) -> AgentConnection | None:
        if stream_agent_id:
            conn = self._agents.get(stream_agent_id.strip())
            if conn:
                return conn
        if hostname:
            mapped_id = self._hostname_to_agent.get(hostname.strip().lower())
            if mapped_id:
                return self._agents.get(mapped_id)
        return None

    def list_online_agents(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for conn in self._agents.values():
            items.append(
                {
                    "agent_id": conn.agent_id,
                    "hostname": conn.hostname,
                    "effective_tier": conn.effective_tier,
                    "capabilities": conn.capabilities,
                    "connected_at": conn.connected_at,
                    "last_heartbeat": conn.last_heartbeat,
                }
            )
        return items

    def bind_session(self, binding: StreamSessionBinding) -> None:
        self._sessions[binding.session_id] = binding

    def get_session(self, session_id: str) -> StreamSessionBinding | None:
        return self._sessions.get(session_id)

    def release_session(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    async def send_to_agent(self, agent_id: str, payload: dict[str, Any]) -> bool:
        conn = self._agents.get(agent_id)
        if not conn:
            return False
        try:
            await conn.websocket.send_text(json.dumps(payload, ensure_ascii=False))
            return True
        except Exception:
            logger.warning("向流化 Agent 发送消息失败: agent_id=%s", agent_id, exc_info=True)
            return False

    async def send_to_client(self, session_id: str, payload: dict[str, Any]) -> bool:
        binding = self._sessions.get(session_id)
        if not binding or not binding.client_ws:
            return False
        try:
            await binding.client_ws.send_text(json.dumps(payload, ensure_ascii=False))
            return True
        except Exception:
            logger.warning("向浏览器客户端发送信令失败: session_id=%s", session_id, exc_info=True)
            return False


signaling_hub = WebRTCSignalingHub()


def _decode_ws_user(token: str) -> UserInfo:
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "缺少认证令牌")
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        return UserInfo(
            user_id=payload["user_id"],
            username=payload["username"],
            display_name=payload.get("display_name", ""),
            is_admin=payload.get("is_admin", False),
        )
    except Exception as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "认证令牌无效或已过期") from exc


def _persist_session_tier(session_id: str, tier: str, engine: str | None = None) -> None:
    try:
        if engine:
            db.execute_update(
                """
                UPDATE active_session
                SET active_engine = %(engine)s, active_tier = %(tier)s
                WHERE session_id = %(sid)s
                """,
                {"engine": engine, "tier": tier, "sid": session_id},
            )
        else:
            db.execute_update(
                """
                UPDATE active_session
                SET active_tier = %(tier)s
                WHERE session_id = %(sid)s
                """,
                {"tier": tier, "sid": session_id},
            )
    except Exception:
        logger.warning("更新 active_session 档位失败: session_id=%s tier=%s", session_id, tier, exc_info=True)


@router.get("/agents")
def list_webrtc_agents(admin: UserInfo = Depends(require_admin)):
    """管理员查看当前在线的 WebRTC 流化节点及硬件档位。"""
    return {"agents": signaling_hub.list_online_agents()}


def _extract_host_without_port(raw_host: str) -> str:
    host = (raw_host or "").strip()
    if not host:
        return ""
    if host.startswith("["):
        end = host.find("]")
        return host[1:end] if end > 0 else host
    return host.split(":", 1)[0]


@router.get("/sessions/{session_id}/bootstrap")
async def get_session_bootstrap(session_id: str, request: Request, user: UserInfo = Depends(get_current_user)):
    """前端 stream.html 获取当前流化会话元数据、ICE 服务器与策略配置。"""
    binding = signaling_hub.get_session(session_id)
    if not binding or (binding.user_id != user.user_id and not user.is_admin):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "流化会话不存在或已过期")
    cfg = _webrtc_config()
    if binding.app_launch.get("remoteapp_sidecar"):
        async with binding.bootstrap_lock:
            if binding.terminating or signaling_hub.get_session(session_id) is not binding:
                raise HTTPException(404, "流化会话已结束")
            if not binding.remoteapp_url:
                from backend.router import _build_all_connections_with_errors, guac_service
                from backend.drive_quota import DRIVE_BASE
                alias = binding.app_launch.get("sidecar_alias")
                if alias and managed_remoteapp_alias(binding.app_launch.get("remote_app", ""), cfg) != alias:
                    raise HTTPException(409, "RemoteApp 启动器配置已变化，请重新启动")
                connections, errors = _build_all_connections_with_errors(binding.user_id)
                connection_name = str(binding.app_launch.get("sidecar_connection_name") or f"app_{binding.app_id}")
                if connection_name not in connections:
                    connection_name = f"app_{binding.app_id}"
                if connection_name not in connections:
                    raise HTTPException(409, errors.get(connection_name, "RemoteApp 连接不可用"))
                host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
                scheme = request.headers.get("x-forwarded-proto", "http")
                url = await guac_service.launch_connection(
                    username=f"portal_u{binding.user_id}", connections=connections,
                    target_connection_name=connection_name,
                    external_url=f"{scheme}://{host}/guacamole" if host else "",
                )
                if signaling_hub.get_session(session_id) is not binding:
                    raise HTTPException(404, "流化会话已结束")
                expiry = int(time.time()) + 300
                worker_token = jwt.encode({
                    "aud": "portal-stream-worker", "sid": session_id,
                    "user_id": binding.user_id, "app_id": binding.app_id,
                    "agent_id": binding.agent_id, "exp": int(time.time()) + 8 * 3600,
                }, JWT_SECRET, algorithm=JWT_ALGORITHM)
                directory = Path(DRIVE_BASE) / f"portal_u{binding.user_id}" / ".portal-stream"
                if alias and alias != "portal-freecad":
                    directory /= alias
                directory.mkdir(parents=True, exist_ok=True)
                target = directory / f"{session_id}.request"
                temporary = directory / f"{session_id}.tmp"
                from backend.remoteapp_reclaim import mark_owned
                mark_owned(db, binding, cfg)
                temporary.write_text(f"{session_id}\n{worker_token}\n{expiry}\n", encoding="utf-8")
                os.replace(temporary, target)
                binding.remoteapp_url = url
    public_host = _extract_host_without_port(request.headers.get("x-forwarded-host") or request.headers.get("host", ""))
    return {
        "session_id": binding.session_id,
        "app_id": binding.app_id,
        "agent_id": binding.agent_id,
        "tier": binding.tier,
        "ice_timeout_seconds": 45 if binding.remoteapp_url else int(cfg.get("ice_timeout_seconds") or 5),
        "remoteapp_url": binding.remoteapp_url,
        "target_pid": binding.target_pid,
        "rdp_active": binding.rdp_active,
        "ice_servers": build_turn_ice_servers(user.user_id, cfg, public_host=public_host),
        "policy": binding.policy,
        "app_launch": {
            "app_name": binding.app_launch.get("app_name", ""),
            "allow_guac_fallback": bool(binding.app_launch.get("allow_guac_fallback", True)),
        },
    }


@router.websocket("/ws/agent")
async def agent_signaling_ws(
    websocket: WebSocket,
    agent_id: str = Query(..., min_length=1, max_length=64),
    hostname: str = Query(default="", max_length=255),
    token: str = Query(default=""),
):
    """Windows / Linux 流化节点 Agent 常驻信令与能力上报通道。"""
    expected_token = str(_webrtc_config().get("agent_ws_token") or "").strip()
    provided_token = token or websocket.headers.get("x-stream-agent-token", "")
    scoped_binding = None
    if agent_id.startswith("session_"):
        try:
            claims = jwt.decode(provided_token, JWT_SECRET, algorithms=[JWT_ALGORITHM], audience="portal-stream-worker")
            scoped_binding = signaling_hub.get_session(str(claims["sid"]))
            if (not scoped_binding or not scoped_binding.app_launch.get("remoteapp_sidecar")
                or scoped_binding.agent_id != agent_id or claims.get("agent_id") != agent_id
                or claims.get("user_id") != scoped_binding.user_id
                or claims.get("app_id") != scoped_binding.app_id):
                raise ValueError("worker scope mismatch")
        except (jwt.PyJWTError, KeyError, ValueError):
            await websocket.close(code=4401, reason="invalid_worker_token")
            return
    elif expected_token and not hmac.compare_digest(provided_token, expected_token):
        await websocket.close(code=4401, reason="invalid_agent_token")
        return

    await websocket.accept()
    signaling_hub.register_agent(agent_id=agent_id, hostname="" if scoped_binding else hostname, websocket=websocket)
    logger.info("WebRTC 流化节点已上线: agent_id=%s hostname=%s", agent_id, hostname)

    try:
        while True:
            raw = await websocket.receive_text()
            current_agent = signaling_hub.resolve_agent(stream_agent_id=agent_id)
            if not current_agent or current_agent.websocket is not websocket:
                await websocket.close(code=4409, reason="agent_replaced")
                return
            if scoped_binding and signaling_hub.get_session(scoped_binding.session_id) is not scoped_binding:
                await websocket.close(code=4409, reason="session_closed")
                return
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            msg_type = str(msg.get("type") or "").strip()

            if msg_type in ("register", "heartbeat", "capabilities"):
                caps = msg.get("capabilities") or {}
                signaling_hub.update_agent_capabilities(agent_id, caps)
                await websocket.send_text(json.dumps({"type": "heartbeat_ack", "ts": int(time.time())}))
                if msg_type == "register" and scoped_binding:
                    if msg.get("session_scope") != scoped_binding.session_id:
                        await websocket.close(code=4403, reason="worker_scope_mismatch")
                        return
                    try:
                        target_pid = int(msg.get("target_pid") or 0)
                    except (ValueError, TypeError):
                        target_pid = 0
                    if target_pid <= 0:
                        await websocket.close(code=4403, reason="worker_target_missing")
                        return
                    async with scoped_binding.media_lock:
                        current_agent = signaling_hub.resolve_agent(stream_agent_id=agent_id)
                        if not current_agent or current_agent.websocket is not websocket:
                            await websocket.close(code=4409, reason="agent_replaced")
                            return
                        if (scoped_binding.reclaim_owned and scoped_binding.target_pid is not None
                                and scoped_binding.target_pid != target_pid):
                            await websocket.close(code=4403, reason="worker_target_changed")
                            return
                        scoped_binding.target_pid = target_pid
                        if scoped_binding.terminating:
                            await websocket.close(code=4410, reason=f"rds_reclaim:{target_pid}")
                            return
                        if (signaling_hub.get_session(scoped_binding.session_id) is scoped_binding
                            and scoped_binding.client_ws is not None
                            and scoped_binding.start_message and not scoped_binding.rdp_active):
                            await websocket.send_text(json.dumps(scoped_binding.start_message))
                continue

            sid = str(msg.get("session_id") or "").strip()
            if scoped_binding and sid != scoped_binding.session_id:
                continue
            binding = signaling_hub.get_session(sid)
            if not binding or binding.agent_id != agent_id or binding.rdp_active:
                continue

            if (msg_type == "session_closed" and msg.get("reason") == "application_exited"
                    and scoped_binding is binding and binding.reclaim_owned and binding.target_pid):
                binding.terminating = True
                db.execute_update(
                    """UPDATE active_session SET status='reclaim_pending', reclaim_reason='rds_exit'
                       WHERE session_id=%(sid)s AND status='active' AND reclaim_reason='rds_owned'""",
                    {"sid": sid},
                )
            if msg_type == "tier_changed":
                new_tier = str(msg.get("to_tier") or "").strip()
                binding = signaling_hub.get_session(sid)
                if binding and new_tier:
                    binding.tier = new_tier
                    _persist_session_tier(sid, new_tier)
                await signaling_hub.send_to_client(sid, msg)
            elif msg_type in ("offer", "ice_candidate", "session_ready", "session_closed", "error", "file_output_created"):
                await signaling_hub.send_to_client(sid, msg)
    except WebSocketDisconnect:
        logger.info("WebRTC 流化节点断开: agent_id=%s", agent_id)
    finally:
        signaling_hub.unregister_agent(agent_id, websocket=websocket)


@router.websocket("/ws/client")
async def client_signaling_ws(
    websocket: WebSocket,
    session_id: str = Query(..., min_length=1, max_length=64),
    token: str = Query(...),
    client_profile: str = Query(default="", max_length=16),
    client_cpu_only: str = Query(default="", max_length=8),
):
    """浏览器端 stream.html 信令通道：转发 SDP Answer / ICE Candidate / 控制指令至对应节点 Agent。"""
    try:
        user = _decode_ws_user(token)
    except HTTPException:
        await websocket.close(code=4401, reason="unauthorized")
        return

    binding = signaling_hub.get_session(session_id)
    if not binding or (binding.user_id != user.user_id and not user.is_admin):
        await websocket.close(code=4404, reason="session_not_found")
        return

    if binding.rdp_active:
        await websocket.close(code=4409, reason="rdp_active")
        return

    await websocket.accept()
    try:
        async with binding.media_lock:
            if binding.terminating or signaling_hub.get_session(session_id) is not binding or binding.rdp_active:
                await websocket.close(code=4409, reason="session_closed_or_rdp_active")
                return
            binding.client_ws = websocket
            cfg = _webrtc_config()
            client_host = _extract_host_without_port(websocket.headers.get("x-forwarded-host") or websocket.headers.get("host", ""))
            client_ice_servers = build_turn_ice_servers(user.user_id, cfg, public_host=client_host)
            agent_conn = signaling_hub.resolve_agent(stream_agent_id=binding.agent_id)
            agent_host = _extract_host_without_port(
                (agent_conn.websocket.headers.get("x-forwarded-host") or agent_conn.websocket.headers.get("host", ""))
                if agent_conn is not None
                else client_host
            )
            agent_ice_servers = build_turn_ice_servers(user.user_id, cfg, public_host=agent_host)

            await websocket.send_text(
                json.dumps(
                    {
                        "type": "session_init",
                        **({"supervised_exit": True} if binding.reclaim_owned and binding.user_id == user.user_id else {}),
                        "session_id": binding.session_id,
                        "tier": binding.tier,
                        "ice_servers": client_ice_servers,
                        "policy": binding.policy,
                    },
                    ensure_ascii=False,
                )
            )

            # 通知节点 Agent：浏览器已就绪，触发创建 PeerConnection 并发送 SDP Offer
            client_hints: dict[str, Any] = {}
            norm_profile = client_profile.strip().lower()
            if norm_profile in ("baseline", "main", "high"):
                client_hints["profile"] = norm_profile
            norm_cpu = client_cpu_only.strip().lower()
            if norm_cpu in ("1", "true", "yes"):
                client_hints["cpu_only"] = True
            elif norm_cpu in ("0", "false", "no"):
                client_hints["cpu_only"] = False
            binding.start_message = {
                    "type": "start_session",
                    "session_id": binding.session_id,
                    "user_id": binding.user_id,
                    "username": user.username,
                    "ice_servers": agent_ice_servers,
                    "policy": binding.policy,
                    "app_launch": binding.app_launch,
                    **({"client_hints": client_hints} if client_hints else {}),
            }
            sent = await signaling_hub.send_to_agent(binding.agent_id, binding.start_message)
            if not sent and not binding.app_launch.get("remoteapp_sidecar"):
                await websocket.send_text(
                    json.dumps(
                        {
                            "type": "error",
                            "session_id": binding.session_id,
                            "code": "agent_offline",
                            "message": "流化节点离线，正在尝试回退",
                        },
                        ensure_ascii=False,
                    )
                )

        while True:
            raw = await websocket.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            # Unlike a close beacon this is an explicit action on the current,
            # authenticated owner socket. Never forward this message to the worker.
            if msg == {"type": "terminate_remoteapp"} and binding.reclaim_owned:
                from backend.remoteapp_reclaim import request_termination
                async with binding.media_lock:
                    if (binding.user_id != user.user_id or binding.terminating or binding.rdp_active
                            or binding.client_ws is not websocket or not binding.target_pid
                            or binding.agent_id != f"session_{session_id}"
                            or signaling_hub.get_session(session_id) is not binding):
                        return
                    changed = db.execute_update(
                        """UPDATE active_session SET status='reclaim_pending', reclaim_reason='rds_exit'
                           WHERE session_id=%(sid)s AND user_id=%(uid)s AND app_id=%(aid)s
                             AND status='active' AND reclaim_reason='rds_owned'""",
                        {"sid": session_id, "uid": user.user_id, "aid": binding.app_id},
                    )
                    if changed != 1:
                        return
                    binding.terminating = True
                await request_termination(session_id)
                await websocket.close(code=4409, reason="reclaim_pending")
                return
            if not isinstance(msg, dict) or msg.get("type") not in ("answer", "ice_candidate"):
                continue
            async with binding.media_lock:
                if (binding.terminating or binding.client_ws is not websocket or binding.rdp_active
                    or signaling_hub.get_session(session_id) is not binding):
                    return
                msg["session_id"] = binding.session_id
                await signaling_hub.send_to_agent(binding.agent_id, msg)
    except WebSocketDisconnect:
        pass
    finally:
        async with binding.media_lock:
            if (signaling_hub.get_session(session_id) is binding
                and binding.client_ws is websocket):
                binding.client_ws = None
                binding.start_message = {}
                if not binding.terminating:
                    await signaling_hub.send_to_agent(
                        binding.agent_id,
                        {"type": "stop_session", "session_id": binding.session_id},
                    )


@fallback_router.post("/sessions/{session_id}/fallback-guacamole")
async def fallback_session_to_guacamole(
    session_id: str,
    request: Request,
    user: UserInfo = Depends(get_current_user),
):
    """WebRTC ICE 建连超时或节点异常时，复用同一 active_session 透明回退到 Guacamole RDP。"""
    row = db.execute_query(
        """
        SELECT s.session_id, s.user_id, s.app_id, a.allow_guac_fallback
        FROM active_session s
        JOIN remote_app a ON a.id = s.app_id
        WHERE s.session_id = %(sid)s AND s.status = 'active'
        LIMIT 1
        """,
        {"sid": session_id},
        fetch_one=True,
    )
    if not row or (int(row["user_id"]) != user.user_id and not user.is_admin):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "活跃会话不存在")
    if not bool(row.get("allow_guac_fallback", 1)):
        raise HTTPException(status.HTTP_409_CONFLICT, "该应用已禁用 Guacamole 自动回退")

    binding = signaling_hub.get_session(session_id)
    if binding and binding.remoteapp_url:
        async with binding.media_lock:
            if binding.terminating or signaling_hub.get_session(session_id) is not binding:
                raise HTTPException(404, "流化会话已结束")
            binding.rdp_active = True
            await signaling_hub.send_to_agent(binding.agent_id, {"type": "stop_session", "session_id": session_id})
        _persist_session_tier(session_id, TIER_GUACAMOLE_FALLBACK, engine="guacamole")
        return {"status": "fallback", "session_id": session_id,
                "active_engine": "guacamole", "active_tier": TIER_GUACAMOLE_FALLBACK,
                "reuse_remoteapp": True, "redirect_url": binding.remoteapp_url}

    from backend.router import _build_all_connections_with_errors, guac_service

    app_id = int(row["app_id"])
    connection_name = f"app_{app_id}"
    connections, connection_errors = _build_all_connections_with_errors(user.user_id)
    if connection_name not in connections:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            connection_errors.get(connection_name, "无法构建 Guacamole 回退连接"),
        )

    host = request.headers.get("host") or request.headers.get("x-forwarded-host", "")
    scheme = request.headers.get("x-forwarded-proto", "http")
    dynamic_external_url = f"{scheme}://{host}/guacamole" if host else ""
    guac_username = f"portal_u{user.user_id}"

    try:
        redirect_url = await guac_service.launch_connection(
            username=guac_username,
            connections=connections,
            target_connection_name=connection_name,
            external_url=dynamic_external_url,
        )
    except Exception as exc:
        logger.exception("WebRTC 回退 Guacamole 失败: session_id=%s", session_id)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Guacamole 回退服务暂不可用") from exc

    _persist_session_tier(session_id, TIER_GUACAMOLE_FALLBACK, engine="guacamole")
    binding = signaling_hub.get_session(session_id)
    if binding:
        await signaling_hub.send_to_agent(
            binding.agent_id, {"type": "stop_session", "session_id": session_id}
        )
    signaling_hub.release_session(session_id)

    return {
        "status": "fallback",
        "session_id": session_id,
        "active_engine": "guacamole",
        "active_tier": TIER_GUACAMOLE_FALLBACK,
        "redirect_url": redirect_url,
        "connection_name": connection_name,
    }
