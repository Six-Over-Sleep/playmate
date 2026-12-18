"""익명 쪽지 대화방 업무 순서·권한·트랜잭션(#213).

권한은 모두 서버에서 판단한다.
- 최초 발송: 받는 사람은 클라이언트가 보낸 회원 ID가 아니라 게시글/댓글 작성자로 서버가 결정한다.
  (시작한 사람, 받는 사람, 글/댓글)이 같으면 기존 대화방을, 없으면 새 대화방을 쓴다.
  서로 다른 글/댓글로 시작한 대화는 같은 상대여도 합치지 않는다(익명 글끼리 같은 사람임이 드러나지 않게).
- 답장: 화면은 대화방 ID와 본문만 보낸다. 서버가 참여자인지 확인하고 상대를 찾는다.
- 조회·읽음 처리는 SQL WHERE 조건에 현재 회원을 넣어 다른 회원의 대화방·메시지를 읽거나 바꿀 수 없게 한다.
- 차단: 대화방 단위로 기록하고(anonymous_conversation_blocks), 발송 제한은 회원 쌍(member_blocks)으로 한다.
  차단 관계(어느 쪽이든)에서 보낸 메시지는 저장하되 받는 사람에게 숨기고, 보낸 사람에게는 평소와 같은 성공 응답을 준다.
  발송 실패 문구로 "차단당함" 또는 "이 익명 글 작성자가 내가 차단한 사람"임을 추측하지 못하게 하기 위해서다.
메시지 본문은 로그에 남기지 않는다.

DM 알림 후보(#250, 기능 플래그 PLAYMATE_ANONYMOUS_MESSAGE_DM_ENABLED, 기본 OFF)
- 새로 저장한 쪽지(최초 발송·답장 공통)마다 알림 후보 한 건을 같은 트랜잭션에 등록한다. 재전송(같은 client_message_id)은 등록하지 않는다.
- 쪽지 저장이 알림보다 우선이다. 알림 등록은 SAVEPOINT 안에서 짧은 시간 제한으로 실행하고,
  정해 둔 SQL 오류(잠금·실행 시간 제한, 제약 위반, 079 스키마·권한 문제)만 SAVEPOINT로 되돌려 쪽지 저장은 그대로 커밋한다.
  발송은 보장하지 않는다.
- 그 밖의 SQL 오류·연결 끊김·SAVEPOINT 복구 실패·코드 오류는 감추지 않고 올린다(기존 db_cursor 오류 처리를 따른다).
"""
import logging
from typing import Any

import psycopg2
from fastapi import HTTPException
from psycopg2 import errorcodes

from app.core import anonymous_message_dm as dm_config
from app.core.db_connect import db_cursor
from app.core.report_policy import BLOCK_LIST_LIMIT
from app.core.message_policy import (
    CONVERSATION_PAGE_SIZE,
    MESSAGE_PAGE_SIZE,
    NEW_CONVERSATIONS_PER_DAY,
    NEW_CONVERSATIONS_PER_HOUR,
    NEW_MESSAGES_LIMIT,
    PREVIEW_LENGTH,
    SEND_LIMIT_PER_DAY,
    SEND_LIMIT_PER_HOUR,
    UNANSWERED_PER_CONVERSATION,
    UNREAD_COUNT_CAP,
)
from app.services.board_service import (
    _require_board_reader, _can_access_board, _get_board_member, _verified_enrollments,
)
from backend.app.repositories import message_repository as repository
from app.services import notification_writer

logger = logging.getLogger(__name__)

TARGET_NOT_FOUND = "쪽지를 보낼 수 있는 게시글이나 댓글을 찾을 수 없습니다."
CONVERSATION_NOT_FOUND = "대화방을 찾을 수 없습니다."
RECEIVER_UNAVAILABLE = "쪽지를 받을 수 없는 사용자입니다."
BLOCKED_BY_ME = "차단한 대화방입니다. 차단을 해제하면 다시 메시지를 보낼 수 있어요."
BLOCK_NOT_FOUND = "차단 내역을 찾을 수 없습니다."


