"""RemoteApp 启动策略注册表（Strategy + Registry 模式，遵循开闭原则）。

将应用安全模式与连接参数解析从 router.py / admin_router.py 的硬编码 if/elif 中抽离，
后续新增复杂仿真软件受控 Launcher 或容器化应用模式，仅需注册新 Strategy 类。
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable

from backend.vscode_policy_service import (
    VscodePolicyError,
    build_vscode_arguments,
    profile_from_row,
    validate_restricted_arguments,
)

AUTO_LEGACY_REMOTE_APP_DIRS = frozenset({
    r"\\tsclient\GuacDrive",
    r"\\tsclient\用户数据目录",
    r"\\tsclient\UserFiles",
    r"\\tsclient\用户空间",
})

_SAFE_LAUNCHER_TOKENS = frozenset({"user_id", "drive_name"})
_TOKEN_RE = re.compile(r"\{([^{}]+)\}")


def resolve_transfer_policy(override_value: Any, global_value: bool) -> bool:
    """解析 tri-state 传输策略：NULL=继承, 1=禁用, 0=允许。"""
    if override_value is None:
        return bool(global_value)
    if isinstance(override_value, str):
        value = override_value.strip().lower()
        if value in ("", "null", "none"):
            return bool(global_value)
        if value in ("1", "true"):
            return True
        if value in ("0", "false"):
            return False
    return bool(override_value)


def normalize_remote_app_dir(remote_app: str, remote_app_dir: str) -> str:
    """清理历史中文/废弃自动目录，保留显式配置的纯 ASCII 目录（P6）。"""
    cleaned = str(remote_app_dir or "").strip()
    if remote_app and cleaned in AUTO_LEGACY_REMOTE_APP_DIRS:
        return ""
    return cleaned


@dataclass(frozen=True)
class LaunchContext:
    user_id: int
    drive_name: str
    drive_enabled: bool
    user_drive_path: str
    global_disable_download: bool
    global_disable_upload: bool


@dataclass(frozen=True)
class ResolvedLaunchParams:
    remote_app: str
    remote_app_dir: str
    remote_app_args: str
    disable_copy: bool
    disable_paste: bool
    disable_download: bool
    disable_upload: bool
    enable_audio: bool
    enable_audio_input: bool
    enable_printing: bool


class LaunchPolicyStrategy(ABC):
    """连接模式策略接口：同时负责管理端保存前 Fail-Closed 校验与启动期参数解析。"""

    mode: str = ""
    display_name: str = ""
    requires_non_empty_remote_app: bool = True

    @abstractmethod
    def validate_config(
        self,
        app: dict[str, Any],
        *,
        vscode_profile_validator: Callable[[int], Any] | None = None,
    ) -> None:
        """校验应用配置合法性；不合规时抛出 ValueError / VscodePolicyError。"""

    @abstractmethod
    def resolve_launch(self, app: dict[str, Any], ctx: LaunchContext) -> ResolvedLaunchParams:
        """根据应用行与用户上下文生成最终 Guacamole 连接参数。"""


class RestrictedRemoteAppStrategy(LaunchPolicyStrategy):
    """标准受限 RemoteApp：P6 ASCII 基线 + P7 选项 B 按应用剪贴板开关 + 禁浏览器传输/打印/麦克风。"""

    mode = "restricted_remoteapp"
    display_name = "一般限制 RemoteApp"
    requires_non_empty_remote_app = True

    def validate_config(
        self,
        app: dict[str, Any],
        *,
        vscode_profile_validator: Callable[[int], Any] | None = None,
    ) -> None:
        remote_app = str(app.get("remote_app") or "").strip()
        if not remote_app:
            raise VscodePolicyError("受限模式必须配置非空 remote_app")
        if app.get("vscode_control_profile_id") is not None:
            raise VscodePolicyError("只有受限 VSCode 可以绑定控制策略")
        validate_restricted_arguments(str(app.get("remote_app_args") or ""))

    def resolve_launch(self, app: dict[str, Any], ctx: LaunchContext) -> ResolvedLaunchParams:
        remote_app = str(app.get("remote_app") or "").strip()
        if not remote_app:
            raise VscodePolicyError("受限模式缺少 remote_app，已阻止完整桌面回退")
        remote_app_dir = normalize_remote_app_dir(remote_app, str(app.get("remote_app_dir") or ""))
        remote_app_args = validate_restricted_arguments(str(app.get("remote_app_args") or ""))
        return ResolvedLaunchParams(
            remote_app=remote_app,
            remote_app_dir=remote_app_dir,
            remote_app_args=remote_app_args,
            disable_copy=bool(app.get("disable_copy", 0)),
            disable_paste=bool(app.get("disable_paste", 0)),
            disable_download=True,
            disable_upload=True,
            enable_audio=bool(app.get("enable_audio", 1)),
            enable_audio_input=False,
            enable_printing=False,
        )


class ControlledLauncherStrategy(LaunchPolicyStrategy):
    """通用受控仿真 Launcher 策略：面向复杂 CAE 软件，仅展开白名单占位符 {user_id}/{drive_name}。"""

    mode = "controlled_launcher"
    display_name = "受控仿真 Launcher"
    requires_non_empty_remote_app = True

    @staticmethod
    def _validate_and_expand(raw_args: str, *, user_id: int | None = None, drive_name: str = "UserSpace") -> str:
        text = str(raw_args or "").strip()
        if not text:
            return ""
        for ch in "\r\n&|<>^%":
            if ch in text:
                raise VscodePolicyError("受控 Launcher 参数包含不允许的控制或 Shell 元字符")
        tokens = _TOKEN_RE.findall(text)
        unknown = [tok for tok in tokens if tok not in _SAFE_LAUNCHER_TOKENS]
        if unknown:
            raise VscodePolicyError(f"受控 Launcher 参数包含未登记占位符: {', '.join(sorted(set(unknown)))}")
        if user_id is None:
            return text
        return text.replace("{user_id}", str(int(user_id))).replace("{drive_name}", str(drive_name))

    def validate_config(
        self,
        app: dict[str, Any],
        *,
        vscode_profile_validator: Callable[[int], Any] | None = None,
    ) -> None:
        remote_app = str(app.get("remote_app") or "").strip()
        if not remote_app:
            raise VscodePolicyError("受控 Launcher 模式必须配置非空 remote_app")
        self._validate_and_expand(str(app.get("remote_app_args") or ""))

    def resolve_launch(self, app: dict[str, Any], ctx: LaunchContext) -> ResolvedLaunchParams:
        remote_app = str(app.get("remote_app") or "").strip()
        if not remote_app:
            raise VscodePolicyError("受控 Launcher 模式缺少 remote_app，已阻止完整桌面回退")
        remote_app_dir = normalize_remote_app_dir(remote_app, str(app.get("remote_app_dir") or ""))
        expanded_args = self._validate_and_expand(
            str(app.get("remote_app_args") or ""),
            user_id=ctx.user_id,
            drive_name=ctx.drive_name,
        )
        return ResolvedLaunchParams(
            remote_app=remote_app,
            remote_app_dir=remote_app_dir,
            remote_app_args=expanded_args,
            disable_copy=bool(app.get("disable_copy", 0)),
            disable_paste=bool(app.get("disable_paste", 0)),
            disable_download=True,
            disable_upload=True,
            enable_audio=bool(app.get("enable_audio", 1)),
            enable_audio_input=False,
            enable_printing=False,
        )


class RestrictedVscodeStrategy(LaunchPolicyStrategy):
    """历史兼容策略：受限 VSCode，按策略表计算权限和每用户隔离路径（不再在主导航突出展示）。"""

    mode = "restricted_vscode"
    display_name = "受限 VSCode（兼容）"
    requires_non_empty_remote_app = True

    def validate_config(
        self,
        app: dict[str, Any],
        *,
        vscode_profile_validator: Callable[[int], Any] | None = None,
    ) -> None:
        remote_app = str(app.get("remote_app") or "").strip()
        if not remote_app:
            raise VscodePolicyError("受限模式必须配置非空 remote_app")
        profile_id = app.get("vscode_control_profile_id")
        if not profile_id:
            raise VscodePolicyError("受限 VSCode 必须绑定控制策略")
        if vscode_profile_validator is not None:
            vscode_profile_validator(int(profile_id))
        validate_restricted_arguments(str(app.get("remote_app_args") or ""), allow_user_id=True)

    def resolve_launch(self, app: dict[str, Any], ctx: LaunchContext) -> ResolvedLaunchParams:
        remote_app = str(app.get("remote_app") or "").strip()
        if not remote_app:
            raise VscodePolicyError("受限模式缺少 remote_app，已阻止完整桌面回退")
        if not app.get("vcp_id"):
            raise VscodePolicyError("受限 VSCode 未绑定控制策略")
        validate_restricted_arguments(str(app.get("remote_app_args") or ""), allow_user_id=True)
        profile = profile_from_row(app, prefix="vcp_")
        remote_app_args = build_vscode_arguments(
            profile,
            ctx.user_id,
            drive_name=ctx.drive_name,
        )
        permissions = profile["permissions"]
        return ResolvedLaunchParams(
            remote_app=remote_app,
            remote_app_dir=normalize_remote_app_dir(remote_app, str(app.get("remote_app_dir") or "")),
            remote_app_args=remote_app_args,
            disable_copy=not permissions["copy_remote_to_local"],
            disable_paste=not permissions["paste_local_to_remote"],
            disable_download=not permissions["browser_download"],
            disable_upload=not permissions["browser_upload"],
            enable_audio=bool(permissions["audio_output"]),
            enable_audio_input=bool(permissions["audio_input"]),
            enable_printing=bool(permissions["printing"]),
        )


class AdminDesktopStrategy(LaunchPolicyStrategy):
    """管理员完整桌面连接域（普通用户由 SQL 与 ACL Fail-Closed 阻断，见 P5）。"""

    mode = "admin_desktop"
    display_name = "管理员桌面"
    requires_non_empty_remote_app = False

    def validate_config(
        self,
        app: dict[str, Any],
        *,
        vscode_profile_validator: Callable[[int], Any] | None = None,
    ) -> None:
        if app.get("vscode_control_profile_id") is not None:
            raise VscodePolicyError("只有受限 VSCode 可以绑定控制策略")

    def resolve_launch(self, app: dict[str, Any], ctx: LaunchContext) -> ResolvedLaunchParams:
        remote_app = str(app.get("remote_app") or "").strip()
        remote_app_dir = normalize_remote_app_dir(remote_app, str(app.get("remote_app_dir") or ""))
        return ResolvedLaunchParams(
            remote_app=remote_app,
            remote_app_dir=remote_app_dir,
            remote_app_args=str(app.get("remote_app_args") or ""),
            disable_copy=bool(app.get("disable_copy", 0)),
            disable_paste=bool(app.get("disable_paste", 0)),
            disable_download=resolve_transfer_policy(app.get("disable_download"), ctx.global_disable_download),
            disable_upload=resolve_transfer_policy(app.get("disable_upload"), ctx.global_disable_upload),
            enable_audio=bool(app.get("enable_audio", 1)),
            enable_audio_input=bool(app.get("enable_audio_input", 0)),
            enable_printing=bool(app.get("enable_printing", 0)),
        )


class UserAppRemoteAppStrategy(LaunchPolicyStrategy):
    """自研 Windows .exe/.zip 通用受控宿主策略：固定走 ||portal-userapp-runner，遵循 P6/P7。"""

    mode = "user_app_remoteapp"
    display_name = "自研应用受控宿主"
    requires_non_empty_remote_app = True
    RUNNER_ALIAS = "||portal-userapp-runner"

    @classmethod
    def _validate_args(cls, raw_args: str) -> str:
        text = str(raw_args or "").strip()
        if not text:
            raise VscodePolicyError("自研应用受控宿主模式必须传入 --app-code / --version / --entry 参数")
        for ch in "\r\n&|<>^%`;":
            if ch in text:
                raise VscodePolicyError("自研应用启动参数包含不允许的控制或 Shell 元字符")
        return text

    def validate_config(
        self,
        app: dict[str, Any],
        *,
        vscode_profile_validator: Callable[[int], Any] | None = None,
    ) -> None:
        remote_app = str(app.get("remote_app") or "").strip()
        if remote_app != self.RUNNER_ALIAS:
            raise VscodePolicyError(f"自研应用受控宿主模式必须绑定固定别名 {self.RUNNER_ALIAS}")
        if app.get("vscode_control_profile_id") is not None:
            raise VscodePolicyError("自研应用受控宿主模式不能绑定 VSCode 控制策略")
        self._validate_args(str(app.get("remote_app_args") or ""))

    def resolve_launch(self, app: dict[str, Any], ctx: LaunchContext) -> ResolvedLaunchParams:
        remote_app = str(app.get("remote_app") or "").strip()
        if remote_app != self.RUNNER_ALIAS:
            raise VscodePolicyError(f"自研应用受控宿主缺少固定别名 {self.RUNNER_ALIAS}，已阻止回退")
        args = self._validate_args(str(app.get("remote_app_args") or ""))
        args = args.replace("{user_id}", str(int(ctx.user_id))).replace("{drive_name}", str(ctx.drive_name))
        remote_app_dir = normalize_remote_app_dir(remote_app, str(app.get("remote_app_dir") or ""))
        return ResolvedLaunchParams(
            remote_app=remote_app,
            remote_app_dir=remote_app_dir,
            remote_app_args=args,
            disable_copy=bool(app.get("disable_copy", 0)),
            disable_paste=bool(app.get("disable_paste", 0)),
            disable_download=True,
            disable_upload=True,
            enable_audio=bool(app.get("enable_audio", 1)),
            enable_audio_input=False,
            enable_printing=False,
        )


class LaunchPolicyRegistry:
    """连接策略注册表：支持动态注册扩展策略。"""

    def __init__(self) -> None:
        self._strategies: dict[str, LaunchPolicyStrategy] = {}

    def register(self, strategy: LaunchPolicyStrategy) -> None:
        key = str(strategy.mode or "").strip()
        if not key:
            raise ValueError("strategy.mode 不能为空")
        self._strategies[key] = strategy

    def get(self, mode: str) -> LaunchPolicyStrategy:
        key = str(mode or "restricted_remoteapp").strip()
        strategy = self._strategies.get(key)
        if strategy is None:
            raise VscodePolicyError("未知安全模式")
        return strategy

    def supported_modes(self) -> tuple[str, ...]:
        return tuple(self._strategies.keys())

    def describe_modes(self) -> list[dict[str, Any]]:
        return [
            {
                "mode": strategy.mode,
                "display_name": strategy.display_name,
                "requires_non_empty_remote_app": strategy.requires_non_empty_remote_app,
            }
            for strategy in self._strategies.values()
        ]


def build_default_launch_policy_registry() -> LaunchPolicyRegistry:
    registry = LaunchPolicyRegistry()
    registry.register(RestrictedRemoteAppStrategy())
    registry.register(ControlledLauncherStrategy())
    registry.register(UserAppRemoteAppStrategy())
    registry.register(RestrictedVscodeStrategy())
    registry.register(AdminDesktopStrategy())
    return registry


launch_policy_registry = build_default_launch_policy_registry()
