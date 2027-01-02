"""
MySQL-backed repository for platform task query and cancellation.
"""

from __future__ import annotations

import json


class MySQLTaskRepository:
    def __init__(self, db):
        self._db = db

    @staticmethod
    def _decode_json(value):
        if value in (None, ""):
            return None
        if isinstance(value, (dict, list)):
            return value
        return json.loads(value)

    def get_task_by_task_id_for_user(self, task_id: str, user_id: int):
        row = self._db.execute_query(
            """
            SELECT *
            FROM platform_task
            WHERE task_id = %(task_id)s
              AND user_id = %(user_id)s
            LIMIT 1
            """,
            {"task_id": task_id, "user_id": user_id},
            fetch_one=True,
        )
        if row:
            row["params_json"] = self._decode_json(row.get("params_json"))
            row["result_summary_json"] = self._decode_json(row.get("result_summary_json"))
        return row

    def list_tasks_for_user(self, user_id: int):
        rows = self._db.execute_query(
            """
            SELECT task_id, status, task_kind, executor_key, entry_path, created_at, assigned_at, started_at, ended_at
            FROM platform_task
            WHERE user_id = %(user_id)s
            ORDER BY id DESC
            """,
            {"user_id": user_id},
        )
        for row in rows:
            for key in ("created_at", "assigned_at", "started_at", "ended_at"):
                if row.get(key) is not None:
                    row[key] = str(row[key])
        return rows

    def list_task_logs(self, task_db_id: int):
        return self._db.execute_query(
            """
            SELECT seq_no, level, message, created_at
            FROM platform_task_log
            WHERE task_id = %(task_db_id)s
            ORDER BY seq_no ASC, id ASC
            """,
            {"task_db_id": task_db_id},
        )

    def list_task_artifacts(self, task_db_id: int):
        return self._db.execute_query(
            """
            SELECT artifact_kind, display_name, relative_path, minio_bucket, minio_object_key, external_url, size_bytes, created_at
            FROM platform_task_artifact
            WHERE task_id = %(task_db_id)s
            ORDER BY id ASC
            """,
            {"task_db_id": task_db_id},
        )

    def cancel_queued_task(self, task_id: str, user_id: int):
        updated = self._db.execute_update(
            """
            UPDATE platform_task
            SET status = 'cancelled',
                cancel_requested = 0,
                ended_at = NOW()
            WHERE task_id = %(task_id)s
              AND user_id = %(user_id)s
              AND status IN ('queued', 'submitted')
            """,
            {"task_id": task_id, "user_id": user_id},
        )
        if updated <= 0:
            return None
        task = self.get_task_by_task_id_for_user(task_id, user_id)
        if task:
            self._db.execute_update(
                """
                UPDATE launch_queue
                SET status = 'cancelled',
                    cancel_reason = 'user',
                    cancelled_at = NOW()
                WHERE platform_task_id = %(task_db_id)s
                  AND user_id = %(user_id)s
                  AND status IN ('queued', 'ready', 'launching')
                """,
                {"task_db_id": task["id"], "user_id": user_id},
            )
        return task

    def request_cancel_active_task(self, task_id: str, user_id: int):
        updated = self._db.execute_update(
            """
            UPDATE platform_task
            SET cancel_requested = 1
            WHERE task_id = %(task_id)s
              AND user_id = %(user_id)s
              AND status IN ('assigned', 'preparing', 'running', 'uploading')
            """,
            {"task_id": task_id, "user_id": user_id},
        )
        if updated <= 0:
            return None
        return self.get_task_by_task_id_for_user(task_id, user_id)