def _resolve_target(cursor, source_type: str, source_id: int, sender_member_id: int) -> dict[str, Any]:
    if source_type == "POST":
        target = repository.find_post_target(cursor, source_id)
    else:
        target = repository.find_comment_target(cursor, source_id)
    if target is None:
        raise HTTPException(status_code=404, detail=TARGET_NOT_FOUND)
    # 게시판 열람 권한이 없는 회원은 해당 글의 작성자에게도 보낼 수 없다(403/404는 기존 게시판 규칙).
    _require_board_reader(cursor, target["board_id"], sender_member_id)
    if target["receiver_member_id"] == sender_member_id:
        raise HTTPException(status_code=400, detail="자기 자신에게는 쪽지를 보낼 수 없습니다.")
    if target["receiver_status"] != "ACTIVE":
        # 탈퇴·정지 회원. 어떤 상태인지는 알리지 않는다.
        raise HTTPException(status_code=404, detail=RECEIVER_UNAVAILABLE)
    return target


def _too_many(detail: str) -> HTTPException:
    return HTTPException(status_code=429, detail=detail)


def _enforce_send_limits(cursor, sender_member_id: int) -> None:
    """모든 메시지(최초 발송·답장)에 적용하는 전체 빈도 제한."""
    counts = repository.recent_send_counts(cursor, sender_member_id, SEND_LIMIT_PER_DAY)
    if counts["last_hour"] >= SEND_LIMIT_PER_HOUR:
        raise _too_many("쪽지는 1시간에 최대 %d개까지 보낼 수 있습니다." % SEND_LIMIT_PER_HOUR)
    if counts["last_day"] >= SEND_LIMIT_PER_DAY:
        raise _too_many("쪽지는 하루에 최대 %d개까지 보낼 수 있습니다." % SEND_LIMIT_PER_DAY)


def _enforce_new_conversation_limits(cursor, starter_member_id: int) -> None:
    """새 대화방을 여는 발송에만 적용한다(낯선 작성자에게 무더기로 보내는 스팸 방지)."""
    counts = repository.recent_conversation_counts(cursor, starter_member_id, NEW_CONVERSATIONS_PER_DAY)
    if counts["last_hour"] >= NEW_CONVERSATIONS_PER_HOUR:
        raise _too_many("새 대화는 1시간에 최대 %d개까지 시작할 수 있습니다." % NEW_CONVERSATIONS_PER_HOUR)
    if counts["last_day"] >= NEW_CONVERSATIONS_PER_DAY:
        raise _too_many("새 대화는 하루에 최대 %d개까지 시작할 수 있습니다." % NEW_CONVERSATIONS_PER_DAY)


def _enforce_unanswered_limit(cursor, conversation_id: int, sender_member_id: int) -> None:
    """상대가 답하기 전 한 대화방에 연속으로 보낼 수 있는 수. 상대가 답하면 다시 보낼 수 있다."""
    sent = repository.count_unanswered(cursor, conversation_id, sender_member_id, UNANSWERED_PER_CONVERSATION)
    if sent >= UNANSWERED_PER_CONVERSATION:
        raise _too_many(
            "상대방의 답장 전에는 한 대화방에 최대 %d개까지 연속으로 보낼 수 있습니다." % UNANSWERED_PER_CONVERSATION
        )


