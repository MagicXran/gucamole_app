"""内部固定端口 VNC / SSH 路由注册表与 TCP 流转发器。

设计目的（遵循 P4 多标签连续性）：
guacd 始终连接本代理的固定地址与槽位端口，容器启停产生的动态 IP/端口仅更新本路由表，
避免改写 per-user Guacamole token_cache 导致同用户其他在线标签页被踢下线。
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
from dataclasses import dataclass
from threading import Lock

logger = logging.getLogger(__name__)

VNC_PROXY_BASE_PORT = 15900
SSH_PROXY_BASE_PORT = 15200
FIXED_PROXY_SLOT_COUNT = 16


@dataclass(frozen=True)
class UpstreamTarget:
    host: str
    port: int
    container_name: str = ""
    route_key: str = ""
    owner_token: str = ""


class ProxySlotConflictError(RuntimeError):
    """固定槽位端口已被其他活跃应用会话占用，拒绝覆盖以防串线劫持。"""


def compute_fixed_proxy_slot(user_id: int, app_id: int, *, total_slots: int = FIXED_PROXY_SLOT_COUNT) -> int:
    """为 (user_id, app_id) 分配确定性槽位编号 (1..total_slots)。"""
    slots = max(1, int(total_slots))
    return 1 + ((int(user_id) * 31 + int(app_id)) % slots)


def fixed_proxy_port(protocol: str, user_id: int, app_id: int) -> int:
    slot = compute_fixed_proxy_slot(user_id, app_id)
    base = SSH_PROXY_BASE_PORT if str(protocol).lower() == "ssh" else VNC_PROXY_BASE_PORT
    return base + slot


def derive_linux_session_password(secret: str, user_id: int, app_id: int) -> str:
    """生成稳定且不可猜测的 12 位 VNC/SSH 会话密码（不随容器重启变化以保持 P4 token 复用）。"""
    msg = f"linux-slot-pw-v1:{int(user_id)}:{int(app_id)}".encode("utf-8")
    return hmac.new(str(secret).encode("utf-8"), msg, hashlib.sha256).hexdigest()[:12]


class FixedRouteProxyRegistry:
    """线程安全的 (user_id, app_id) 与固定槽位端口 -> 动态容器端点映射表。"""

    def __init__(self) -> None:
        self._lock = Lock()
        self._routes: dict[str, UpstreamTarget] = {}
        self._port_routes: dict[int, UpstreamTarget] = {}

    @staticmethod
    def build_route_key(user_id: int, app_id: int) -> str:
        return f"u{int(user_id)}_app{int(app_id)}"

    def register(
        self,
        user_id: int,
        app_id: int,
        host: str,
        port: int,
        *,
        container_name: str = "",
        protocol: str = "vnc",
        owner_token: str = "",
    ) -> str:
        key = self.build_route_key(user_id, app_id)
        if port < 1 or port > 65535:
            raise ValueError("upstream port must be in 1..65535")
        target = UpstreamTarget(
            host=host,
            port=int(port),
            container_name=container_name,
            route_key=key,
            owner_token=owner_token,
        )
        listen_port = fixed_proxy_port(protocol, user_id, app_id)
        with self._lock:
            existing = self._port_routes.get(listen_port)
            if existing is not None and existing.route_key and existing.route_key != key:
                raise ProxySlotConflictError(
                    f"固定代理槽位端口 {listen_port} 已被 {existing.route_key} 占用，拒绝为 {key} 覆盖"
                )
            self._routes[key] = target
            self._port_routes[listen_port] = target
        return key

    def resolve(self, route_key: str) -> UpstreamTarget | None:
        with self._lock:
            return self._routes.get(route_key)

    def resolve_by_port(self, listen_port: int) -> UpstreamTarget | None:
        with self._lock:
            return self._port_routes.get(int(listen_port))

    def remove(
        self,
        user_id: int,
        app_id: int,
        *,
        protocol: str | None = None,
        expected_owner: str | None = None,
    ) -> UpstreamTarget | None:
        key = self.build_route_key(user_id, app_id)
        with self._lock:
            current = self._routes.get(key)
            if expected_owner is not None and current is not None and current.owner_token != expected_owner:
                return None
            removed = self._routes.pop(key, None)
            ports = (
                [fixed_proxy_port(protocol, user_id, app_id)]
                if protocol is not None
                else [fixed_proxy_port("vnc", user_id, app_id), fixed_proxy_port("ssh", user_id, app_id)]
            )
            for p in ports:
                p_cur = self._port_routes.get(p)
                if p_cur is not None and p_cur.route_key == key:
                    if expected_owner is None or p_cur.owner_token == expected_owner:
                        self._port_routes.pop(p, None)
            return removed

    def snapshot(self) -> dict[str, UpstreamTarget]:
        with self._lock:
            return dict(self._routes)


async def _pipe_stream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            chunk = await reader.read(65536)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
    except (ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
        pass
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


async def relay_tcp_connection(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    target: UpstreamTarget,
) -> None:
    """将固定入口 TCP 连接双向透传至目标容器 VNC/SSH 端口。"""
    upstream_reader, upstream_writer = await asyncio.open_connection(target.host, target.port)
    await asyncio.gather(
        _pipe_stream(client_reader, upstream_writer),
        _pipe_stream(upstream_reader, client_writer),
    )


class FixedSlotProxyManager:
    """在 portal-backend 内部监听固定 VNC/SSH 槽位端口，供 guacd 稳定直连。"""

    def __init__(self, registry: FixedRouteProxyRegistry, *, slot_count: int = FIXED_PROXY_SLOT_COUNT):
        self._registry = registry
        self._slot_count = max(1, int(slot_count))
        self._servers: list[asyncio.AbstractServer] = []

    async def start(self, host: str = "0.0.0.0") -> None:
        if self._servers:
            return
        ports = [VNC_PROXY_BASE_PORT + s for s in range(1, self._slot_count + 1)] + [
            SSH_PROXY_BASE_PORT + s for s in range(1, self._slot_count + 1)
        ]
        for listen_port in ports:
            async def _handle(
                reader: asyncio.StreamReader,
                writer: asyncio.StreamWriter,
                p: int = listen_port,
            ) -> None:
                target = self._registry.resolve_by_port(p)
                if target is None:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except Exception:
                        pass
                    return
                try:
                    await relay_tcp_connection(reader, writer, target)
                except Exception as exc:
                    logger.debug("固定槽位代理转发结束 port=%s err=%s", p, exc)
                    try:
                        writer.close()
                        await writer.wait_closed()
                    except Exception:
                        pass

            try:
                srv = await asyncio.start_server(_handle, host=host, port=listen_port)
                self._servers.append(srv)
            except OSError as exc:
                logger.warning("绑定固定代理端口 %s 失败: %s", listen_port, exc)

    async def stop(self) -> None:
        for srv in self._servers:
            srv.close()
            try:
                await srv.wait_closed()
            except Exception:
                pass
        self._servers.clear()


vnc_proxy_registry = FixedRouteProxyRegistry()
fixed_slot_proxy_manager = FixedSlotProxyManager(vnc_proxy_registry)
