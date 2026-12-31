"""OCP 架构验证测试：策略注册表、领域事件总线、后台任务调度器与双向 ACL。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from backend.background_jobs import BackgroundJobScheduler
from backend.domain_events import (
    AppCatalogMutatedEvent,
    DomainError,
    DomainEvent,
    DomainEventBus,
)
from backend.launch_strategies import (
    ControlledLauncherStrategy,
    LaunchContext,
    LaunchPolicyRegistry,
    LaunchPolicyStrategy,
    ResolvedLaunchParams,
    build_default_launch_policy_registry,
)
from backend.vscode_policy_service import VscodePolicyError


def _make_ctx(user_id: int = 12) -> LaunchContext:
    return LaunchContext(
        user_id=user_id,
        drive_name="UserSpace",
        drive_enabled=True,
        user_drive_path=f"/drive/portal_u{user_id}",
        global_disable_download=True,
        global_disable_upload=True,
    )


def test_launch_policy_registry_supports_ocp_custom_strategy():
    registry = build_default_launch_policy_registry()

    class CustomSandboxStrategy(LaunchPolicyStrategy):
        mode = "custom_cae_sandbox"
        display_name = "自定义 CAE 沙箱"

        def validate_config(self, app, *, vscode_profile_validator=None):
            if not app.get("remote_app"):
                raise VscodePolicyError("missing remote_app")

        def resolve_launch(self, app, ctx):
            return ResolvedLaunchParams(
                remote_app=str(app["remote_app"]),
                remote_app_dir="",
                remote_app_args=f"--sandbox-user={ctx.user_id}",
                disable_copy=False,
                disable_paste=False,
                disable_download=True,
                disable_upload=True,
                enable_audio=True,
                enable_audio_input=False,
                enable_printing=False,
            )

    registry.register(CustomSandboxStrategy())
    assert "custom_cae_sandbox" in registry.supported_modes()

    resolved = registry.get("custom_cae_sandbox").resolve_launch(
        {"remote_app": "||fluent-sandbox"},
        _make_ctx(user_id=42),
    )
    assert resolved.remote_app == "||fluent-sandbox"
    assert resolved.remote_app_args == "--sandbox-user=42"


def test_controlled_launcher_strategy_expands_safe_tokens_and_rejects_unsafe_args():
    strategy = ControlledLauncherStrategy()
    app = {
        "remote_app": "||portal-fluent",
        "remote_app_dir": r"\\tsclient\用户空间",
        "remote_app_args": "--uid={user_id} --drive={drive_name}",
        "disable_copy": 0,
        "disable_paste": 1,
    }
    strategy.validate_config(app)
    resolved = strategy.resolve_launch(app, _make_ctx(user_id=9))

    assert resolved.remote_app == "||portal-fluent"
    assert resolved.remote_app_dir == ""
    assert resolved.remote_app_args == "--uid=9 --drive=UserSpace"
    assert resolved.disable_copy is False
    assert resolved.disable_paste is True
    assert resolved.disable_download is True
    assert resolved.disable_upload is True

    with pytest.raises(VscodePolicyError, match="未登记占位符"):
        strategy.validate_config({"remote_app": "||portal-fluent", "remote_app_args": "--x={password}"})

    with pytest.raises(VscodePolicyError, match="不允许的控制或 Shell 元字符"):
        strategy.validate_config({"remote_app": "||portal-fluent", "remote_app_args": "--uid=1 & calc"})


def test_domain_event_bus_publishes_to_exact_and_base_subscribers_with_unsubscribe():
    bus = DomainEventBus()
    received: list[tuple[str, DomainEvent]] = []

    unsub_base = bus.subscribe(DomainEvent, lambda ev: received.append(("base", ev)))
    bus.subscribe(AppCatalogMutatedEvent, lambda ev: received.append(("specific", ev)))

    event = AppCatalogMutatedEvent(
        action="admin_update_app",
        app_id=5,
        app_name="Fluent",
        actor_id=1,
        actor_username="admin",
    )
    count = bus.publish(event)
    assert count == 2
    assert [tag for tag, _ in received] == ["specific", "base"]

    unsub_base()
    received.clear()
    assert bus.publish(event) == 1
    assert [tag for tag, _ in received] == ["specific"]


def test_domain_error_translates_to_structured_http_exception():
    err = DomainError(409, "slot_conflict", "资源冲突")
    exc = err.to_http_exception()
    assert exc.status_code == 409
    assert exc.detail == {"code": "slot_conflict", "message": "资源冲突"}


def test_background_job_scheduler_registers_and_stops_cleanly():
    scheduler = BackgroundJobScheduler()
    ticks = []
    scheduler.register("sample_job", 1, lambda: ticks.append(1))
    assert [j.name for j in scheduler.list_jobs()] == ["sample_job"]

    async def _run():
        tasks = scheduler.start()
        assert len(tasks) == 1
        await scheduler.stop()
        assert all(t.cancelled() or t.done() for t in tasks)

    asyncio.run(_run())