DM_SAVEPOINT = "anonymous_message_dm"
DM_LOCK_TIMEOUT_MS = 250
DM_STATEMENT_TIMEOUT_MS = 500
# 현재 값(복원용 문자열)과 비교용 밀리초. lock_timeout·statement_timeout의 pg_settings 단위는 ms다.
_READ_TIMEOUTS_SQL = """
    SELECT pg_catalog.current_setting('lock_timeout') AS lock_text,
           pg_catalog.current_setting('statement_timeout') AS statement_text,
           (SELECT s.setting::bigint FROM pg_catalog.pg_settings AS s WHERE s.name = 'lock_timeout') AS lock_ms,
           (SELECT s.setting::bigint FROM pg_catalog.pg_settings AS s WHERE s.name = 'statement_timeout')
               AS statement_ms
"""
# 값은 항상 매개변수로 넘긴다(SQL 문자열에 끼워 넣지 않는다). is_local=true: 현재 트랜잭션 안에서만 유효.
_SET_TIMEOUTS_SQL = """
    SELECT pg_catalog.set_config('lock_timeout', %s, true),
           pg_catalog.set_config('statement_timeout', %s, true)
"""


def _scoped_timeout(current_ms: int, limit_ms: int, current_text: str) -> str:
    """알림 구간에 쓸 값. 기존 값이 더 엄격하면(0 = 제한 없음 제외) 기존 값을 그대로 쓴다."""
    if 0 < current_ms <= limit_ms:
        return current_text
    return f"{limit_ms}ms"


# 알림 구간에서 서비스가 복구하기로 정한 SQLSTATE. SAVEPOINT로 되돌릴 수 있는 오류라도 여기 없으면 복구하지 않는다.
# - 55P03 잠금 대기 제한(lock_timeout), 57014 쿼리 취소(statement_timeout 외에 취소 요청도 같은 코드다)
# - 23xxx 무결성 제약조건(CHECK·FK·UNIQUE 등)
# - 079 미적용·불일치·권한 부족으로 예상되는 오류(테이블·컬럼·객체 없음, ON CONFLICT 대상 인덱스 없음, 권한 없음)
# 그 밖의 오류(40001·40P01 직렬화·교착, 08xxx 연결, 57P01 등 DB 종료, XXxxx 내부 오류, 22xxx 데이터 오류,
# 42601 같은 SQL 작성 오류 등)는 상위 트랜잭션 오류 처리(db_cursor)로 넘긴다. db_connect에는 재시도 정책이 없다.
_DM_RECOVERABLE_CATEGORIES = {
    errorcodes.LOCK_NOT_AVAILABLE: "lock_timeout",
    errorcodes.QUERY_CANCELED: "query_canceled",
    errorcodes.UNDEFINED_TABLE: "schema",
    errorcodes.UNDEFINED_COLUMN: "schema",
    errorcodes.UNDEFINED_OBJECT: "schema",
    errorcodes.INVALID_COLUMN_REFERENCE: "schema",
    errorcodes.INSUFFICIENT_PRIVILEGE: "permission",
}


def _dm_recoverable_category(pgcode: str | None) -> str | None:
    """복구 대상이면 로그 분류, 아니면 None."""
    if pgcode is None:
        return None
    if pgcode.startswith("23"):
        return "constraint"
    return _DM_RECOVERABLE_CATEGORIES.get(pgcode)


def _recover_dm_savepoint(cursor, saved_timeouts, error: psycopg2.Error, category: str) -> None:
    """SAVEPOINT로 알림 구간만 되돌린다. 되돌리기·확인·해제가 실패하면 예외를 그대로 올린다."""
    try:
        cursor.execute(f"ROLLBACK TO SAVEPOINT {DM_SAVEPOINT}")
    except psycopg2.Error as rollback_error:
        logger.warning(
            "anonymous message DM: savepoint rollback failed (category=rollback_failed, error=%s, sqlstate=%s)",
            type(rollback_error).__name__, rollback_error.pgcode,
        )
        raise
    if saved_timeouts is not None:
        # ROLLBACK TO는 SAVEPOINT 이후의 SET LOCAL을 되돌린다. 다르면 저장해 둔 값으로 다시 맞춘다.
        cursor.execute(_READ_TIMEOUTS_SQL)
        current = cursor.fetchone()
        expected = (saved_timeouts["lock_text"], saved_timeouts["statement_text"])
        if (current["lock_text"], current["statement_text"]) != expected:
            cursor.execute(_SET_TIMEOUTS_SQL, expected)
    cursor.execute(f"RELEASE SAVEPOINT {DM_SAVEPOINT}")
    # 본문·회원·Discord 정보·SQL 매개변수·예외 문구는 남기지 않는다.
    logger.warning(
        "anonymous message DM: notification skipped (category=%s, error=%s, sqlstate=%s)",
        category, type(error).__name__, error.pgcode,
    )


