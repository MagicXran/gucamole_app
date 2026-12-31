"""后台周期任务注册表（OCP 扩展：新增维护任务无需改写 app.py 主循环）。"""

from __future__ import annotations

import asyncio
import inspect
import logging
from dataclasses import dataclass
from typing import Any, Callable

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PeriodicJobSpec:
    name: str
    interval_seconds: int
    runner: Callable[[], Any]


class BackgroundJobScheduler:
    """管理所有已注册后台周期任务，单任务异常隔离、关闭时统一取消。"""

    def __init__(self) -> None:
        self._jobs: dict[str, PeriodicJobSpec] = {}
        self._tasks: list[asyncio.Task] = []

    def register(self, name: str, interval_seconds: int, runner: Callable[[], Any]) -> None:
        key = str(name or "").strip()
        if not key:
            raise ValueError("job name 不能为空")
        self._jobs[key] = PeriodicJobSpec(
            name=key,
            interval_seconds=max(1, int(interval_seconds)),
            runner=runner,
        )

    def list_jobs(self) -> list[PeriodicJobSpec]:
        return list(self._jobs.values())

    async def _run_job_loop(self, spec: PeriodicJobSpec) -> None:
        while True:
            await asyncio.sleep(spec.interval_seconds)
            try:
                result = spec.runner()
                if inspect.isawaitable(result):
                    await result
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("后台任务执行异常: %s", spec.name)

    def start(self) -> list[asyncio.Task]:
        self._tasks = [
            asyncio.create_task(self._run_job_loop(spec), name=f"portal-job:{spec.name}")
            for spec in self._jobs.values()
        ]
        return list(self._tasks)

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._tasks.clear()
