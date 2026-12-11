"""댓글·쪽지 신고(content_reports)와 관리자 검토 SQL(#213 추가 개발).

게시글 신고는 기존 post_reactions(REPORT)와 routers/board_moderation.submit_report를 그대로 쓴다.
모든 함수는 호출자가 연 db_cursor(RealDictCursor)를 받고, 값은 %s 파라미터로만 전달한다.
신고 대상 작성자(피신고자) ID는 서버가 콘텐츠에서 찾고, 일반 사용자 응답에는 넣지 않는다.
"""
from typing import Any

from backend.app.repositories.message_repository import _SOURCE_POST_GUARD


def find_report_post(cursor, post_id: int) -> dict[str, Any] | None:
    """게시글 신고 전 소속 게시판을 찾는다(삭제·숨김 여부와 본인 글은 submit_report가 다시 검사)."""
    cursor.execute(
        """
        SELECT board_id
        FROM posts
        WHERE post_id = %s AND post_type = 'BOARD' AND board_id IS NOT NULL AND deleted_at IS NULL
        """,
        (post_id,),
    )
    return cursor.fetchone()


def find_report_comment(cursor, comment_id: int, snapshot_length: int) -> dict[str, Any] | None:
    """신고할 댓글(삭제되지 않음, 일반 게시판의 공개 글)과 작성자·본문 스냅샷."""
    cursor.execute(
        f"""
        SELECT c.author_member_id, LEFT(c.body, %s) AS snapshot, p.post_id, p.board_id
        FROM comments AS c
        JOIN posts AS p ON p.post_id = c.post_id
        WHERE c.comment_id = %s AND c.deleted_at IS NULL AND {_SOURCE_POST_GUARD}
        """,
        (snapshot_length, comment_id),
    )
    return cursor.fetchone()


def find_report_message(cursor, message_id: int, receiver_member_id: int, snapshot_length: int):
    """내가 받은(보이는) 쪽지만 신고할 수 있다. 보낸 쪽지·다른 회원의 쪽지는 None."""
    cursor.execute(
        """
        SELECT sender_member_id, LEFT(body, %s) AS snapshot, source_post_id
        FROM anonymous_messages
        WHERE message_id = %s AND receiver_member_id = %s AND NOT hidden_for_receiver
        """,
        (snapshot_length, message_id, receiver_member_id),
    )
    return cursor.fetchone()


def lock_reporter(cursor, reporter_member_id: int) -> None:
    """같은 회원의 동시 신고를 순서대로 처리해 하루 신고 한도를 정확히 지킨다(다른 기능과 무관한 advisory lock)."""
    cursor.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"playmate:report:{reporter_member_id}",),
    )


def count_recent_reports(cursor, reporter_member_id: int) -> int:
    """최근 24시간 신고 수(댓글·쪽지 + 게시글). 두 테이블 모두 (신고자, 시각) 인덱스로 센다."""
    cursor.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM content_reports
             WHERE reporter_member_id = %s AND created_at > NOW() - INTERVAL '1 day')
          + (SELECT COUNT(*) FROM post_reactions
             WHERE member_id = %s AND reaction_type = 'REPORT'
               AND created_at > LOCALTIMESTAMP - INTERVAL '1 day') AS count
        """,
        (reporter_member_id, reporter_member_id),
    )
    return int(cursor.fetchone()["count"])


def insert_content_report(
    cursor,
    *,
    target_type: str,
    target_id: int,
    reporter_member_id: int,
    reported_member_id: int,
    post_id: int | None,
    reason: str,
    details: str | None,
    snapshot: str,
) -> int | None:
    """중복 신고는 UNIQUE 제약으로 막는다. 이미 신고했으면 None(동시 요청도 한 건만 저장)."""
    cursor.execute(
        """
        INSERT INTO content_reports (
            target_type, target_id, reporter_member_id, reported_member_id,
            post_id, reason, details, content_snapshot
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (target_type, target_id, reporter_member_id) DO NOTHING
        RETURNING report_id
        """,
        (target_type, target_id, reporter_member_id, reported_member_id,
         post_id, reason, details, snapshot),
    )
    row = cursor.fetchone()
    return row["report_id"] if row else None


# 관리자 전용 조회 -----------------------------------------------------------------------
_ADMIN_COLUMNS = """
    r.report_id, r.target_type, r.target_id, r.reason, r.details,
    LEFT(r.content_snapshot, 120) AS preview,
    r.status, r.created_at, r.resolved_at,
    COALESCE(NULLIF(reporter.nickname, ''), '탈퇴 회원') AS reporter_name,
    COALESCE(NULLIF(reported.nickname, ''), '알 수 없음') AS reported_name,
    p.board_id, p.post_id
"""
_ADMIN_JOINS = """
    LEFT JOIN members AS reporter ON reporter.member_id = r.reporter_member_id
    LEFT JOIN members AS reported ON reported.member_id = r.reported_member_id
    LEFT JOIN posts AS p
        ON p.post_id = r.post_id
       AND p.deleted_at IS NULL
       AND COALESCE(p.post_status, 'PUBLISHED') = 'PUBLISHED'
"""


def list_content_reports(cursor, status: str | None, limit: int, offset: int) -> list[dict[str, Any]]:
    """상태별 최신순. status가 있으면 (status, report_id DESC) 인덱스 순서대로 limit건만 읽는다."""
    where = "WHERE r.status = %s" if status else ""
    params: list[Any] = [status] if status else []
    cursor.execute(
        f"""
        SELECT {_ADMIN_COLUMNS}
        FROM content_reports AS r
        {_ADMIN_JOINS}
        {where}
        ORDER BY r.report_id DESC
        LIMIT %s OFFSET %s
        """,
        [*params, limit, offset],
    )
    return list(cursor.fetchall())


def count_pending(cursor) -> int:
    cursor.execute("SELECT COUNT(*)::int AS count FROM content_reports WHERE status = 'PENDING'")
    return cursor.fetchone()["count"]


def get_content_report(cursor, report_id: int) -> dict[str, Any] | None:
    cursor.execute(
        f"""
        SELECT {_ADMIN_COLUMNS},
               r.content_snapshot,
               CASE r.target_type
                   WHEN 'COMMENT' THEN EXISTS (
                       SELECT 1 FROM comments AS c WHERE c.comment_id = r.target_id AND c.deleted_at IS NULL)
                   ELSE EXISTS (SELECT 1 FROM anonymous_messages AS am WHERE am.message_id = r.target_id)
               END AS target_exists
        FROM content_reports AS r
        {_ADMIN_JOINS}
        WHERE r.report_id = %s
        """,
        (report_id,),
    )
    return cursor.fetchone()


def update_status(cursor, report_id: int, status: str, admin_member_id: int) -> bool:
    """처리 완료(RESOLVED)는 처리 시각·관리자를 남기고, 미처리(PENDING)로 되돌리면 비운다."""
    cursor.execute(
        """
        UPDATE content_reports
        SET status = %s,
            resolved_at = CASE WHEN %s = 'RESOLVED' THEN COALESCE(resolved_at, NOW()) END,
            resolved_by_member_id = CASE WHEN %s = 'RESOLVED' THEN %s END
        WHERE report_id = %s
        RETURNING report_id
        """,
        (status, status, status, admin_member_id, report_id),
    )
    return cursor.fetchone() is not None
