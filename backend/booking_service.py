"""资源预约服务：支持日/周/月跨用户日历视图、当前用户与他人的区分及软冲突提示。"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException, status

from backend.database import db
from backend.domain_events import BookingMutatedEvent, domain_event_bus

DEFAULT_BOOKING_DURATION_HOURS = 2


def _parse_dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = str(value or "").strip()
    if not text:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "预约时间不能为空")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "预约时间格式不合法") from exc
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


def _format_dt(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value)


def _is_missing_column_error(exc: Exception) -> bool:
    errno = getattr(exc, "errno", None)
    if errno == 1054:
        return True
    text = str(exc).lower()
    return "unknown column" in text and any(col in text for col in ("start_at", "end_at", "pool_id", "app_id"))


class BookingService:
    def __init__(self, db=db):
        self.db = db

    @staticmethod
    def _decorate_row(row: dict[str, Any], *, viewer_user_id: int, is_admin: bool = False) -> dict[str, Any]:
        owner_id = int(row["user_id"])
        is_mine = owner_id == int(viewer_user_id)
        scheduled_str = _format_dt(row.get("scheduled_for")) or ""
        start_val = row.get("start_at") or row.get("scheduled_for")
        start_dt = _parse_dt(start_val) if start_val else None
        end_val = row.get("end_at")
        if end_val is None and start_dt is not None:
            end_str = (start_dt + timedelta(hours=DEFAULT_BOOKING_DURATION_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
        else:
            end_str = _format_dt(end_val)
        start_str = _format_dt(start_val) or scheduled_str

        display_name = str(
            row.get("user_display_name") or row.get("display_name") or row.get("username") or f"用户#{owner_id}"
        ).strip()
        department = str(row.get("user_department") or row.get("department") or "").strip()

        return {
            "id": int(row["id"]),
            "user_id": owner_id,
            "app_name": str(row["app_name"]),
            "pool_id": int(row["pool_id"]) if row.get("pool_id") is not None else None,
            "app_id": int(row["app_id"]) if row.get("app_id") is not None else None,
            "scheduled_for": scheduled_str or start_str,
            "start_at": start_str,
            "end_at": end_str,
            "purpose": str(row.get("purpose") or ""),
            # 隐私边界：他人的详细私人备注默认隐藏，本人与管理员可见
            "note": str(row.get("note") or "") if (is_mine or is_admin) else "",
            "status": str(row.get("status") or "active"),
            "is_mine": is_mine,
            "user_display_name": display_name,
            "user_department": department,
            "created_at": _format_dt(row.get("created_at")),
            "cancelled_at": _format_dt(row.get("cancelled_at")),
        }

    def list_bookings(
        self,
        *,
        user_id: int,
        scope: str = "all",
        start: str | None = None,
        end: str | None = None,
        app_name: str | None = None,
        pool_id: int | None = None,
        include_cancelled: bool = False,
        is_admin: bool = False,
    ) -> list[dict[str, Any]]:
        normalized_scope = str(scope or "all").strip().lower()
        where_parts: list[str] = []
        params: dict[str, Any] = {}

        if normalized_scope == "mine":
            where_parts.append("b.user_id = %(user_id)s")
            params["user_id"] = user_id
        elif not include_cancelled:
            where_parts.append("b.status = 'active'")

        if app_name and str(app_name).strip():
            where_parts.append("b.app_name = %(app_name)s")
            params["app_name"] = str(app_name).strip()

        if pool_id is not None:
            where_parts.append("b.pool_id = %(pool_id)s")
            params["pool_id"] = int(pool_id)

        if start:
            start_dt = _parse_dt(start)
            where_parts.append(
                "COALESCE(b.end_at, DATE_ADD(COALESCE(b.start_at, b.scheduled_for), INTERVAL 2 HOUR)) > %(range_start)s"
            )
            params["range_start"] = start_dt.strftime("%Y-%m-%d %H:%M:%S")
        if end:
            end_dt = _parse_dt(end)
            where_parts.append("COALESCE(b.start_at, b.scheduled_for) < %(range_end)s")
            params["range_end"] = end_dt.strftime("%Y-%m-%d %H:%M:%S")

        where_clause = " AND ".join(where_parts) if where_parts else "1=1"
        try:
            rows = self.db.execute_query(
                f"""
                SELECT
                    b.id,
                    b.user_id,
                    b.app_name,
                    b.pool_id,
                    b.app_id,
                    b.scheduled_for,
                    b.start_at,
                    b.end_at,
                    b.purpose,
                    b.note,
                    b.status,
                    b.created_at,
                    b.cancelled_at,
                    COALESCE(NULLIF(TRIM(u.display_name), ''), u.username, '') AS user_display_name,
                    COALESCE(TRIM(u.department), '') AS user_department
                FROM booking_register b
                LEFT JOIN portal_user u ON u.id = b.user_id
                WHERE {where_clause}
                ORDER BY COALESCE(b.start_at, b.scheduled_for) ASC, b.id DESC
                """,
                params,
            )
        except Exception as exc:
            if not _is_missing_column_error(exc):
                raise
            rows = self._list_bookings_legacy(
                user_id=user_id,
                scope=normalized_scope,
                start=start,
                end=end,
                app_name=app_name,
                include_cancelled=include_cancelled,
            )

        return [
            self._decorate_row(row, viewer_user_id=user_id, is_admin=is_admin)
            for row in rows
        ]

    def _list_bookings_legacy(
        self,
        *,
        user_id: int,
        scope: str,
        start: str | None,
        end: str | None,
        app_name: str | None,
        include_cancelled: bool,
    ) -> list[dict[str, Any]]:
        where_parts: list[str] = []
        params: dict[str, Any] = {}
        if scope == "mine":
            where_parts.append("b.user_id = %(user_id)s")
            params["user_id"] = user_id
        elif not include_cancelled:
            where_parts.append("b.status = 'active'")
        if app_name and str(app_name).strip():
            where_parts.append("b.app_name = %(app_name)s")
            params["app_name"] = str(app_name).strip()
        if start:
            where_parts.append("DATE_ADD(b.scheduled_for, INTERVAL 2 HOUR) > %(range_start)s")
            params["range_start"] = _parse_dt(start).strftime("%Y-%m-%d %H:%M:%S")
        if end:
            where_parts.append("b.scheduled_for < %(range_end)s")
            params["range_end"] = _parse_dt(end).strftime("%Y-%m-%d %H:%M:%S")
        where_clause = " AND ".join(where_parts) if where_parts else "1=1"
        return self.db.execute_query(
            f"""
            SELECT
                b.id,
                b.user_id,
                b.app_name,
                b.scheduled_for,
                b.purpose,
                b.note,
                b.status,
                b.created_at,
                b.cancelled_at,
                COALESCE(NULLIF(TRIM(u.display_name), ''), u.username, '') AS user_display_name,
                COALESCE(TRIM(u.department), '') AS user_department
            FROM booking_register b
            LEFT JOIN portal_user u ON u.id = b.user_id
            WHERE {where_clause}
            ORDER BY b.scheduled_for ASC, b.id DESC
            """,
            params,
        )

    def create_booking(self, *, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        raw_start = payload.get("start_at") or payload.get("scheduled_for")
        if not raw_start:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "请指定预约开始时间")
        start_dt = _parse_dt(raw_start)
        raw_end = payload.get("end_at")
        if raw_end:
            end_dt = _parse_dt(raw_end)
            if end_dt <= start_dt:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "预约结束时间必须晚于开始时间")
        else:
            end_dt = start_dt + timedelta(hours=DEFAULT_BOOKING_DURATION_HOURS)

        start_str = start_dt.strftime("%Y-%m-%d %H:%M:%S")
        end_str = end_dt.strftime("%Y-%m-%d %H:%M:%S")
        params = {
            "user_id": user_id,
            "app_name": str(payload["app_name"]).strip(),
            "pool_id": payload.get("pool_id"),
            "app_id": payload.get("app_id"),
            "scheduled_for": start_str,
            "start_at": start_str,
            "end_at": end_str,
            "purpose": str(payload["purpose"]).strip(),
            "note": str(payload.get("note") or "").strip(),
        }

        with self.db.transaction() as conn:
            try:
                self.db.execute_update(
                    """
                    INSERT INTO booking_register
                        (user_id, app_name, pool_id, app_id, scheduled_for, start_at, end_at, purpose, note, status)
                    VALUES
                        (%(user_id)s, %(app_name)s, %(pool_id)s, %(app_id)s, %(scheduled_for)s,
                         %(start_at)s, %(end_at)s, %(purpose)s, %(note)s, 'active')
                    """,
                    params,
                    conn=conn,
                )
            except Exception as exc:
                if not _is_missing_column_error(exc):
                    raise
                self.db.execute_update(
                    """
                    INSERT INTO booking_register
                        (user_id, app_name, scheduled_for, purpose, note, status)
                    VALUES
                        (%(user_id)s, %(app_name)s, %(scheduled_for)s, %(purpose)s, %(note)s, 'active')
                    """,
                    params,
                    conn=conn,
                )
            inserted = self.db.execute_query(
                "SELECT LAST_INSERT_ID() AS id",
                fetch_one=True,
                conn=conn,
            )
            booking = self._get_booking(
                booking_id=int(inserted["id"]),
                viewer_user_id=user_id,
                conn=conn,
            )

        domain_event_bus.publish(
            BookingMutatedEvent(
                booking_id=int(booking["id"]),
                user_id=user_id,
                app_name=str(booking["app_name"]),
                action="booking_create",
                start_at=str(booking.get("start_at") or ""),
                end_at=str(booking.get("end_at") or ""),
            )
        )
        return booking

    def cancel_booking(self, *, booking_id: int, user_id: int, is_admin: bool = False) -> dict[str, Any]:
        booking = self._get_booking(booking_id=booking_id, viewer_user_id=user_id, is_admin=is_admin)
        if booking is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="预约不存在")
        if not booking["is_mine"] and not is_admin:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="只能取消自己的预约")
        if booking["status"] != "active":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="预约已取消")

        where_owner = "" if is_admin else " AND user_id = %(user_id)s"
        updated = self.db.execute_update(
            f"""
            UPDATE booking_register
            SET status = 'cancelled', cancelled_at = CURRENT_TIMESTAMP
            WHERE id = %(booking_id)s{where_owner} AND status = 'active'
            """,
            {"booking_id": booking_id, "user_id": user_id},
        )
        if updated == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="预约不存在")
        cancelled = self._get_booking(booking_id=booking_id, viewer_user_id=user_id, is_admin=is_admin)
        domain_event_bus.publish(
            BookingMutatedEvent(
                booking_id=int(cancelled["id"]),
                user_id=user_id,
                app_name=str(cancelled["app_name"]),
                action="booking_cancel",
                start_at=str(cancelled.get("start_at") or ""),
                end_at=str(cancelled.get("end_at") or ""),
            )
        )
        return cancelled

    def _get_booking(
        self,
        *,
        booking_id: int,
        viewer_user_id: int,
        is_admin: bool = False,
        conn=None,
    ) -> dict[str, Any] | None:
        try:
            row = self.db.execute_query(
                """
                SELECT
                    b.id,
                    b.user_id,
                    b.app_name,
                    b.pool_id,
                    b.app_id,
                    b.scheduled_for,
                    b.start_at,
                    b.end_at,
                    b.purpose,
                    b.note,
                    b.status,
                    b.created_at,
                    b.cancelled_at,
                    COALESCE(NULLIF(TRIM(u.display_name), ''), u.username, '') AS user_display_name,
                    COALESCE(TRIM(u.department), '') AS user_department
                FROM booking_register b
                LEFT JOIN portal_user u ON u.id = b.user_id
                WHERE b.id = %(booking_id)s
                LIMIT 1
                """,
                {"booking_id": booking_id},
                fetch_one=True,
                conn=conn,
            )
        except Exception as exc:
            if not _is_missing_column_error(exc):
                raise
            row = self.db.execute_query(
                """
                SELECT
                    b.id,
                    b.user_id,
                    b.app_name,
                    b.scheduled_for,
                    b.purpose,
                    b.note,
                    b.status,
                    b.created_at,
                    b.cancelled_at,
                    COALESCE(NULLIF(TRIM(u.display_name), ''), u.username, '') AS user_display_name,
                    COALESCE(TRIM(u.department), '') AS user_department
                FROM booking_register b
                LEFT JOIN portal_user u ON u.id = b.user_id
                WHERE b.id = %(booking_id)s
                LIMIT 1
                """,
                {"booking_id": booking_id},
                fetch_one=True,
                conn=conn,
            )
        if not row:
            return None
        return self._decorate_row(row, viewer_user_id=viewer_user_id, is_admin=is_admin)
