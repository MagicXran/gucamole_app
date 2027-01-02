"""MySQL 仓储层：仿真 App 目录、版本修订、待清理包与任务查询。"""

from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any


def _decode_json(value: Any) -> dict[str, Any]:
    if not value:
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


class MySQLUserAppRepository:
    def __init__(self, db: Any):
        self._db = db

    @contextmanager
    def dedup_lock(self, lock_name: str = "catalog_app:dedup"):
        if hasattr(self._db, "get_connection"):
            conn = self._db.get_connection()
            cursor = None
            locked = False
            try:
                cursor = conn.cursor(dictionary=True)
                cursor.execute("SELECT GET_LOCK(%(lock_name)s, 5) AS locked", {"lock_name": lock_name})
                row = cursor.fetchone() or {"locked": 0}
                if int(row.get("locked") or 0) != 1:
                    raise RuntimeError("应用目录繁忙，请稍后重试")
                locked = True
                yield conn
                conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise
            finally:
                try:
                    if locked and cursor is not None:
                        cursor.execute("SELECT RELEASE_LOCK(%(lock_name)s) AS released", {"lock_name": lock_name})
                        cursor.fetchone()
                finally:
                    if cursor is not None:
                        cursor.close()
                    conn.close()
            return
        yield None

    def get_user_department(self, user_id: int) -> str:
        row = self._db.execute_query(
            "SELECT department FROM portal_user WHERE id = %(uid)s LIMIT 1",
            {"uid": user_id},
            fetch_one=True,
        )
        return str((row or {}).get("department") or "").strip()

    def find_duplicate_name(
        self,
        normalized_name: str,
        *,
        business_category: str | None = None,
        exclude_app_id: int | None = None,
        conn=None,
    ) -> dict[str, Any] | None:
        clauses = ["normalized_name = %(norm)s", "review_status <> 'archived'", "is_active = 1"]
        params: dict[str, Any] = {"norm": normalized_name}
        if business_category:
            clauses.append("business_category = %(cat)s")
            params["cat"] = business_category
        if exclude_app_id is not None:
            clauses.append("id <> %(exclude_id)s")
            params["exclude_id"] = exclude_app_id
        sql = f"SELECT id, name, app_code, business_category FROM catalog_app WHERE {' AND '.join(clauses)} LIMIT 1"
        return self._db.execute_query(sql, params, fetch_one=True, conn=conn)

    def find_app_by_code(
        self,
        app_code: str,
        *,
        exclude_app_id: int | None = None,
        include_archived: bool = False,
        conn=None,
    ) -> dict[str, Any] | None:
        clauses = ["(app_code = %(code)s OR app_key = %(app_key)s)"]
        if not include_archived:
            clauses.append("review_status <> 'archived'")
        params: dict[str, Any] = {"code": app_code, "app_key": f"user-app-{app_code}"}
        if exclude_app_id is not None:
            clauses.append("id <> %(exclude_id)s")
            params["exclude_id"] = exclude_app_id
        sql = f"SELECT id, name, app_code FROM catalog_app WHERE {' AND '.join(clauses)} LIMIT 1"
        return self._db.execute_query(sql, params, fetch_one=True, conn=conn)

    def find_duplicate_artifact(
        self,
        *,
        package_sha256: str | None = None,
        normalized_entry_url: str | None = None,
        exclude_app_id: int | None = None,
        conn=None,
    ) -> dict[str, Any] | None:
        if package_sha256:
            clauses = [
                "v.package_sha256 = %(sha)s",
                "v.review_status <> 'archived'",
                "a.review_status <> 'archived'",
                "a.is_active = 1",
            ]
            params: dict[str, Any] = {"sha": package_sha256}
            if exclude_app_id is not None:
                clauses.append("a.id <> %(exclude_id)s")
                params["exclude_id"] = exclude_app_id
            row = self._db.execute_query(
                f"""
                SELECT a.id, a.name, v.version, 'sha256' AS match_kind
                FROM catalog_app_version v
                JOIN catalog_app a ON a.id = v.app_id
                WHERE {' AND '.join(clauses)}
                LIMIT 1
                """,
                params,
                fetch_one=True,
                conn=conn,
            )
            if row:
                return row

        if normalized_entry_url:
            clauses = [
                "v.normalized_entry_url = %(url)s",
                "v.review_status <> 'archived'",
                "a.review_status <> 'archived'",
                "a.is_active = 1",
            ]
            params = {"url": normalized_entry_url}
            if exclude_app_id is not None:
                clauses.append("a.id <> %(exclude_id)s")
                params["exclude_id"] = exclude_app_id
            row = self._db.execute_query(
                f"""
                SELECT a.id, a.name, v.version, 'entry_url' AS match_kind
                FROM catalog_app_version v
                JOIN catalog_app a ON a.id = v.app_id
                WHERE {' AND '.join(clauses)}
                LIMIT 1
                """,
                params,
                fetch_one=True,
                conn=conn,
            )
            if row:
                return row
        return None

    def get_app(self, app_id: int, *, conn=None) -> dict[str, Any] | None:
        return self._db.execute_query(
            "SELECT * FROM catalog_app WHERE id = %(id)s LIMIT 1",
            {"id": app_id},
            fetch_one=True,
            conn=conn,
        )

    def get_version(self, version_id: int, *, conn=None) -> dict[str, Any] | None:
        row = self._db.execute_query(
            "SELECT * FROM catalog_app_version WHERE id = %(id)s LIMIT 1",
            {"id": version_id},
            fetch_one=True,
            conn=conn,
        )
        if row:
            row["form_config_json"] = _decode_json(row.get("form_config_json"))
        return row

    def list_app_versions(self, app_id: int, *, include_archived: bool = True) -> list[dict[str, Any]]:
        clause = "" if include_archived else "AND review_status <> 'archived'"
        rows = self._db.execute_query(
            f"""
            SELECT * FROM catalog_app_version
            WHERE app_id = %(app_id)s {clause}
            ORDER BY id DESC
            """,
            {"app_id": app_id},
        ) or []
        for row in rows:
            row["form_config_json"] = _decode_json(row.get("form_config_json"))
        return rows

    def create_app(self, payload: dict[str, Any], *, conn=None) -> dict[str, Any]:
        self._db.execute_update(
            """
            INSERT INTO catalog_app (
                app_key, app_code, name, normalized_name, app_kind,
                business_category, runtime_kind, integration_tier,
                sdk_mode, sdk_status, sdk_detection_source, visibility,
                icon, summary, description, owner_user_id, review_status, is_active
            )
            VALUES (
                %(app_key)s, %(app_code)s, %(name)s, %(normalized_name)s, %(app_kind)s,
                %(business_category)s, %(runtime_kind)s, %(integration_tier)s,
                %(sdk_mode)s, %(sdk_status)s, %(sdk_detection_source)s, %(visibility)s,
                %(icon)s, %(summary)s, %(description)s, %(owner_user_id)s, %(review_status)s, 1
            )
            """,
            payload,
            conn=conn,
        )
        return self._db.execute_query(
            "SELECT * FROM catalog_app WHERE app_key = %(app_key)s LIMIT 1",
            {"app_key": payload["app_key"]},
            fetch_one=True,
            conn=conn,
        )

    def update_app(self, app_id: int, fields: dict[str, Any], *, conn=None) -> dict[str, Any]:
        assignments = ", ".join(f"{col} = %({col})s" for col in fields.keys())
        params = {**fields, "id": app_id}
        self._db.execute_update(
            f"UPDATE catalog_app SET {assignments} WHERE id = %(id)s",
            params,
            conn=conn,
        )
        return self.get_app(app_id, conn=conn)

    def create_version(self, payload: dict[str, Any], *, conn=None) -> dict[str, Any]:
        data = {
            **payload,
            "form_config_json": json.dumps(payload.get("form_config_json") or {}, ensure_ascii=False),
        }
        self._db.execute_update(
            """
            INSERT INTO catalog_app_version (
                app_id, version, review_status, package_rel_path, package_sha256,
                package_size_bytes, normalized_entry_url, entry_file, form_config_json, manual_md
            )
            VALUES (
                %(app_id)s, %(version)s, %(review_status)s, %(package_rel_path)s, %(package_sha256)s,
                %(package_size_bytes)s, %(normalized_entry_url)s, %(entry_file)s, %(form_config_json)s, %(manual_md)s
            )
            """,
            data,
            conn=conn,
        )
        row = self._db.execute_query(
            "SELECT * FROM catalog_app_version WHERE app_id = %(app_id)s ORDER BY id DESC LIMIT 1",
            {"app_id": payload["app_id"]},
            fetch_one=True,
            conn=conn,
        )
        if row:
            row["form_config_json"] = _decode_json(row.get("form_config_json"))
        return row

    def update_version(self, version_id: int, fields: dict[str, Any], *, conn=None) -> dict[str, Any]:
        payload = dict(fields)
        if "form_config_json" in payload:
            payload["form_config_json"] = json.dumps(payload["form_config_json"] or {}, ensure_ascii=False)
        assignments = ", ".join(f"{col} = %({col})s" for col in payload.keys())
        self._db.execute_update(
            f"UPDATE catalog_app_version SET {assignments} WHERE id = %(id)s",
            {**payload, "id": version_id},
            conn=conn,
        )
        return self.get_version(version_id, conn=conn)

    def archive_other_published_versions(
        self,
        app_id: int,
        keep_version_id: int,
        *,
        mark_purge_pending: bool,
        conn=None,
    ) -> int:
        purge_sql = ", purge_pending = 1" if mark_purge_pending else ""
        return self._db.execute_update(
            f"""
            UPDATE catalog_app_version
            SET review_status = 'archived' {purge_sql}
            WHERE app_id = %(app_id)s
              AND id <> %(keep_id)s
              AND review_status IN ('published', 'approved')
            """,
            {"app_id": app_id, "keep_id": keep_version_id},
            conn=conn,
        )

    def list_apps_for_plaza(self) -> list[dict[str, Any]]:
        rows = self._db.execute_query(
            """
            SELECT
                a.*,
                u.username AS owner_username,
                u.display_name AS owner_display_name,
                u.department AS owner_department,
                pv.version AS published_version,
                pv.entry_file AS published_entry_file,
                pv.normalized_entry_url AS published_entry_url,
                pv.package_rel_path AS published_package_rel_path,
                pv.form_config_json AS published_form_config_json,
                pv.manual_md AS published_manual_md
            FROM catalog_app a
            LEFT JOIN portal_user u ON u.id = a.owner_user_id
            LEFT JOIN catalog_app_version pv ON pv.id = a.published_version_id
            WHERE a.is_active = 1
              AND a.review_status = 'published'
              AND a.published_version_id IS NOT NULL
              AND a.app_kind <> 'simulation_runtime'
            ORDER BY a.updated_at DESC, a.id DESC
            """
        ) or []
        for row in rows:
            row["published_form_config_json"] = _decode_json(row.get("published_form_config_json"))
        return rows

    def list_apps_by_owner(self, owner_user_id: int) -> list[dict[str, Any]]:
        rows = self._db.execute_query(
            """
            SELECT
                a.*,
                pv.version AS published_version,
                ev.version AS editing_version,
                ev.review_status AS editing_review_status,
                ev.reject_reason AS editing_reject_reason,
                ev.form_config_json AS editing_form_config_json
            FROM catalog_app a
            LEFT JOIN catalog_app_version pv ON pv.id = a.published_version_id
            LEFT JOIN catalog_app_version ev ON ev.id = a.editing_version_id
            WHERE a.owner_user_id = %(uid)s
              AND a.review_status <> 'archived'
              AND a.is_active = 1
            ORDER BY a.updated_at DESC, a.id DESC
            """,
            {"uid": owner_user_id},
        ) or []
        for row in rows:
            row["editing_form_config_json"] = _decode_json(row.get("editing_form_config_json"))
        return rows

    def list_apps_for_admin(self, status_filter: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        extra = ""
        if status_filter == "pending_review":
            extra = "AND (a.review_status = 'pending_review' OR ev.review_status = 'pending_review')"
        elif status_filter:
            extra = "AND a.review_status = %(status_filter)s"
            params["status_filter"] = status_filter
        rows = self._db.execute_query(
            f"""
            SELECT
                a.*,
                u.username AS owner_username,
                u.display_name AS owner_display_name,
                u.department AS owner_department,
                pv.version AS published_version,
                ev.version AS editing_version,
                ev.review_status AS editing_review_status,
                ev.reject_reason AS editing_reject_reason,
                ev.package_sha256 AS editing_package_sha256,
                ev.normalized_entry_url AS editing_entry_url,
                ev.entry_file AS editing_entry_file,
                ev.form_config_json AS editing_form_config_json
            FROM catalog_app a
            LEFT JOIN portal_user u ON u.id = a.owner_user_id
            LEFT JOIN catalog_app_version pv ON pv.id = a.published_version_id
            LEFT JOIN catalog_app_version ev ON ev.id = a.editing_version_id
            WHERE a.app_kind <> 'simulation_runtime' {extra}
            ORDER BY
                CASE WHEN ev.review_status = 'pending_review' OR a.review_status = 'pending_review' THEN 0 ELSE 1 END,
                a.updated_at DESC,
                a.id DESC
            """,
            params,
        ) or []
        for row in rows:
            row["editing_form_config_json"] = _decode_json(row.get("editing_form_config_json"))
        return rows

    def cancel_active_tasks_for_app(self, app_id: int) -> int:
        return self._db.execute_update(
            """
            UPDATE platform_task
            SET cancel_requested = 1
            WHERE app_id = %(app_id)s
              AND status IN ('submitted', 'queued', 'assigned', 'preparing', 'running', 'uploading')
            """,
            {"app_id": app_id},
        )

    def count_active_tasks_for_app(self, app_id: int) -> int:
        row = self._db.execute_query(
            """
            SELECT COUNT(*) AS cnt
            FROM platform_task
            WHERE app_id = %(app_id)s
              AND status IN ('submitted', 'queued', 'assigned', 'preparing', 'running', 'uploading')
            """,
            {"app_id": app_id},
            fetch_one=True,
        ) or {"cnt": 0}
        return int(row.get("cnt") or 0)

    def list_purge_pending_versions(self) -> list[dict[str, Any]]:
        return self._db.execute_query(
            """
            SELECT id, app_id, version, package_rel_path
            FROM catalog_app_version
            WHERE purge_pending = 1
              AND purged_at IS NULL
              AND review_status = 'archived'
            ORDER BY id ASC
            """
        ) or []

    def mark_version_purged(self, version_id: int) -> None:
        self._db.execute_update(
            "UPDATE catalog_app_version SET purged_at = NOW(), purge_pending = 0 WHERE id = %(id)s",
            {"id": version_id},
        )
