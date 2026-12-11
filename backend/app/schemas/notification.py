"""Public web notification response contracts; internal actor IDs never serialized."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

NotificationCategory = Literal["all", "comment", "like"]
NotificationKind = Literal["POST_COMMENT", "COMMENT_REPLY", "POST_LIKE", "COMMENT_LIKE"]


class NotificationItem(BaseModel):
    notification_id: int
    type: NotificationKind
    category: Literal["comment", "like"]
    message: str
    preview_text: str | None = None
    board_id: int
    post_id: int
    comment_id: int | None = None
    post_title: str
    created_at: datetime
    read_at: datetime | None = None
    is_read: bool


class NotificationPage(BaseModel):
    items: list[NotificationItem]
    next_cursor: str | None = None


class NotificationUnreadCounts(BaseModel):
    total: int = Field(ge=0)
    comment: int = Field(ge=0)
    like: int = Field(ge=0)


class NotificationReadResult(BaseModel):
    notification_id: int
    is_read: Literal[True]


class NotificationReadAllResult(BaseModel):
    updated_count: int = Field(ge=0)