def _register_dm_notification(cursor, message_id: int) -> None:
    """방금 저장한 쪽지의 DM 알림 후보를 같은 트랜잭션의 SAVEPOINT 안에서 등록한다.

    순서: SAVEPOINT → 현재 시간 제한 읽기 → 알림 구간 시간 제한(SET LOCAL) → (처음 한 번) 079 준비 확인
          → writer → 시간 제한 복원 → RELEASE.
    _DM_RECOVERABLE_CATEGORIES와 23xxx만 복구한다. SQLSTATE가 없는 psycopg2 오류(연결 끊김 등),
    허용 목록 밖의 SQL 오류, Python 오류는 그대로 올려 쪽지 트랜잭션 전체를 기존 방식대로 실패시킨다.
    """
    ready = dm_config.cached_schema_ready()
    if ready is False:
        return  # 079가 없음을 이미 확인했다. 쪽지마다 SQL·로그를 반복하지 않는다.
    cursor.execute(f"SAVEPOINT {DM_SAVEPOINT}")
    saved_timeouts = None
    try:
        cursor.execute(_READ_TIMEOUTS_SQL)
        saved_timeouts = cursor.fetchone()
        cursor.execute(_SET_TIMEOUTS_SQL, (
            _scoped_timeout(saved_timeouts["lock_ms"], DM_LOCK_TIMEOUT_MS, saved_timeouts["lock_text"]),
            _scoped_timeout(saved_timeouts["statement_ms"], DM_STATEMENT_TIMEOUT_MS,
                            saved_timeouts["statement_text"]),
        ))
        if ready is None:
            ready = dm_config.query_schema_ready(cursor)
            dm_config.remember_schema_ready(ready)
        if ready:
            notification_writer.save_anonymous_message_notification(cursor, message_id)
        # RELEASE는 SET LOCAL을 유지하므로 커밋 전에 원래 값으로 명시해서 되돌린다.
        cursor.execute(_SET_TIMEOUTS_SQL, (saved_timeouts["lock_text"], saved_timeouts["statement_text"]))
    except psycopg2.Error as error:
        category = _dm_recoverable_category(error.pgcode)
        if category is None:
            raise  # SQLSTATE 없음(연결 끊김 등) 또는 복구하기로 정하지 않은 오류
        _recover_dm_savepoint(cursor, saved_timeouts, error, category)
        return
    cursor.execute(f"RELEASE SAVEPOINT {DM_SAVEPOINT}")


def _save(cursor, *, conversation_id: int, sender_member_id: int, receiver_member_id: int,
          source: dict[str, Any], body: str, client_message_id) -> dict[str, Any]:
    """차단 여부 확인 → 저장 → 대화방 마지막 메시지 갱신(한 트랜잭션)."""
    # 발신자 잠금을 잡은 뒤에 확인하므로, 이미 커밋된 차단은 반드시 보인다(lock_pair_senders 참고).
    hidden = repository.is_blocked_between(cursor, sender_member_id, receiver_member_id)
    saved = repository.insert_message(
        cursor,
        conversation_id=conversation_id,
        sender_member_id=sender_member_id,
        receiver_member_id=receiver_member_id,
        source_type=source["source_type"],
        post_id=source["post_id"],
        comment_id=source["comment_id"],
        client_message_id=client_message_id,
        body=body,
        hidden_for_receiver=hidden,
    )
    if saved is None:
        # 발신자 잠금 안에서 키를 먼저 확인했으므로 이론상 없다. 있더라도 기존 행을 반환한다.
        return repository.find_by_client_id(cursor, sender_member_id, client_message_id)
    repository.touch_conversation(cursor, conversation_id, sender_member_id, saved["id"], hidden)
    # 받는 사람에게 숨긴 쪽지(차단 관계)는 알림을 만들지 않는다. writer도 같은 조건을 다시 확인한다.
    if not hidden and dm_config.anonymous_message_dm_enabled():
        _register_dm_notification(cursor, saved["id"])
    return saved


