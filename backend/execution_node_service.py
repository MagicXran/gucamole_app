"""多机异构执行节点注册表、健康探测与五级确定性选机调度器。"""

from __future__ import annotations

import json
import re
import socket
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from backend.domain_events import DomainError

NODE_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
VALID_OS_TYPES = frozenset({"windows", "linux"})
VALID_ARCHES = frozenset({"x64", "arm64"})
VALID_PROTOCOLS = frozenset({"rdp", "docker_local", "docker_remote"})
VALID_STATUSES = frozenset({"active", "draining", "offline"})
VALID_PLACEMENT_MODES = frozenset({"auto", "pinned_node", "label_match"})


def normalize_arch(raw_arch: str | None) -> str:
    val = str(raw_arch or "").strip().lower()
    if val in {"", "x64", "x86_64", "amd64", "x86", "i386", "i686"}:
        return "x64"
    if val in {"arm64", "aarch64"}:
        return "arm64"
    return val


def _decode_str_list(value: Any) -> tuple[str, ...]:
    if not value:
        return ()
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            parsed = [seg.strip() for seg in value.split(",") if seg.strip()]
    elif isinstance(value, (list, tuple, set, frozenset)):
        parsed = list(value)
    else:
        return ()
    cleaned = sorted({str(item).strip().lower() for item in parsed if str(item).strip()})
    return tuple(cleaned)


@dataclass(frozen=True)
class ExecutionNodeCandidate:
    id: int
    node_key: str
    display_name: str
    os_type: str
    arch: str
    host: str
    port: int
    protocol: str
    runner_ready: bool
    capabilities: tuple[str, ...]
    max_concurrent_sessions: int
    weight: int
    status: str
    last_health_status: str = "unknown"
    active_userapp_sessions: int = 0
    commercial_active_sessions: int = 0
    rdp_template_app_id: int | None = None
    notes: str = ""


@dataclass(frozen=True)
class SchedulingRequirement:
    runtime_kind: str  # win_exe / linux_bin
    required_arch: str = "x64"
    placement_mode: str = "auto"
    target_node_id: int | None = None
    required_capabilities: tuple[str, ...] = ()
    app_max_concurrent: int = 64
    app_active_sessions: int = 0
    warm_cache_node_ids: frozenset[int] = field(default_factory=frozenset)


@dataclass(frozen=True)
class SchedulingDecision:
    node: ExecutionNodeCandidate
    score: float
    reason: str
    evaluated_count: int


