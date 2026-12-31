from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query, Request

from backend.audit import log_action
from backend.auth import get_current_user
from backend.booking_service import BookingService
from backend.models import BookingCreateRequest, BookingRecordResponse, UserInfo
from backend.request_utils import get_client_ip

router = APIRouter(prefix="/api/bookings", tags=["bookings"])
service = BookingService()


def _client_ip(request: Request) -> str | None:
    return get_client_ip(request, default="") or None


@router.get("", response_model=list[BookingRecordResponse])
def list_bookings(
    scope: Literal["all", "mine"] = Query(default="all"),
    start: Optional[str] = Query(default=None),
    end: Optional[str] = Query(default=None),
    app_name: Optional[str] = Query(default=None),
    pool_id: Optional[int] = Query(default=None, ge=1),
    include_cancelled: bool = Query(default=False),
    user: UserInfo = Depends(get_current_user),
):
    return service.list_bookings(
        user_id=user.user_id,
        scope=scope,
        start=start,
        end=end,
        app_name=app_name,
        pool_id=pool_id,
        include_cancelled=include_cancelled,
        is_admin=user.is_admin,
    )


@router.post("", response_model=BookingRecordResponse)
def create_booking(
    payload: BookingCreateRequest,
    request: Request,
    user: UserInfo = Depends(get_current_user),
):
    booking = service.create_booking(user_id=user.user_id, payload=payload.model_dump())
    log_action(
        user_id=user.user_id,
        username=user.username,
        action="booking_create",
        target_type="booking",
        target_id=booking["id"],
        target_name=booking["app_name"],
        detail={
            "scheduled_for": booking["scheduled_for"],
            "start_at": booking.get("start_at"),
            "end_at": booking.get("end_at"),
            "purpose": booking["purpose"],
            "status": booking["status"],
        },
        ip_address=_client_ip(request),
    )
    return booking


@router.post("/{booking_id}/cancel", response_model=BookingRecordResponse)
def cancel_booking(
    booking_id: int,
    request: Request,
    user: UserInfo = Depends(get_current_user),
):
    booking = service.cancel_booking(
        booking_id=booking_id,
        user_id=user.user_id,
        is_admin=user.is_admin,
    )
    log_action(
        user_id=user.user_id,
        username=user.username,
        action="booking_cancel",
        target_type="booking",
        target_id=booking["id"],
        target_name=booking["app_name"],
        detail={"status": booking["status"]},
        ip_address=_client_ip(request),
    )
    return booking