def send_message(sender_member_id: int, source_type: str, source_id: int, body: str, client_message_id) -> dict:
    """게시글·댓글의 '쪽지' 버튼으로 보내는 메시지. 같은 문맥의 대화방이 있으면 이어 쓰고 없으면 만든다.

    같은 client_message_id 재요청은 처음 저장한 결과를 그대로 돌려준다.
    """
    with db_cursor(commit=True) as cursor:
        repository.lock_sender(cursor, sender_member_id)
        existing = repository.find_by_client_id(cursor, sender_member_id, client_message_id)
        if existing is not None:
            return existing

        target = _resolve_target(cursor, source_type, source_id, sender_member_id)
        comment_id = target.get("comment_id") if source_type == "COMMENT" else None
        context_id = comment_id if source_type == "COMMENT" else target["post_id"]
        receiver_member_id = target["receiver_member_id"]
        _enforce_send_limits(cursor, sender_member_id)

        conversation_id = repository.find_context_conversation(
            cursor, sender_member_id, receiver_member_id, source_type, context_id
        )
        if conversation_id is None:
            _enforce_new_conversation_limits(cursor, sender_member_id)
            # 같은 발신자의 요청은 lock_sender로 줄 서므로 중복 생성되지 않고, 혹시 충돌해도 UNIQUE가 막는다.
            conversation_id = repository.create_conversation(
                cursor,
                starter_member_id=sender_member_id,
                recipient_member_id=receiver_member_id,
                source_type=source_type,
                source_id=context_id,
                post_id=target["post_id"],
                comment_id=comment_id,
            )
        else:
            if repository.is_conversation_blocked_by(cursor, conversation_id, sender_member_id):
                raise HTTPException(status_code=403, detail=BLOCKED_BY_ME)
            _enforce_unanswered_limit(cursor, conversation_id, sender_member_id)

        return _save(
            cursor,
            conversation_id=conversation_id,
            sender_member_id=sender_member_id,
            receiver_member_id=receiver_member_id,
            source={"source_type": source_type, "post_id": target["post_id"], "comment_id": comment_id},
            body=body,
            client_message_id=client_message_id,
        )


def _require_conversation(cursor, conversation_id: int, member_id: int) -> dict[str, Any]:
    """참여자가 아니면(없는 대화방 포함) 존재 여부를 구분하지 않고 404."""
    conversation = repository.find_conversation_for_member(cursor, conversation_id, member_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail=CONVERSATION_NOT_FOUND)
    return conversation


def reply(member_id: int, conversation_id: int, body: str, client_message_id) -> dict:
    """대화방 안에서 답장한다. 원문 게시글에 다시 가지 않아도 되며, 원문이 삭제돼도 대화는 이어진다."""
    with db_cursor(commit=True) as cursor:
        repository.lock_sender(cursor, member_id)
        existing = repository.find_by_client_id(cursor, member_id, client_message_id)
        if existing is not None:
            if existing["conversation_id"] != conversation_id:
                raise HTTPException(status_code=409, detail="이미 다른 대화에서 사용한 요청입니다. 다시 시도해주세요.")
            return {**existing, "is_mine": True}

        conversation = _require_conversation(cursor, conversation_id, member_id)
        if conversation["counterpart_status"] != "ACTIVE":
            raise HTTPException(status_code=404, detail=RECEIVER_UNAVAILABLE)
        if repository.is_conversation_blocked_by(cursor, conversation_id, member_id):
            raise HTTPException(status_code=403, detail=BLOCKED_BY_ME)
        _enforce_send_limits(cursor, member_id)
        _enforce_unanswered_limit(cursor, conversation_id, member_id)

        saved = _save(
            cursor,
            conversation_id=conversation_id,
            sender_member_id=member_id,
            receiver_member_id=conversation["counterpart_member_id"],
            source={
                "source_type": conversation["source_type"],
                "post_id": conversation["source_post_id"],
                "comment_id": conversation["source_comment_id"],
            },
            body=body,
            client_message_id=client_message_id,
        )
    return {**saved, "body": body, "is_mine": True}


