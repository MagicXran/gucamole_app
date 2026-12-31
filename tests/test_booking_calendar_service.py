"""资源预约日/周/月跨用户日历服务与工作空间案例发布测试。"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi import HTTPException

from backend.booking_service import BookingService
from backend.case_center_service import CaseCenterService, CaseCenterServiceError


class _FakeBookingDB:
    def __init__(self, rows: list[dict], *, legacy_schema: bool = False):
        self.rows = list(rows)
        self.legacy_schema = legacy_schema
        self.next_id = max((int(r["id"]) for r in self.rows), default=0) + 1
        self.last_query = ""
        self.last_params = {}

    @contextmanager
    def transaction(self):
        yield object()

    def execute_query(self, query: str, params=None, fetch_one: bool = False, conn=None):
        params = params or {}
        self.last_query = query
        self.last_params = dict(params)
        if self.legacy_schema and ("b.start_at" in query or "b.end_at" in query):
            err = RuntimeError("1054 (42S22): Unknown column 'b.start_at' in 'field list'")
            err.errno = 1054  # type: ignore[attr-defined]
            raise err
        if "SELECT LAST_INSERT_ID() AS id" in query:
            return {"id": self.next_id - 1}
        if "WHERE b.id = %(booking_id)s" in query:
            target = next((r for r in self.rows if int(r["id"]) == int(params["booking_id"])), None)
            return dict(target) if target else None

        result = list(self.rows)
        if "b.user_id = %(user_id)s" in query:
            result = [r for r in result if int(r["user_id"]) == int(params["user_id"])]
        if "b.status = 'active'" in query:
            result = [r for r in result if r["status"] == "active"]
        if "b.app_name = %(app_name)s" in query:
            result = [r for r in result if r["app_name"] == params["app_name"]]
        if "b.pool_id = %(pool_id)s" in query:
            result = [r for r in result if r.get("pool_id") == params["pool_id"]]
        return [dict(r) for r in result]

    def execute_update(self, query: str, params=None, conn=None) -> int:
        params = params or {}
        if self.legacy_schema and "start_at" in query:
            err = RuntimeError("1054 (42S22): Unknown column 'start_at' in 'field list'")
            err.errno = 1054  # type: ignore[attr-defined]
            raise err
        if "INSERT INTO booking_register" in query:
            row = {
                "id": self.next_id,
                "user_id": params["user_id"],
                "app_name": params["app_name"],
                "pool_id": params.get("pool_id"),
                "app_id": params.get("app_id"),
                "scheduled_for": params["scheduled_for"],
                "start_at": params.get("start_at", params["scheduled_for"]),
                "end_at": params.get("end_at"),
                "purpose": params["purpose"],
                "note": params.get("note", ""),
                "status": "active",
                "user_display_name": "张三",
                "user_department": "结构室",
                "created_at": "2027-01-01 09:00:00",
                "cancelled_at": None,
            }
            self.rows.append(row)
            self.next_id += 1
            return 1
        if "UPDATE booking_register" in query:
            for row in self.rows:
                if int(row["id"]) == int(params["booking_id"]) and row["status"] == "active":
                    if "user_id = %(user_id)s" in query and int(row["user_id"]) != int(params["user_id"]):
                        return 0
                    row["status"] = "cancelled"
                    row["cancelled_at"] = "2027-01-01 12:00:00"
                    return 1
            return 0
        return 0


def test_list_bookings_all_distinguishes_mine_vs_others_and_redacts_private_note():
    db = _FakeBookingDB([
        {
            "id": 1,
            "user_id": 7,
            "app_name": "Fluent",
            "pool_id": 10,
            "app_id": 12,
            "scheduled_for": "2027-01-02 09:00:00",
            "start_at": "2027-01-02 09:00:00",
            "end_at": "2027-01-02 12:00:00",
            "purpose": "流场稳态计算",
            "note": "仅本人可见的内部参数",
            "status": "active",
            "user_display_name": "张工",
            "user_department": "流体组",
        },
        {
            "id": 2,
            "user_id": 8,
            "app_name": "Fluent",
            "pool_id": 10,
            "app_id": 12,
            "scheduled_for": "2027-01-02 14:00:00",
            "start_at": "2027-01-02 14:00:00",
            "end_at": "2027-01-02 18:00:00",
            "purpose": "连铸坯传热分析",
            "note": "他人私密备注",
            "status": "active",
            "user_display_name": "李工",
            "user_department": "热工组",
        },
    ])
    service = BookingService(db=db)

    records = service.list_bookings(
        user_id=7,
        scope="all",
        start="2027-01-01 00:00:00",
        end="2027-01-08 00:00:00",
    )

    assert len(records) == 2
    mine = next(item for item in records if item["id"] == 1)
    other = next(item for item in records if item["id"] == 2)

    assert mine["is_mine"] is True
    assert mine["note"] == "仅本人可见的内部参数"
    assert other["is_mine"] is False
    assert other["note"] == ""
    assert other["user_display_name"] == "李工"
    assert other["user_department"] == "热工组"
    assert other["purpose"] == "连铸坯传热分析"


def test_create_booking_validates_time_range_and_defaults_duration():
    db = _FakeBookingDB([])
    service = BookingService(db=db)

    with pytest.raises(HTTPException) as exc_info:
        service.create_booking(
            user_id=7,
            payload={
                "app_name": "Fluent",
                "start_at": "2027-01-03 15:00:00",
                "end_at": "2027-01-03 14:00:00",
                "purpose": "非法时间窗",
            },
        )
    assert exc_info.value.status_code == 400

    created = service.create_booking(
        user_id=7,
        payload={
            "app_name": "AutoCAD 2025",
            "scheduled_for": "2027-01-03 09:30:00",
            "purpose": "图纸校审",
            "note": "兼容单点时间字段",
        },
    )
    assert created["start_at"] == "2027-01-03 09:30:00"
    assert created["end_at"] == "2027-01-03 11:30:00"
    assert created["is_mine"] is True


def test_cancel_booking_enforces_owner_or_admin_boundary():
    db = _FakeBookingDB([
        {
            "id": 9,
            "user_id": 8,
            "app_name": "FreeCAD",
            "scheduled_for": "2027-01-04 10:00:00",
            "start_at": "2027-01-04 10:00:00",
            "end_at": "2027-01-04 12:00:00",
            "purpose": "装配件建模",
            "note": "",
            "status": "active",
            "user_display_name": "李工",
            "user_department": "结构组",
        }
    ])
    service = BookingService(db=db)

    with pytest.raises(HTTPException) as exc_info:
        service.cancel_booking(booking_id=9, user_id=7, is_admin=False)
    assert exc_info.value.status_code == 403

    cancelled = service.cancel_booking(booking_id=9, user_id=1, is_admin=True)
    assert cancelled["status"] == "cancelled"


def test_booking_service_falls_back_gracefully_on_legacy_schema():
    db = _FakeBookingDB(
        [
            {
                "id": 3,
                "user_id": 7,
                "app_name": "Fluent",
                "scheduled_for": "2027-01-05 08:00:00",
                "purpose": "老库查询兼容",
                "note": "memo",
                "status": "active",
                "user_display_name": "张工",
                "user_department": "",
            }
        ],
        legacy_schema=True,
    )
    service = BookingService(db=db)

    items = service.list_bookings(user_id=7, scope="all", start="2027-01-05 00:00:00", end="2027-01-06 00:00:00")
    assert len(items) == 1
    assert items[0]["start_at"] == "2027-01-05 08:00:00"
    assert items[0]["end_at"] == "2027-01-05 10:00:00"


class _FakeCaseDB:
    def __init__(self):
        self.inserted = []

    @contextmanager
    def transaction(self):
        yield object()

    def execute_update(self, query: str, params=None, conn=None) -> int:
        self.inserted.append((query.strip().splitlines()[0], dict(params or {})))
        return 1

    def execute_query(self, query: str, params=None, fetch_one: bool = False, conn=None):
        if "LAST_INSERT_ID" in query:
            return {"id": 88}
        return None if fetch_one else []


def test_publish_case_from_workspace_packages_files_and_blocks_system_path(tmp_path: Path):
    user_dir = tmp_path / "portal_u7" / "Cases" / "rolling_mill"
    user_dir.mkdir(parents=True)
    (user_dir / "mesh.vtp").write_text("<VTKFile/>", encoding="utf-8")
    (user_dir / "readme.txt").write_text("demo", encoding="utf-8")

    fake_db = _FakeCaseDB()
    svc = CaseCenterService(db=fake_db, drive_root=tmp_path, case_uid_factory=lambda: "case_ws_001")

    result = svc.publish_case_from_workspace(
        user_id=7,
        source_path="Cases/rolling_mill",
        title="轧机热力耦合标准算例",
        summary="来自用户空间",
    )

    assert result["case_uid"] == "case_ws_001"
    assert result["asset_count"] == 2
    assert Path(result["archive_path"]).is_file()

    with pytest.raises(CaseCenterServiceError) as exc_info:
        svc.publish_case_from_workspace(
            user_id=7,
            source_path="system/tasks/secret",
            title="非法系统目录",
        )
    assert exc_info.value.status_code == 400
