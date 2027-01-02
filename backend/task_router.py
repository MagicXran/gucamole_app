"""
User-facing platform task query and cancellation APIs.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from backend.auth import get_current_user
from backend.database import db
from backend.models import UserInfo
from backend.task_repository import MySQLTaskRepository
from backend.task_service import TaskService, TaskServiceError

router = APIRouter(prefix="/api/tasks", tags=["tasks"])
task_service = TaskService(repo=MySQLTaskRepository(db))


def _translate_error(exc: TaskServiceError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    )


@router.get("")
def list_tasks(user: UserInfo = Depends(get_current_user)):
    return task_service.list_tasks(user_id=user.user_id)


@router.get("/{task_id}")
def get_task(task_id: str, user: UserInfo = Depends(get_current_user)):
    try:
        return task_service.get_task(user_id=user.user_id, task_id=task_id)
    except TaskServiceError as exc:
        raise _translate_error(exc)


@router.get("/{task_id}/logs")
def get_task_logs(task_id: str, user: UserInfo = Depends(get_current_user)):
    try:
        return task_service.get_task_logs(user_id=user.user_id, task_id=task_id)
    except TaskServiceError as exc:
        raise _translate_error(exc)


@router.get("/{task_id}/artifacts")
def get_task_artifacts(task_id: str, user: UserInfo = Depends(get_current_user)):
    try:
        return task_service.get_task_artifacts(user_id=user.user_id, task_id=task_id)
    except TaskServiceError as exc:
        raise _translate_error(exc)


@router.post("/{task_id}/cancel")
def cancel_task(task_id: str, user: UserInfo = Depends(get_current_user)):
    try:
        return task_service.cancel_task(user_id=user.user_id, task_id=task_id)
    except TaskServiceError as exc:
        raise _translate_error(exc)