def select_execution_node(
    candidates: list[ExecutionNodeCandidate],
    req: SchedulingRequirement,
) -> SchedulingDecision:
    """五级纯函数确定性选机调度器（Fail-Closed，绝不静默回退到未就绪节点）。"""
    required_os = "windows" if req.runtime_kind == "win_exe" else ("linux" if req.runtime_kind == "linux_bin" else "")
    if not required_os:
        raise DomainError(400, "unsupported_runtime_for_node", f"运行形态 {req.runtime_kind} 不参与执行节点调度")

    if req.app_max_concurrent > 0 and req.app_active_sessions >= req.app_max_concurrent:
        raise DomainError(
            409,
            "app_concurrency_limit_reached",
            f"当前应用并发已达上限（{req.app_active_sessions}/{req.app_max_concurrent}），请稍后重试",
        )

    required_arch = normalize_arch(req.required_arch)
    required_caps = {c.strip().lower() for c in req.required_capabilities if str(c).strip()}
    rejections: list[str] = []

    # Stage 1 & Stage 2: 硬约束过滤 + 钉选约束
    compatible: list[ExecutionNodeCandidate] = []
    for node in candidates:
        if req.placement_mode == "pinned_node" and req.target_node_id is not None and node.id != req.target_node_id:
            continue
        if node.os_type.lower() != required_os:
            rejections.append(f"{node.node_key}:OS不匹配({node.os_type})")
            continue
        if node.status != "active":
            rejections.append(f"{node.node_key}:状态为{node.status}")
            continue
        if not node.runner_ready:
            rejections.append(f"{node.node_key}:未就绪(runner_ready=0)")
            continue
        if node.last_health_status == "unreachable":
            rejections.append(f"{node.node_key}:健康探测不可达")
            continue
        if normalize_arch(node.arch) != required_arch:
            rejections.append(f"{node.node_key}:架构不匹配({node.arch}!={required_arch})")
            continue
        node_caps = set(node.capabilities)
        missing_caps = sorted(required_caps - node_caps)
        if missing_caps:
            rejections.append(f"{node.node_key}:缺少能力标签({','.join(missing_caps)})")
            continue
        compatible.append(node)

    if not compatible:
        hint = "；".join(rejections[:5]) if rejections else "未登记匹配操作系统的执行节点"
        if req.placement_mode == "pinned_node" and req.target_node_id is not None:
            raise DomainError(
                409,
                "pinned_node_unavailable",
                f"应用钉选的执行节点（ID={req.target_node_id}）当前不可用：{hint}",
            )
        raise DomainError(
            409,
            "no_eligible_execution_node",
            f"当前无可用的 {required_os}({required_arch}) 执行节点：{hint}",
        )

    # Stage 3: 节点并发容量门禁
    with_capacity: list[ExecutionNodeCandidate] = []
    full_nodes: list[str] = []
    for node in compatible:
        if node.active_userapp_sessions >= max(1, node.max_concurrent_sessions):
            full_nodes.append(f"{node.node_key}({node.active_userapp_sessions}/{node.max_concurrent_sessions})")
            continue
        with_capacity.append(node)

    if not with_capacity:
        raise DomainError(
            409,
            "execution_nodes_at_capacity",
            f"所有可用执行节点均已满载：{', '.join(full_nodes)}，请稍后重试或扩容节点并发上限",
        )

    # Stage 4: 负载率 + 商业软件隔离惩罚 + 温缓存加分 + 权重排序
    scored: list[tuple[float, int, int, ExecutionNodeCandidate, str]] = []
    for node in with_capacity:
        slot_ratio = node.active_userapp_sessions / float(max(1, node.max_concurrent_sessions))
        commercial_penalty = min(0.5, max(0, node.commercial_active_sessions) * 0.08)
        warm_hit = node.id in req.warm_cache_node_ids
        warm_bonus = 0.05 if warm_hit else 0.0
        score = round(slot_ratio + commercial_penalty - warm_bonus, 4)
        parts = [f"占用={node.active_userapp_sessions}/{node.max_concurrent_sessions}"]
        if node.commercial_active_sessions > 0:
            parts.append(f"商业会话={node.commercial_active_sessions}")
        if warm_hit:
            parts.append("命中本地温缓存")
        if req.placement_mode == "pinned_node":
            parts.append("管理员钉选")
        reason = f"选中 {node.node_key}（{'，'.join(parts)}，权重={node.weight}）"
        scored.append((score, -int(node.weight), int(node.id), node, reason))

    scored.sort(key=lambda item: (item[0], item[1], item[2]))
    best_score, _, _, best_node, best_reason = scored[0]
    return SchedulingDecision(
        node=best_node,
        score=best_score,
        reason=best_reason,
        evaluated_count=len(candidates),
    )


