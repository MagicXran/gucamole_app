"""内部固定端口 VNC / SSH 路由注册表与 TCP 流转发器。

设计目的（遵循 P4 多标签连续性）：
guacd 始终连接本代理的固定地址与槽位，容器启停产生的动态端口仅更新本路由表，
避免改写 per-user Guacamole token_cache 导致同用户其他在线标签页被踢下线。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from threading import Lock


@dataclass(frozen=True)
class UpstreamTarget:
    host: str
    port: int
    container_name: str = ""


class FixedRouteProxyRegistry:
    """线程安全的 (user_id, app_id) -> 动态容器端点映射表。"""

    def __init__(self) -> None:
        self._lock = Lock()
        self._routes: dict[str, UpstreamTarget] = {}

    @staticmethod
    def build_route_key(user_id: int, app_id: int) -> str:
        return f"u{int(user_id)}_app{int(app_id)}"

    def register(self, user_id: int, app_id: int, host: str, port: int, *, container_name: str = "") -> str:
        key = self.build_route_key(user_id, app_id)
        if port < 1 or port > 65535:
            raise ValueError("upstream port must be in 1..65535")
        with self._lock:
            self._routes[key] = UpstreamTarget(host=host, port=int(port), container_name=container_name)
        return key

    def resolve(self, route_key: str) -> UpstreamTarget | None:
        with self._lock:
            return self._routes.get(route_key)

    def remove(self, user_id: int, app_id: int) -> UpstreamTarget | None:
        key = self.build_route_key(user_id, app_id)
        with self._lock:
            return self._routes.pop(key, None)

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


vnc_proxy_registry = FixedRouteProxyRegistry()
