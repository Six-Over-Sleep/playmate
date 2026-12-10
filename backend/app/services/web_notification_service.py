"""Web notifications: safe presentation, cursor pagination and transaction ownership."""
import base64
import binascii
from datetime import datetime, timezone

from fastapi import HTTPException

from app.core.db_connect import db_cursor
from backend.app.repositories import notification_repository as repository

MAX_ID = 2**63 - 1
CATEGORIES = {"all", "comment", "like"}
MESSAGES = {
    "POST_COMMENT": "내 게시물에 {name}님이 댓글을 달았습니다.",
    "COMMENT_REPLY": "내 댓글에 {name}님이 답글을 달았습니다.",
    "POST_LIKE": "내 게시물에 {name}님이 좋아요를 눌렀습니다.",
    "COMMENT_LIKE": "내 댓글에 {name}님이 좋아요를 눌렀습니다.",
}


def _encode_cursor(created_at: datetime, notification_id: int) -> str:
    raw = f"{created_at.astimezone(timezone.utc).isoformat()}|{notification_id}"
    return base64.urlsafe_b64encode(raw.encode("ascii")).decode("ascii")


def _decode_cursor(token: str | None):
    if token is None:
        return None
    try:
        if not token or len(token) > 160:
            raise ValueError("invalid cursor length")
        raw = base64.b64decode(token, altchars=b"-_", validate=True).decode("ascii")
        timestamp, raw_id = raw.split("|")
        created_at = datetime.fromisoformat(timestamp)
        notification_id = int(raw_id)
        if created_at.tzinfo is None or not (1 <= notification_id <= MAX_ID):
            raise ValueError("invalid cursor value")
        if _encode_cursor(created_at, notification_id) != token:
            raise ValueError("noncanonical cursor")
        return created_at, notification_id
    except (ValueError, UnicodeError, binascii.Error, OverflowError) as exc:
        raise HTTPException(status_code=422, detail="잘못된 알림 페이지 커서입니다.") from exc


def _present(row):
    kind = row["type"]
    is_like = kind in {"POST_LIKE", "COMMENT_LIKE"}
    name = "익명" if is_like else (row["display_name"] or "익명")
    return {
        "notification_id": row["notification_id"],
        "type": kind,
        "category": "like" if is_like else "comment",
        "message": MESSAGES[kind].format(name=name),
        "preview_text": None if is_like else row["preview_text"],
        "board_id": row["board_id"],
        "post_id": row["post_id"],
        "comment_id": row["comment_id"],
        "post_title": row["post_title"],
        "created_at": row["created_at"],
        "read_at": row["read_at"],
        "is_read": row["read_at"] is not None,
    }


def list_notifications(member_id: int, category: str = "all", limit: int = 20,
                       cursor_token: str | None = None) -> dict:
    if category not in CATEGORIES or not 1 <= limit <= 50:
        raise HTTPException(status_code=422, detail="잘못된 알림 조회 조건입니다.")
    before = _decode_cursor(cursor_token)
    with db_cursor(read_only=True) as cursor:
        rows = repository.list_notifications(cursor, member_id, category, limit, before)
    page = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        next_cursor = _encode_cursor(page[-1]["created_at"], page[-1]["notification_id"])
    return {"items": [_present(row) for row in page], "next_cursor": next_cursor}


def unread_counts(member_id: int) -> dict:
    with db_cursor(read_only=True) as cursor:
        counts = repository.unread_counts(cursor, member_id)
    return {key: int(counts[key]) for key in ("total", "comment", "like")}


def mark_read(member_id: int, notification_id: int) -> dict:
    if not 1 <= notification_id <= MAX_ID:
        raise HTTPException(status_code=422, detail="잘못된 알림 ID입니다.")
    with db_cursor(commit=True) as cursor:
        if not repository.mark_read(cursor, member_id, notification_id):
            raise HTTPException(status_code=404, detail="알림을 찾을 수 없습니다.")
    return {"notification_id": notification_id, "is_read": True}


def mark_all_read(member_id: int) -> dict:
    with db_cursor(commit=True) as cursor:
        updated_count = repository.mark_all_read(cursor, member_id)
    return {"updated_count": updated_count}