class MySQLExecutionNodeRepository:
    def __init__(self, db: Any):
        self._db = db

    def list_nodes(self, *, os_type: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        where = ""
        if os_type:
            where = "WHERE n.os_type = %(os_type)s"
            params["os_type"] = os_type
        rows = self._db.execute_query(
            f"""
            SELECT n.*,
                   COALESCE(l.active_userapp_sessions, 0) AS active_userapp_sessions
            FROM app_execution_node n
            LEFT JOIN (
                SELECT node_id, COUNT(*) AS active_userapp_sessions
                FROM app_execution_lease
                WHERE status = 'running'
                GROUP BY node_id
            ) l ON l.node_id = n.id
            {where}
            ORDER BY FIELD(n.os_type, 'windows', 'linux'), n.weight DESC, n.id ASC
            """,
            params,
        ) or []

        commercial_map = self._count_commercial_sessions_by_host()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["runner_ready"] = bool(item.get("runner_ready"))
            item["capabilities"] = list(_decode_str_list(item.get("capabilities_json")))
            item["active_userapp_sessions"] = int(item.get("active_userapp_sessions") or 0)
            host_key = f"{item.get('host')}:{int(item.get('port') or 0)}"
            item["commercial_active_sessions"] = int(commercial_map.get(host_key, 0))
            result.append(item)
        return result

    def _count_commercial_sessions_by_host(self) -> dict[str, int]:
        try:
            rows = self._db.execute_query(
                """
                SELECT a.hostname, a.port, COUNT(*) AS cnt
                FROM active_session s
                JOIN remote_app a ON a.id = s.app_id
                WHERE s.status IN ('active', 'reclaim_pending')
                GROUP BY a.hostname, a.port
                """
            ) or []
            return {f"{r['hostname']}:{int(r.get('port') or 0)}": int(r.get("cnt") or 0) for r in rows}
        except Exception:
            return {}

    def get_node(self, node_id: int) -> dict[str, Any] | None:
        rows = self.list_nodes()
        return next((n for n in rows if int(n["id"]) == int(node_id)), None)

    def get_node_by_key(self, node_key: str) -> dict[str, Any] | None:
        row = self._db.execute_query(
            "SELECT * FROM app_execution_node WHERE node_key = %(k)s LIMIT 1",
            {"k": node_key},
            fetch_one=True,
        )
        return dict(row) if row else None

    def create_node(self, payload: dict[str, Any]) -> dict[str, Any]:
        self._db.execute_update(
            """
            INSERT INTO app_execution_node (
                node_key, display_name, os_type, arch, host, port, protocol,
                rdp_template_app_id, runner_ready, capabilities_json,
                max_concurrent_sessions, weight, status, notes
            )
            VALUES (
                %(node_key)s, %(display_name)s, %(os_type)s, %(arch)s, %(host)s, %(port)s, %(protocol)s,
                %(rdp_template_app_id)s, %(runner_ready)s, %(capabilities_json)s,
                %(max_concurrent_sessions)s, %(weight)s, %(status)s, %(notes)s
            )
            """,
            {
                **payload,
                "capabilities_json": json.dumps(list(payload.get("capabilities") or []), ensure_ascii=False),
            },
        )
        created = self.get_node_by_key(payload["node_key"])
        return self.get_node(int(created["id"])) if created else {}

    def update_node(self, node_id: int, fields: dict[str, Any]) -> dict[str, Any] | None:
        updates = dict(fields)
        if "capabilities" in updates:
            updates["capabilities_json"] = json.dumps(list(updates.pop("capabilities") or []), ensure_ascii=False)
        if not updates:
            return self.get_node(node_id)
        assignments = ", ".join(f"{col} = %({col})s" for col in updates.keys())
        self._db.execute_update(
            f"UPDATE app_execution_node SET {assignments} WHERE id = %(id)s",
            {**updates, "id": node_id},
        )
        return self.get_node(node_id)

    def delete_node(self, node_id: int) -> None:
        self._db.execute_update("DELETE FROM app_execution_node WHERE id = %(id)s", {"id": node_id})

    def update_health(self, node_id: int, health_status: str, message: str = "") -> dict[str, Any] | None:
        return self.update_node(
            node_id,
            {
                "last_health_status": health_status,
                "last_health_message": message[:300] if message else None,
                "last_health_check_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            },
        )

    def get_rdp_template_for_node(self, node: dict[str, Any]) -> dict[str, Any] | None:
        tpl_id = node.get("rdp_template_app_id")
        if tpl_id:
            row = self._db.execute_query(
                """
                SELECT hostname, port, rdp_username, rdp_password, domain, security,
                       ignore_cert, color_depth, disable_gfx, resize_method,
                       enable_wallpaper, enable_font_smoothing,
                       disable_copy, disable_paste, enable_audio,
                       timezone, keyboard_layout
                FROM remote_app
                WHERE id = %(id)s
                LIMIT 1
                """,
                {"id": int(tpl_id)},
                fetch_one=True,
            )
            if row:
                return {**row, "hostname": node["host"], "port": int(node["port"])}
        row = self._db.execute_query(
            """
            SELECT hostname, port, rdp_username, rdp_password, domain, security,
                   ignore_cert, color_depth, disable_gfx, resize_method,
                   enable_wallpaper, enable_font_smoothing,
                   disable_copy, disable_paste, enable_audio,
                   timezone, keyboard_layout
            FROM remote_app
            WHERE is_active = 1 AND hostname = %(host)s AND port = %(port)s
            ORDER BY id ASC
            LIMIT 1
            """,
            {"host": node["host"], "port": int(node["port"])},
            fetch_one=True,
        )
        if row:
            return dict(row)
        # 回退继承任意一条启用 RDP 凭据并覆盖目标 host/port
        fallback = self._db.execute_query(
            """
            SELECT hostname, port, rdp_username, rdp_password, domain, security,
                   ignore_cert, color_depth, disable_gfx, resize_method,
                   enable_wallpaper, enable_font_smoothing,
                   disable_copy, disable_paste, enable_audio,
                   timezone, keyboard_layout
            FROM remote_app
            WHERE is_active = 1 AND (protocol IS NULL OR LOWER(protocol) = 'rdp')
            ORDER BY id ASC
            LIMIT 1
            """,
            fetch_one=True,
        )
        if fallback:
            return {**fallback, "hostname": node["host"], "port": int(node["port"])}
        return None

    def count_active_leases_for_app(self, app_id: int) -> int:
        row = self._db.execute_query(
            "SELECT COUNT(*) AS cnt FROM app_execution_lease WHERE app_id = %(app_id)s AND status = 'running'",
            {"app_id": app_id},
            fetch_one=True,
        )
        return int((row or {}).get("cnt") or 0)

    def list_warm_cache_node_ids(self, app_id: int, package_sha256: str | None) -> frozenset[int]:
        if not package_sha256:
            return frozenset()
        rows = self._db.execute_query(
            """
            SELECT DISTINCT node_id
            FROM app_execution_lease
            WHERE app_id = %(app_id)s AND package_sha256 = %(sha)s
            """,
            {"app_id": app_id, "sha": package_sha256},
        ) or []
        return frozenset(int(r["node_id"]) for r in rows if r.get("node_id") is not None)

    def create_lease(
        self,
        *,
        node_id: int,
        app_id: int,
        version: str,
        package_sha256: str | None,
        user_id: int,
        task_id: str | None = None,
        container_name: str | None = None,
        ui_mode: str = "remoteapp",
        status: str = "running",
    ) -> int:
        self._db.execute_update(
            """
            INSERT INTO app_execution_lease (
                node_id, app_id, version, package_sha256, user_id,
                task_id, container_name, ui_mode, status
            )
            VALUES (
                %(node_id)s, %(app_id)s, %(version)s, %(package_sha256)s, %(user_id)s,
                %(task_id)s, %(container_name)s, %(ui_mode)s, %(status)s
            )
            """,
            {
                "node_id": node_id,
                "app_id": app_id,
                "version": version,
                "package_sha256": package_sha256,
                "user_id": user_id,
                "task_id": task_id,
                "container_name": container_name,
                "ui_mode": ui_mode,
                "status": status,
            },
        )
        row = self._db.execute_query("SELECT LAST_INSERT_ID() AS id", fetch_one=True)
        return int((row or {}).get("id") or 0)

    def release_lease(self, lease_id: int, *, status: str = "released") -> None:
        self._db.execute_update(
            """
            UPDATE app_execution_lease
            SET status = %(status)s, ended_at = NOW()
            WHERE id = %(id)s AND status = 'running'
            """,
            {"id": lease_id, "status": status},
        )

    def release_lease_by_task(self, task_id: str, *, status: str = "released") -> None:
        self._db.execute_update(
            """
            UPDATE app_execution_lease
            SET status = %(status)s, ended_at = NOW()
            WHERE task_id = %(task_id)s AND status = 'running'
            """,
            {"task_id": task_id, "status": status},
        )

    def list_running_leases(self) -> list[dict[str, Any]]:
        return self._db.execute_query(
            """
            SELECT l.id, l.task_id, l.container_name, l.ui_mode, l.created_at,
                   t.status AS task_status,
                   TIMESTAMPDIFF(SECOND, l.created_at, NOW()) AS age_seconds
            FROM app_execution_lease l
            LEFT JOIN platform_task t ON t.task_id = l.task_id
            WHERE l.status = 'running'
            """
        ) or []

    def get_running_lease_by_task(self, task_id: str) -> dict[str, Any] | None:
        row = self._db.execute_query(
            "SELECT * FROM app_execution_lease WHERE task_id = %(tid)s AND status = 'running' ORDER BY id DESC LIMIT 1",
            {"tid": task_id},
            fetch_one=True,
        )
        return dict(row) if row else None


class ExecutionNodeService:
    def __init__(self, repo: MySQLExecutionNodeRepository):
        self._repo = repo

    def list_nodes(self, *, os_type: str | None = None) -> list[dict[str, Any]]:
        return self._repo.list_nodes(os_type=os_type)

    def get_node(self, node_id: int) -> dict[str, Any]:
        node = self._repo.get_node(node_id)
        if not node:
            raise DomainError(404, "node_not_found", "执行节点不存在")
        return node

    def create_node(self, payload: dict[str, Any]) -> dict[str, Any]:
        node_key = str(payload.get("node_key") or "").strip().lower()
        if not NODE_KEY_RE.match(node_key):
            raise DomainError(400, "invalid_node_key", "节点标识仅允许 2-64 位小写字母、数字和连字符")
        if self._repo.get_node_by_key(node_key):
            raise DomainError(409, "duplicate_node_key", f"节点标识 {node_key} 已存在")
        os_type = str(payload.get("os_type") or "").strip().lower()
        if os_type not in VALID_OS_TYPES:
            raise DomainError(400, "invalid_os_type", "os_type 必须是 windows 或 linux")
        arch = normalize_arch(payload.get("arch"))
        if arch not in VALID_ARCHES:
            raise DomainError(400, "invalid_arch", "arch 仅支持 x64 或 arm64")
        protocol = str(payload.get("protocol") or ("rdp" if os_type == "windows" else "docker_local")).strip().lower()
        if protocol not in VALID_PROTOCOLS:
            raise DomainError(400, "invalid_protocol", "protocol 必须是 rdp、docker_local 或 docker_remote")
        status = str(payload.get("status") or "active").strip().lower()
        if status not in VALID_STATUSES:
            raise DomainError(400, "invalid_status", "status 必须是 active、draining 或 offline")
        caps = list(_decode_str_list(payload.get("capabilities")))
        if not caps:
            caps = ["win_exe"] if os_type == "windows" else ["linux_bin", "gui_vnc", "tui_ssh", "headless_batch"]
        return self._repo.create_node(
            {
                "node_key": node_key,
                "display_name": str(payload.get("display_name") or node_key).strip()[:128],
                "os_type": os_type,
                "arch": arch,
                "host": str(payload.get("host") or "").strip()[:255],
                "port": max(0, min(65535, int(payload.get("port") or (3389 if os_type == "windows" else 0)))),
                "protocol": protocol,
                "rdp_template_app_id": payload.get("rdp_template_app_id"),
                "runner_ready": 1 if payload.get("runner_ready") else 0,
                "capabilities": caps,
                "max_concurrent_sessions": max(1, min(128, int(payload.get("max_concurrent_sessions") or (8 if os_type == "windows" else 2)))),
                "weight": max(1, min(1000, int(payload.get("weight") or 100))),
                "status": status,
                "notes": str(payload.get("notes") or "").strip()[:500],
            }
        )

    def update_node(self, node_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        existing = self.get_node(node_id)
        fields: dict[str, Any] = {}
        if "display_name" in payload and payload["display_name"] is not None:
            fields["display_name"] = str(payload["display_name"]).strip()[:128] or existing["display_name"]
        if "host" in payload and payload["host"] is not None:
            fields["host"] = str(payload["host"]).strip()[:255]
        if "port" in payload and payload["port"] is not None:
            fields["port"] = max(0, min(65535, int(payload["port"])))
        if "arch" in payload and payload["arch"] is not None:
            arch = normalize_arch(payload["arch"])
            if arch not in VALID_ARCHES:
                raise DomainError(400, "invalid_arch", "arch 仅支持 x64 或 arm64")
            fields["arch"] = arch
        if "runner_ready" in payload and payload["runner_ready"] is not None:
            fields["runner_ready"] = 1 if payload["runner_ready"] else 0
        if "max_concurrent_sessions" in payload and payload["max_concurrent_sessions"] is not None:
            fields["max_concurrent_sessions"] = max(1, min(128, int(payload["max_concurrent_sessions"])))
        if "weight" in payload and payload["weight"] is not None:
            fields["weight"] = max(1, min(1000, int(payload["weight"])))
        if "status" in payload and payload["status"] is not None:
            st = str(payload["status"]).strip().lower()
            if st not in VALID_STATUSES:
                raise DomainError(400, "invalid_status", "status 必须是 active、draining 或 offline")
            fields["status"] = st
        if "capabilities" in payload and payload["capabilities"] is not None:
            fields["capabilities"] = list(_decode_str_list(payload["capabilities"]))
        if "notes" in payload and payload["notes"] is not None:
            fields["notes"] = str(payload["notes"]).strip()[:500]
        if "rdp_template_app_id" in payload:
            fields["rdp_template_app_id"] = payload["rdp_template_app_id"]
        updated = self._repo.update_node(node_id, fields)
        return updated or existing

    def probe_node(self, node_id: int) -> dict[str, Any]:
        node = self.get_node(node_id)
        if node["protocol"] == "docker_local":
            from backend.linux_container_runner import linux_container_runner

            ok, detail = linux_container_runner.check_ready()
            return self._repo.update_health(node_id, "healthy" if ok else "unreachable", detail) or node

        host = str(node.get("host") or "").strip()
        port = int(node.get("port") or 3389)
        if not host or port <= 0:
            return self._repo.update_health(node_id, "unreachable", "主机或端口未配置") or node
        try:
            with socket.create_connection((host, port), timeout=1.5):
                pass
            return self._repo.update_health(node_id, "healthy", f"TCP {host}:{port} 可达") or node
        except OSError as exc:
            return self._repo.update_health(node_id, "unreachable", f"TCP {host}:{port} 不可达: {exc}") or node

    def schedule_for_app(
        self,
        *,
        app_row: dict[str, Any],
        version_row: dict[str, Any],
        required_arch: str = "x64",
        extra_capabilities: tuple[str, ...] = (),
    ) -> SchedulingDecision:
        runtime_kind = str(app_row.get("runtime_kind") or "")
        os_filter = "windows" if runtime_kind == "win_exe" else ("linux" if runtime_kind == "linux_bin" else None)
        raw_nodes = self._repo.list_nodes(os_type=os_filter)
        candidates = [
            ExecutionNodeCandidate(
                id=int(row["id"]),
                node_key=str(row["node_key"]),
                display_name=str(row["display_name"]),
                os_type=str(row["os_type"]),
                arch=str(row.get("arch") or "x64"),
                host=str(row["host"]),
                port=int(row.get("port") or 0),
                protocol=str(row.get("protocol") or "rdp"),
                runner_ready=bool(row.get("runner_ready")),
                capabilities=tuple(row.get("capabilities") or ()),
                max_concurrent_sessions=int(row.get("max_concurrent_sessions") or 1),
                weight=int(row.get("weight") or 100),
                status=str(row.get("status") or "active"),
                last_health_status=str(row.get("last_health_status") or "unknown"),
                active_userapp_sessions=int(row.get("active_userapp_sessions") or 0),
                commercial_active_sessions=int(row.get("commercial_active_sessions") or 0),
                rdp_template_app_id=int(row["rdp_template_app_id"]) if row.get("rdp_template_app_id") else None,
                notes=str(row.get("notes") or ""),
            )
            for row in raw_nodes
        ]
        form_cfg = version_row.get("form_config_json") or {}
        app_caps = _decode_str_list(app_row.get("required_capabilities_json"))
        merged_caps = tuple(sorted(set(app_caps) | {c.lower() for c in extra_capabilities if c}))
        req = SchedulingRequirement(
            runtime_kind=runtime_kind,
            required_arch=required_arch,
            placement_mode=str(app_row.get("placement_mode") or "auto"),
            target_node_id=int(app_row["target_node_id"]) if app_row.get("target_node_id") else None,
            required_capabilities=merged_caps,
            app_max_concurrent=max(1, int(form_cfg.get("max_concurrent") or 64)),
            app_active_sessions=self._repo.count_active_leases_for_app(int(app_row["id"])),
            warm_cache_node_ids=self._repo.list_warm_cache_node_ids(
                int(app_row["id"]),
                version_row.get("package_sha256"),
            ),
        )
        return select_execution_node(candidates, req)

    def get_rdp_template(self, node_id: int) -> dict[str, Any] | None:
        node = self._repo.get_node(node_id)
        if not node:
            return None
        return self._repo.get_rdp_template_for_node(node)

    def record_launch_lease(
        self,
        *,
        node_id: int,
        app_id: int,
        version: str,
        package_sha256: str | None,
        user_id: int,
        task_id: str | None = None,
        container_name: str | None = None,
        ui_mode: str = "remoteapp",
        status: str = "running",
    ) -> int:
        return self._repo.create_lease(
            node_id=node_id,
            app_id=app_id,
            version=version,
            package_sha256=package_sha256,
            user_id=user_id,
            task_id=task_id,
            container_name=container_name,
            ui_mode=ui_mode,
            status=status,
        )

    def release_lease(self, lease_id: int, *, status: str = "released") -> None:
        self._repo.release_lease(lease_id, status=status)

    def release_lease_by_task(self, task_id: str, *, status: str = "released") -> None:
        self._repo.release_lease_by_task(task_id, status=status)

    def get_running_lease_by_task(self, task_id: str) -> dict[str, Any] | None:
        return self._repo.get_running_lease_by_task(task_id)

    def reconcile_orphan_leases(self, container_exists_fn=None) -> int:
        """回收已进入终态任务或底层容器已消失的孤儿租约（不中断活跃长任务）。"""
        released = 0
        terminal_task_statuses = {"succeeded", "failed", "cancelled"}
        for lease in self._repo.list_running_leases():
            lease_id = int(lease["id"])
            task_status = str(lease.get("task_status") or "").lower()
            if task_status in terminal_task_statuses:
                end_status = "released" if task_status in {"succeeded", "cancelled"} else "failed"
                self._repo.release_lease(lease_id, status=end_status)
                released += 1
                continue
            container_name = str(lease.get("container_name") or "").strip()
            age_seconds = int(lease.get("age_seconds") or 0)
            if container_name and age_seconds >= 120 and container_exists_fn is not None:
                exists = container_exists_fn(container_name)
                if exists is False:
                    self._repo.release_lease(lease_id, status="failed")
                    released += 1
        return released
