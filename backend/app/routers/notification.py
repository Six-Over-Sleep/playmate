"""Authenticated web notification API. Only the session determines the recipient."""
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response

from app.core.auth import get_current_member_id
from backend.app.schemas.notification import (
    NotificationCategory, NotificationPage, NotificationUnreadCounts,
    NotificationReadResult, NotificationReadAllResult,
)
from backend.app.services import web_notification_service as service

router = APIRouter(prefix="/api/notifications", tags=["notifications"])
MemberId = Annotated[int, Depends(get_current_member_id)]


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"


@router.get("", response_model=NotificationPage)
def list_notifications(
    response: Response, member_id: MemberId,
    category: NotificationCategory = "all",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query(max_length=160)] = None,
):
    _no_store(response)
    return service.list_notifications(member_id, category, limit, cursor)


@router.get("/unread-count", response_model=NotificationUnreadCounts)
def unread_counts(response: Response, member_id: MemberId):
    _no_store(response)
    return service.unread_counts(member_id)


@router.patch("/read-all", response_model=NotificationReadAllResult)
def mark_all_read(response: Response, member_id: MemberId):
    _no_store(response)
    return service.mark_all_read(member_id)


@router.patch("/{notification_id}/read", response_model=NotificationReadResult)
def mark_read(
    response: Response, member_id: MemberId,
    notification_id: Annotated[int, Path(ge=1, le=service.MAX_ID)],
):
    _no_store(response)
    return service.mark_read(member_id, notification_id)
