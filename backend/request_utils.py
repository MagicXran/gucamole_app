"""
请求相关通用工具：可信代理判断、真实客户端 IP 解析（惰性读取配置，无数据库副作用）
"""

from __future__ import annotations

import sys
from ipaddress import ip_address, ip_network
from typing import Iterable


def parse_bool(value, default: bool = False) -> bool:
    """将配置值解析为 bool。"""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
        return default
    return default


def parse_forwarded_allow_ips(value) -> tuple[str, ...]:
    """规范化 forwarded_allow_ips 配置。"""
    if value is None:
        return tuple()
    if isinstance(value, str):
        return tuple(item.strip() for item in value.split(",") if item.strip())
    if isinstance(value, Iterable):
        return tuple(str(item).strip() for item in value if str(item).strip())
    return tuple()


def is_trusted_proxy(proxy_ip: str, forwarded_allow_ips) -> bool:
    """判断连接来源是否为可信代理。"""
    if not proxy_ip:
        return False

    allow_list = parse_forwarded_allow_ips(forwarded_allow_ips)
    if not allow_list:
        return False
    if "*" in allow_list:
        return True

    if proxy_ip in allow_list:
        return True

    try:
        proxy_addr = ip_address(proxy_ip)
    except ValueError:
        return False

    for candidate in allow_list:
        try:
            network = ip_network(candidate, strict=False)
        except ValueError:
            continue
        if proxy_addr in network:
            return True
    return False


def _get_api_config() -> dict:
    db_mod = sys.modules.get("backend.database")
    if db_mod is not None and hasattr(db_mod, "CONFIG"):
        return db_mod.CONFIG.get("api", {})
    from backend.config_loader import get_config

    return get_config().get("api", {})


def get_client_ip(request, default: str = "unknown") -> str:
    """在可信代理场景下优先解析真实客户端 IP（Fail-closed 防伪造）。"""
    if request is None:
        return default

    direct_ip = request.client.host if request.client else default

    state = getattr(getattr(request, "app", None), "state", None)
    api_cfg = _get_api_config()
    trust_proxy_headers = parse_bool(
        getattr(state, "trust_proxy_headers", api_cfg.get("trust_proxy_headers", False)),
        default=False,
    )
    forwarded_allow_ips = getattr(
        state,
        "forwarded_allow_ips",
        api_cfg.get("forwarded_allow_ips", []),
    )

    if not trust_proxy_headers:
        return direct_ip
    if not is_trusted_proxy(direct_ip, forwarded_allow_ips):
        return direct_ip

    forwarded_for = request.headers.get("x-forwarded-for", "")
    if forwarded_for:
        chain = [part.strip() for part in forwarded_for.split(",") if part.strip()]
        if chain:
            try:
                for value in chain:
                    ip_address(value)
            except ValueError:
                return direct_ip

            # Fail-closed：从右往左找第一个非可信地址
            for value in reversed(chain):
                if not is_trusted_proxy(value, forwarded_allow_ips):
                    return value
            return direct_ip

    real_ip = request.headers.get("x-real-ip", "").strip()
    if real_ip:
        try:
            ip_address(real_ip)
        except ValueError:
            return direct_ip
        return real_ip

    return direct_ip