def _mask_unreadable_source_titles(cursor, rows: list[dict], member_id: int) -> None:
    """목록의 원문 제목도 현재 게시판 권한을 따른다. 게시판·소속 조회는 행마다 반복하지 않는다."""
    post_ids = list({row.get("_source_post_id") for row in rows} - {None})
    if not post_ids:
        return
    cursor.execute(
        """SELECT p.post_id, b.scope_type, b.institution_id, b.program_id, b.cohort_id,
                  b.read_policy, b.write_policy
           FROM posts p JOIN boards b ON b.board_id = p.board_id
           WHERE p.post_id = ANY(%s) AND b.deleted_at IS NULL""",
        (post_ids,),
    )
    boards = {row["post_id"]: row for row in cursor.fetchall()}
    scoped = any(board["scope_type"] != "LEGACY" for board in boards.values())
    member = _get_board_member(cursor, member_id) if scoped else {}
    enrollments = _verified_enrollments(cursor, member_id) if scoped else []
    for row in rows:
        board = boards.get(row.pop("_source_post_id", None))
        if board is None or not _can_access_board(board, member, enrollments, write=False):
            row["source_title"] = None


def list_conversations(member_id: int, before_id: int | None) -> dict:
    with db_cursor(read_only=True) as cursor:
        rows = repository.list_conversations(
            cursor, member_id, before_id, CONVERSATION_PAGE_SIZE + 1, PREVIEW_LENGTH
        )
        _mask_unreadable_source_titles(cursor, rows, member_id)
    has_next = len(rows) > CONVERSATION_PAGE_SIZE
    items = rows[:CONVERSATION_PAGE_SIZE]
    # 커서는 대화방 ID가 아니라 '내가 볼 수 있는 마지막 메시지 ID'(정렬 기준)다.
    next_cursor = items[-1]["cursor_id"] if has_next else None
    return {"items": items, "next_cursor": next_cursor}


def get_conversation(member_id: int, conversation_id: int) -> dict:
    """대화방 머리글 정보. 원문은 지금도 볼 수 있을 때만 제목·이동 정보를 준다(아니면 화면이 대체 제목 표시)."""
    with db_cursor(read_only=True) as cursor:
        conversation = _require_conversation(cursor, conversation_id, member_id)
        source = repository.find_source_post(cursor, conversation["source_post_id"])
        if source is not None:
            try:
                _require_board_reader(cursor, source["board_id"], member_id)
            except HTTPException:
                source = None
        blocked_by_me = repository.is_conversation_blocked_by(cursor, conversation_id, member_id)
    return {
        "id": conversation_id,
        "source_type": conversation["source_type"],
        "source_title": source["title"] if source else None,
        "source_board_id": source["board_id"] if source else None,
        "source_post_id": source["post_id"] if source else None,
        "blocked_by_me": blocked_by_me,
    }


