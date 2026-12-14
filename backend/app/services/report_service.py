"""게시글·댓글·쪽지 공통 신고와 관리자 검토(#213 추가 개발).

요청은 대상 유형과 콘텐츠 ID만 받는다. 서버가 순서대로 확인한다.
  로그인(라우터) → 신고자 잠금·하루 한도 → 대상 존재·열람 권한 → 본인 콘텐츠 여부 → 저장(UNIQUE로 중복 차단)
- 게시글: 기존 post_reactions(REPORT) 저장과 누적 자동 비노출 정책(board_moderation.submit_report)을 그대로 쓴다.
- 댓글·쪽지: content_reports에 저장하고 신고 시점 본문을 스냅샷으로 남긴다.
- 쪽지는 실제 수신자만 신고할 수 있다. 보낸 쪽지·다른 회원의 쪽지·없는 쪽지는 모두 같은 404로 응답한다.
신고했다고 콘텐츠를 지우거나 회원을 정지하지 않는다(게시글 3건 자동 비노출은 기존 정책).
"""
from fastapi import HTTPException

from app.core.db_connect import db_cursor
from app.core.report_policy import ADMIN_PAGE_SIZE, DAILY_LIMIT, SNAPSHOT_MAX_LENGTH
from app.routers.board_moderation import ReportCreate as PostReportCreate
from app.routers.board_moderation import submit_report as submit_post_report
from app.services.board_service import _require_board_reader
from backend.app.repositories import report_repository as repository

ALREADY_REPORTED = {
    "POST": "이미 신고한 게시글입니다.",
    "COMMENT": "이미 신고한 댓글입니다.",
    "MESSAGE": "이미 신고한 쪽지입니다.",
}


def _report_post(cursor, member_id: int, post_id: int, reason: str, detail: str | None) -> bool:
    post = repository.find_report_post(cursor, post_id)
    if post is None:
        raise HTTPException(status_code=404, detail="신고할 수 있는 게시글이 없습니다.")
    _require_board_reader(cursor, post["board_id"], member_id)
    result = submit_post_report(
        cursor, post["board_id"], post_id, member_id, PostReportCreate(reason=reason, details=detail)
    )
    return bool(result["hidden"])


def _report_comment(cursor, member_id: int, comment_id: int, reason: str, detail: str | None) -> None:
    comment = repository.find_report_comment(cursor, comment_id, SNAPSHOT_MAX_LENGTH)
    if comment is None:
        raise HTTPException(status_code=404, detail="신고할 수 있는 댓글이 없습니다.")
    _require_board_reader(cursor, comment["board_id"], member_id)
    if comment["author_member_id"] == member_id:
        raise HTTPException(status_code=403, detail="자신의 댓글은 신고할 수 없습니다.")
    saved = repository.insert_content_report(
        cursor,
        target_type="COMMENT",
        target_id=comment_id,
        reporter_member_id=member_id,
        reported_member_id=comment["author_member_id"],
        post_id=comment["post_id"],
        reason=reason,
        details=detail,
        snapshot=comment["snapshot"],
    )
    if saved is None:
        raise HTTPException(status_code=409, detail=ALREADY_REPORTED["COMMENT"])


def _report_message(cursor, member_id: int, message_id: int, reason: str, detail: str | None) -> None:
    message = repository.find_report_message(cursor, message_id, member_id, SNAPSHOT_MAX_LENGTH)
    if message is None:
        raise HTTPException(status_code=404, detail="신고할 수 있는 받은 쪽지가 없습니다.")
    saved = repository.insert_content_report(
        cursor,
        target_type="MESSAGE",
        target_id=message_id,
        reporter_member_id=member_id,
        reported_member_id=message["sender_member_id"],
        post_id=message["source_post_id"],
        reason=reason,
        details=detail,
        snapshot=message["snapshot"],
    )
    if saved is None:
        raise HTTPException(status_code=409, detail=ALREADY_REPORTED["MESSAGE"])


def submit(member_id: int, target_type: str, target_id: int, reason: str, detail: str | None) -> dict:
    detail = detail or None
    with db_cursor(commit=True) as cursor:
        repository.lock_reporter(cursor, member_id)
        if repository.count_recent_reports(cursor, member_id) >= DAILY_LIMIT:
            raise HTTPException(status_code=429, detail="신고는 하루에 최대 %d건까지 접수할 수 있습니다." % DAILY_LIMIT)
        hidden = False
        if target_type == "POST":
            hidden = _report_post(cursor, member_id, target_id, reason, detail)
        elif target_type == "COMMENT":
            _report_comment(cursor, member_id, target_id, reason, detail)
        else:
            _report_message(cursor, member_id, target_id, reason, detail)
    return {"status": "RECEIVED", "hidden": hidden}


# 관리자 ---------------------------------------------------------------------------------
def admin_list(status: str, page: int) -> dict:
    status_filter = None if status == "ALL" else status
    with db_cursor(read_only=True) as cursor:
        rows = repository.list_content_reports(
            cursor, status_filter, ADMIN_PAGE_SIZE + 1, (page - 1) * ADMIN_PAGE_SIZE
        )
        pending = repository.count_pending(cursor)
    return {
        "items": rows[:ADMIN_PAGE_SIZE],
        "page": page,
        "has_next": len(rows) > ADMIN_PAGE_SIZE,
        "pending_total": pending,
    }


def admin_detail(report_id: int) -> dict:
    with db_cursor(read_only=True) as cursor:
        row = repository.get_content_report(cursor, report_id)
    if row is None:
        raise HTTPException(status_code=404, detail="신고를 찾을 수 없습니다.")
    return row


def admin_update_status(report_id: int, status: str, admin_member_id: int) -> dict:
    with db_cursor(commit=True) as cursor:
        if not repository.update_status(cursor, report_id, status, admin_member_id):
            raise HTTPException(status_code=404, detail="신고를 찾을 수 없습니다.")
        return repository.get_content_report(cursor, report_id)
