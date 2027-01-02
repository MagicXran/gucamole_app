"""
User-facing platform task query and cancellation service.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class TaskServiceError(RuntimeError):
    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


@dataclass
class TaskService:
    repo: Any

    def list_tasks(self, *, user_id: int):
        return self.repo.list_tasks_for_user(user_id)

    def get_task(self, *, user_id: int, task_id: str):
        task = self.repo.get_task_by_task_id_for_user(task_id, user_id)
        if not task:
            raise TaskServiceError(404, "task_not_found", "task does not exist")
        return task

    def get_task_logs(self, *, user_id: int, task_id: str):
        task = self.get_task(user_id=user_id, task_id=task_id)
        return {"items": self.repo.list_task_logs(task.get("id"))}

    def get_task_artifacts(self, *, user_id: int, task_id: str):
        task = self.get_task(user_id=user_id, task_id=task_id)
        return {"items": self.repo.list_task_artifacts(task.get("id"))}

    def cancel_task(self, *, user_id: int, task_id: str):
        task = self.repo.get_task_by_task_id_for_user(task_id, user_id)
        if not task:
            raise TaskServiceError(404, "task_not_found", "task does not exist")

        cancelled = self.repo.cancel_queued_task(task_id, user_id)
        if cancelled:
            return cancelled

        cancel_requested = self.repo.request_cancel_active_task(task_id, user_id)
        if cancel_requested:
            return cancel_requested

        raise TaskServiceError(409, "task_not_cancellable", "task cannot be cancelled in its current state")