def list_messages(member_id: int, conversation_id: int, before_id: int | None, after_id: int | None) -> dict:
    """대화방 메시지. 기본은 최신 MESSAGE_PAGE_SIZE건, before_id는 이전 페이지, after_id는 새 메시지(증분).

    items는 항상 오래된 → 최신 순이다(화면에 그대로 쌓는다).
    """
    if before_id is not None and after_id is not None:
        raise HTTPException(status_code=422, detail="before_id와 after_id는 함께 보낼 수 없습니다.")
    with db_cursor(read_only=True) as cursor:
        _require_conversation(cursor, conversation_id, member_id)
        if after_id is not None:
            rows = repository.list_conversation_messages(
                cursor, conversation_id, member_id, after_id=after_id, limit=NEW_MESSAGES_LIMIT + 1
            )
            # 새 메시지가 한도를 넘으면 화면이 처음부터 다시 불러오도록 알린다.
            return {"items": rows[:NEW_MESSAGES_LIMIT], "has_more": False, "reset": len(rows) > NEW_MESSAGES_LIMIT}
        rows = repository.list_conversation_messages(
            cursor, conversation_id, member_id, before_id=before_id, limit=MESSAGE_PAGE_SIZE + 1
        )
    has_more = len(rows) > MESSAGE_PAGE_SIZE
    return {"items": list(reversed(rows[:MESSAGE_PAGE_SIZE])), "has_more": has_more, "reset": False}


def mark_read(member_id: int, conversation_id: int, last_message_id: int) -> dict:
    """화면에 표시한 마지막 메시지까지 내가 받은 메시지만 읽음 처리한다. 반복 요청해도 결과가 같다."""
    with db_cursor(commit=True) as cursor:
        _require_conversation(cursor, conversation_id, member_id)
        repository.mark_conversation_read(cursor, conversation_id, member_id, last_message_id)
        conversation_unread = repository.count_conversation_unread(cursor, conversation_id, member_id)
        total = repository.count_unread(cursor, member_id, UNREAD_COUNT_CAP)
    return {
        "conversation_id": conversation_id,
        "unread_count": conversation_unread,
        "total_unread_count": total,
        "capped": total >= UNREAD_COUNT_CAP,
    }


def unread_count(member_id: int) -> dict:
    with db_cursor(read_only=True) as cursor:
        count = repository.count_unread(cursor, member_id, UNREAD_COUNT_CAP)
    return {"unread_count": count, "capped": count >= UNREAD_COUNT_CAP}


def block_conversation(member_id: int, conversation_id: int) -> dict:
    """대화방 상대를 차단한다. 상대 회원 ID는 서버 안에서만 찾는다. 이미 차단했어도 같은 응답."""
    with db_cursor(commit=True) as cursor:
        conversation = _require_conversation(cursor, conversation_id, member_id)
        counterpart = conversation["counterpart_member_id"]
        # 두 회원의 진행 중인 발송이 끝난 뒤 차단을 저장한다. 이후 발송은 커밋된 차단을 반드시 본다.
        repository.lock_pair_senders(cursor, member_id, counterpart)
        repository.insert_conversation_block(cursor, conversation_id, member_id, counterpart)
    return {"blocked": True}


def unblock_conversation(member_id: int, conversation_id: int) -> None:
    """이 대화방에서 내가 건 차단만 해제한다. 같은 상대를 다른 대화방에서도 차단했다면 발송 제한은 유지된다."""
    with db_cursor(commit=True) as cursor:
        conversation = _require_conversation(cursor, conversation_id, member_id)
        counterpart = conversation["counterpart_member_id"]
        repository.lock_pair_senders(cursor, member_id, counterpart)
        if repository.delete_conversation_block(cursor, conversation_id, member_id) is None:
            raise HTTPException(status_code=404, detail=BLOCK_NOT_FOUND)
        repository.release_member_block_if_unused(cursor, member_id, counterpart)


def list_blocks(member_id: int) -> dict:
    with db_cursor(read_only=True) as cursor:
        rows = repository.list_blocks(cursor, member_id, BLOCK_LIST_LIMIT)
        _mask_unreadable_source_titles(cursor, rows, member_id)
    return {"items": rows}
