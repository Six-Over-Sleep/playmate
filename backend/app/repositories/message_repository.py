"""익명 쪽지 SQL(#213). 모든 함수는 호출자가 연 db_cursor(RealDictCursor)를 받는다.

- 값은 항상 %s 파라미터로 전달한다(SQL Injection 방지). 문자열로 조립하는 부분은 코드 상수뿐이다.
- 목록은 필요한 컬럼과 본문 앞부분(LEFT)만 읽고, 전체 COUNT 대신 LIMIT n+1로 다음 페이지 여부를 판단한다.
- 상대방 회원 ID는 권한 조건(WHERE)에만 쓰고 SELECT 결과로 꺼내지 않는다.
"""
from typing import Any

from backend.app.repositories.board_repository import _board_post_guard

# 게시판 게시글만 대상이다(취업·모임 게시글, 운영 시스템 글 제외). 삭제·숨김·모임 연결 글도 제외한다.
_SOURCE_POST_GUARD = f"""
    p.post_type = 'BOARD'
    AND p.board_id IS NOT NULL
    AND COALESCE(p.source_type, 'USER') = 'USER'
    AND {_board_post_guard('p')}
"""


def find_post_target(cursor, post_id: int) -> dict[str, Any] | None:
    """쪽지를 보낼 게시글과 작성자 상태를 조회한다. 작성자 ID는 서버 내부에서만 사용한다."""
    cursor.execute(
        f"""
        SELECT p.post_id, p.board_id, p.author_member_id AS receiver_member_id,
               m.member_status AS receiver_status
        FROM posts AS p
        JOIN members AS m ON m.member_id = p.author_member_id
        WHERE p.post_id = %s AND {_SOURCE_POST_GUARD}
        """,
        (post_id,),
    )
    return cursor.fetchone()


def find_comment_target(cursor, comment_id: int) -> dict[str, Any] | None:
    """쪽지를 보낼 댓글(삭제되지 않음)과 소속 게시글·작성자 상태를 조회한다."""
    cursor.execute(
        f"""
        SELECT c.comment_id, p.post_id, p.board_id,
               c.author_member_id AS receiver_member_id,
               m.member_status AS receiver_status
        FROM comments AS c
        JOIN posts AS p ON p.post_id = c.post_id
        JOIN members AS m ON m.member_id = c.author_member_id
        WHERE c.comment_id = %s AND c.deleted_at IS NULL AND {_SOURCE_POST_GUARD}
        """,
        (comment_id,),
    )
    return cursor.fetchone()


def _sender_lock_key(member_id: int) -> str:
    return f"playmate:anonymous-message:{member_id}"


def lock_sender(cursor, sender_member_id: int) -> None:
    """같은 발신자의 동시 발송을 트랜잭션 끝까지 순서대로 처리해 빈도 제한을 우회하지 못하게 한다.

    members 행을 잠그지 않고 트랜잭션 단위 advisory lock을 사용하므로 다른 기능과 경합하지 않는다.
    """
    cursor.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (_sender_lock_key(sender_member_id),),
    )


def lock_pair_senders(cursor, first_member_id: int, second_member_id: int) -> None:
    """차단 저장 전에 두 회원의 발송 잠금을 회원 ID 오름차순으로 잡는다.

    - 진행 중인 두 회원의 발송이 끝난 뒤에 차단이 저장되고,
    - 차단 저장 이후 시작한 발송은 이 잠금을 기다렸다가 커밋된 차단을 반드시 본다.
    발송은 자기 잠금 하나만 잡고, 차단은 항상 같은 순서로 잡으므로 서로 교착되지 않는다.
    """
    for member_id in sorted((first_member_id, second_member_id)):
        lock_sender(cursor, member_id)


def is_blocked_between(cursor, first_member_id: int, second_member_id: int) -> bool:
    """어느 한쪽이라도 상대를 차단했는지. 두 방향 모두 PK(blocker, blocked) 조회 한 번씩이다."""
    cursor.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM member_blocks
            WHERE (blocker_member_id = %s AND blocked_member_id = %s)
               OR (blocker_member_id = %s AND blocked_member_id = %s)
        ) AS blocked
        """,
        (first_member_id, second_member_id, second_member_id, first_member_id),
    )
    return cursor.fetchone()["blocked"]


def find_by_client_id(cursor, sender_member_id: int, client_message_id) -> dict[str, Any] | None:
    """같은 키로 이미 저장한 메시지(더블 클릭·재시도). 응답에 쓰는 값만 읽는다."""
    cursor.execute(
        """
        SELECT message_id AS id, created_at, conversation_id, body
        FROM anonymous_messages
        WHERE sender_member_id = %s AND client_message_id = %s
        """,
        (sender_member_id, str(client_message_id)),
    )
    return cursor.fetchone()


# ---------------------------------------------------------------- 빈도 제한
def recent_send_counts(cursor, sender_member_id: int, scan_limit: int) -> dict[str, int]:
    """발신자의 최근 scan_limit건만 인덱스(sender, message_id DESC)로 읽어 1시간·1일 발송 수를 센다.

    1일 한도가 scan_limit이므로 최근 scan_limit건만 보면 두 한도를 판단할 수 있다(읽는 행 수 상한 고정).
    """
    cursor.execute(
        """
        SELECT
            COUNT(*) FILTER (WHERE r.created_at > NOW() - INTERVAL '1 hour')::int AS last_hour,
            COUNT(*)::int AS last_day
        FROM (
            SELECT created_at
            FROM anonymous_messages
            WHERE sender_member_id = %s
            ORDER BY message_id DESC
            LIMIT %s
        ) AS r
        WHERE r.created_at > NOW() - INTERVAL '1 day'
        """,
        (sender_member_id, scan_limit),
    )
    return cursor.fetchone()


def recent_conversation_counts(cursor, starter_member_id: int, scan_limit: int) -> dict[str, int]:
    """내가 최근 시작한 대화방 수(1시간·1일). 인덱스(starter, conversation_id DESC)로 최근 scan_limit개만 읽는다."""
    cursor.execute(
        """
        SELECT
            COUNT(*) FILTER (WHERE r.created_at > NOW() - INTERVAL '1 hour')::int AS last_hour,
            COUNT(*)::int AS last_day
        FROM (
            SELECT created_at
            FROM anonymous_conversations
            WHERE starter_member_id = %s
            ORDER BY conversation_id DESC
            LIMIT %s
        ) AS r
        WHERE r.created_at > NOW() - INTERVAL '1 day'
        """,
        (starter_member_id, scan_limit),
    )
    return cursor.fetchone()


def count_unanswered(cursor, conversation_id: int, sender_member_id: int, cap: int) -> int:
    """상대의 (내게 보이는) 마지막 메시지 이후 내가 연속으로 보낸 수. 최대 cap건까지만 센다.

    상대 메시지 중 내게 숨겨진 것(내가 차단한 뒤 도착)은 답장으로 치지 않는다.
    """
    cursor.execute(
        """
        SELECT COUNT(*)::int AS count
        FROM (
            SELECT 1
            FROM anonymous_messages AS mine
            WHERE mine.conversation_id = %s
              AND mine.sender_member_id = %s
              AND mine.message_id > COALESCE((
                  SELECT MAX(other.message_id)
                  FROM anonymous_messages AS other
                  WHERE other.conversation_id = %s
                    AND other.receiver_member_id = %s
                    AND NOT other.hidden_for_receiver
              ), 0)
            LIMIT %s
        ) AS unanswered
        """,
        (conversation_id, sender_member_id, conversation_id, sender_member_id, cap),
    )
    return cursor.fetchone()["count"]


# ---------------------------------------------------------------- 대화방
def find_context_conversation(
    cursor, starter_member_id: int, recipient_member_id: int, source_type: str, source_id: int
) -> int | None:
    """같은 문맥(시작한 사람·받는 사람·글/댓글)의 대화방 ID. UNIQUE 인덱스 한 번 조회."""
    cursor.execute(
        """
        SELECT conversation_id
        FROM anonymous_conversations
        WHERE starter_member_id = %s AND recipient_member_id = %s
          AND source_type = %s AND source_id = %s
        """,
        (starter_member_id, recipient_member_id, source_type, source_id),
    )
    row = cursor.fetchone()
    return row["conversation_id"] if row else None


def create_conversation(
    cursor,
    *,
    starter_member_id: int,
    recipient_member_id: int,
    source_type: str,
    source_id: int,
    post_id: int,
    comment_id: int | None,
) -> int:
    """대화방을 만든다. 같은 문맥이 이미 있으면(동시 요청) 기존 ID를 반환한다(UNIQUE + ON CONFLICT)."""
    cursor.execute(
        """
        INSERT INTO anonymous_conversations (
            starter_member_id, recipient_member_id, source_type, source_id, source_post_id, source_comment_id
        )
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT ON CONSTRAINT uq_anonymous_conversations_context DO NOTHING
        RETURNING conversation_id
        """,
        (starter_member_id, recipient_member_id, source_type, source_id, post_id, comment_id),
    )
    row = cursor.fetchone()
    if row is not None:
        return row["conversation_id"]
    existing = find_context_conversation(cursor, starter_member_id, recipient_member_id, source_type, source_id)
    if existing is None:  # pragma: no cover - UNIQUE 충돌 후에는 반드시 존재한다
        raise RuntimeError("conversation conflict without existing row")
    return existing


def find_conversation_for_member(cursor, conversation_id: int, member_id: int) -> dict[str, Any] | None:
    """참여자일 때만 대화방을 반환한다. 상대 회원 ID·상태는 서버 내부 판단용이며 응답에 넣지 않는다."""
    cursor.execute(
        """
        SELECT c.conversation_id,
               c.source_type,
               c.source_post_id,
               c.source_comment_id,
               (c.starter_member_id = %s) AS is_starter,
               CASE WHEN c.starter_member_id = %s THEN c.recipient_member_id ELSE c.starter_member_id END
                   AS counterpart_member_id,
               m.member_status AS counterpart_status,
               CASE WHEN c.starter_member_id = %s THEN c.starter_last_message_id
                    ELSE c.recipient_last_message_id END AS my_last_message_id
        FROM anonymous_conversations AS c
        JOIN members AS m
          ON m.member_id = CASE WHEN c.starter_member_id = %s THEN c.recipient_member_id ELSE c.starter_member_id END
        WHERE c.conversation_id = %s
          AND ((c.starter_member_id = %s AND c.starter_last_message_id IS NOT NULL)
               OR (c.recipient_member_id = %s AND c.recipient_last_message_id IS NOT NULL))
        """,
        (member_id, member_id, member_id, member_id, conversation_id, member_id, member_id),
    )
    return cursor.fetchone()


def find_source_post(cursor, post_id: int | None) -> dict[str, Any] | None:
    """대화방 원문 게시글(공개·삭제 안 됨·모임 글 아님)의 제목과 게시판. 없으면 None(대체 제목 표시)."""
    if post_id is None:
        return None
    cursor.execute(
        f"SELECT p.post_id, p.board_id, p.title FROM posts AS p WHERE p.post_id = %s AND {_SOURCE_POST_GUARD}",
        (post_id,),
    )
    return cursor.fetchone()


def insert_message(
    cursor,
    *,
    conversation_id: int,
    sender_member_id: int,
    receiver_member_id: int,
    source_type: str,
    post_id: int | None,
    comment_id: int | None,
    client_message_id,
    body: str,
    hidden_for_receiver: bool = False,
) -> dict[str, Any] | None:
    """저장 후 id·created_at·conversation_id만 반환한다. 같은 client_message_id가 이미 있으면 None.

    hidden_for_receiver: 차단 관계에서 보낸 메시지. 보낸 사람 화면에는 보이고 받는 사람에게는 보이지 않는다.
    source_*는 대화방의 원문 값을 그대로 기록한다(신고 검토·롤백 시 문맥 유지).
    """
    cursor.execute(
        """
        INSERT INTO anonymous_messages (
            conversation_id, sender_member_id, receiver_member_id, source_type,
            source_post_id, source_comment_id, client_message_id, body, hidden_for_receiver
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (sender_member_id, client_message_id) DO NOTHING
        RETURNING message_id AS id, created_at, conversation_id
        """,
        (conversation_id, sender_member_id, receiver_member_id, source_type, post_id, comment_id,
         str(client_message_id), body, hidden_for_receiver),
    )
    return cursor.fetchone()


def touch_conversation(cursor, conversation_id: int, sender_member_id: int, message_id: int, hidden: bool) -> None:
    """참여자별 '볼 수 있는 마지막 메시지'를 갱신한다. 메시지 저장과 같은 트랜잭션에서 호출한다.

    - 보낸 사람 쪽은 항상, 받는 사람 쪽은 숨김 메시지가 아닐 때만 바꾼다(차단 사실이 목록에 드러나지 않게).
    - GREATEST: 두 참여자가 동시에 보내 커밋 순서가 바뀌어도 더 큰(최신) ID가 남는다. 행 잠금으로 갱신이 직렬화된다.
    """
    cursor.execute(
        """
        UPDATE anonymous_conversations
        SET starter_last_message_id = CASE
                WHEN starter_member_id = %s OR NOT %s
                THEN GREATEST(COALESCE(starter_last_message_id, 0), %s)
                ELSE starter_last_message_id END,
            recipient_last_message_id = CASE
                WHEN recipient_member_id = %s OR NOT %s
                THEN GREATEST(COALESCE(recipient_last_message_id, 0), %s)
                ELSE recipient_last_message_id END
        WHERE conversation_id = %s
        """,
        (sender_member_id, hidden, message_id, sender_member_id, hidden, message_id, conversation_id),
    )


def list_conversations(
    cursor, member_id: int, before_id: int | None, limit: int, preview_length: int
) -> list[dict[str, Any]]:
    """내 대화방을 '내가 볼 수 있는 마지막 메시지' 최신순으로 limit건 조회한다.

    1단계(mine, LIMIT 하위 쿼리라 바깥과 합쳐지지 않음): 시작한 대화(starter 인덱스)와
    받은 대화(recipient 인덱스)를 각각 최신순 limit건만 읽어 합친다. 화면에 필요한 대화방 값(출처)도
    여기서 함께 읽어, 대화방 표를 다시 조인하지 않는다(전체 대화방 수와 무관하게 내 대화방만 읽음).
    2단계: 고른 대화방에 마지막 메시지(PK)·원문 제목·미읽음 수(부분 인덱스)를 붙인다.
    대화방마다 API·쿼리를 따로 보내지 않는다(N+1 없음). 상대 회원 정보는 읽지 않는다.
    """
    cursor_condition = "AND {column} < %s" if before_id is not None else ""
    starter_filter = cursor_condition.format(column="starter_last_message_id")
    recipient_filter = cursor_condition.format(column="recipient_last_message_id")
    cursor.execute(
        f"""
        SELECT mine.conversation_id AS id,
               mine.source_type,
               mine.source_post_id AS _source_post_id,
               -- 원문 제목: 고른 대화방마다 PK 한 번(지금도 볼 수 있는 글일 때만)
               (SELECT p.title FROM posts AS p
                WHERE p.post_id = mine.source_post_id AND {_SOURCE_POST_GUARD}) AS source_title,
               LEFT(lm.body, %s) AS preview,
               lm.created_at AS last_message_at,
               (lm.sender_member_id = %s) AS last_is_mine,
               (SELECT COUNT(*)::int
                FROM anonymous_messages AS um
                WHERE um.receiver_member_id = %s
                  AND um.conversation_id = mine.conversation_id
                  AND um.read_at IS NULL
                  AND NOT um.hidden_for_receiver) AS unread_count,
               mine.last_id AS cursor_id
        FROM (
            SELECT conversation_id, source_type, source_post_id, last_id
            FROM (
                (SELECT conversation_id, source_type, source_post_id, starter_last_message_id AS last_id
                 FROM anonymous_conversations
                 WHERE starter_member_id = %s AND starter_last_message_id IS NOT NULL {starter_filter}
                 ORDER BY starter_last_message_id DESC
                 LIMIT %s)
                UNION ALL
                (SELECT conversation_id, source_type, source_post_id, recipient_last_message_id AS last_id
                 FROM anonymous_conversations
                 WHERE recipient_member_id = %s AND recipient_last_message_id IS NOT NULL {recipient_filter}
                 ORDER BY recipient_last_message_id DESC
                 LIMIT %s)
            ) AS both_roles
            ORDER BY last_id DESC
            LIMIT %s
        ) AS mine
        JOIN anonymous_messages AS lm ON lm.message_id = mine.last_id
        ORDER BY mine.last_id DESC
        """,
        _list_conversations_params(member_id, before_id, limit, preview_length),
    )
    return list(cursor.fetchall())


def _list_conversations_params(member_id: int, before_id: int | None, limit: int, preview_length: int) -> list[Any]:
    """list_conversations SQL의 %s 순서대로 값을 만든다(값은 모두 바인딩)."""
    params: list[Any] = [preview_length, member_id, member_id, member_id]
    if before_id is not None:
        params.append(before_id)
    params.extend([limit, member_id])
    if before_id is not None:
        params.append(before_id)
    params.extend([limit, limit])
    return params


# 대화방 메시지: 참여자 확인 후 호출한다. 내가 보낸 것 전부 + 받은 것 중 숨기지 않은 것.
_VISIBLE_TO_ME = "(am.sender_member_id = %s OR (am.receiver_member_id = %s AND NOT am.hidden_for_receiver))"


def list_conversation_messages(
    cursor,
    conversation_id: int,
    member_id: int,
    *,
    before_id: int | None = None,
    after_id: int | None = None,
    limit: int,
) -> list[dict[str, Any]]:
    """대화방 메시지를 (conversation_id, message_id DESC) 인덱스로 읽는다.

    - 기본/before_id: 최신(또는 before_id 이전) limit건을 최신순으로 반환한다(화면에서 뒤집어 표시).
    - after_id: after_id 이후 새 메시지를 오래된 순으로 최대 limit건(polling 증분 조회).
    is_mine만 계산하고 발신자·수신자 ID는 반환하지 않는다.
    """
    params: list[Any] = [member_id, conversation_id, member_id, member_id]
    if after_id is not None:
        condition, order = "AND am.message_id > %s", "ASC"
        params.append(after_id)
    elif before_id is not None:
        condition, order = "AND am.message_id < %s", "DESC"
        params.append(before_id)
    else:
        condition, order = "", "DESC"
    params.append(limit)
    cursor.execute(
        f"""
        SELECT am.message_id AS id,
               am.body,
               am.created_at,
               (am.sender_member_id = %s) AS is_mine
        FROM anonymous_messages AS am
        WHERE am.conversation_id = %s AND {_VISIBLE_TO_ME} {condition}
        ORDER BY am.message_id {order}
        LIMIT %s
        """,
        params,
    )
    return list(cursor.fetchall())


def mark_conversation_read(cursor, conversation_id: int, receiver_member_id: int, up_to_message_id: int) -> int:
    """화면에 표시한 마지막 메시지(up_to_message_id)까지만 읽음 처리한다. 이미 읽은 것은 바꾸지 않는다.

    조회 이후 새로 도착한 메시지가 함께 읽음 처리되지 않도록 message_id 상한을 둔다.
    """
    cursor.execute(
        """
        UPDATE anonymous_messages
        SET read_at = NOW()
        WHERE receiver_member_id = %s
          AND conversation_id = %s
          AND read_at IS NULL
          AND NOT hidden_for_receiver
          AND message_id <= %s
        """,
        (receiver_member_id, conversation_id, up_to_message_id),
    )
    return cursor.rowcount


def count_conversation_unread(cursor, conversation_id: int, receiver_member_id: int) -> int:
    cursor.execute(
        """
        SELECT COUNT(*)::int AS count
        FROM anonymous_messages
        WHERE receiver_member_id = %s AND conversation_id = %s AND read_at IS NULL AND NOT hidden_for_receiver
        """,
        (receiver_member_id, conversation_id),
    )
    return cursor.fetchone()["count"]


def count_unread(cursor, receiver_member_id: int, cap: int) -> int:
    """전체 미읽음 수. 부분 인덱스(unread_by_conversation)의 receiver 앞부분만 읽고 최대 cap건까지만 센다."""
    cursor.execute(
        """
        SELECT COUNT(*)::int AS count
        FROM (
            SELECT 1
            FROM anonymous_messages
            WHERE receiver_member_id = %s AND read_at IS NULL AND NOT hidden_for_receiver
            LIMIT %s
        ) AS unread
        """,
        (receiver_member_id, cap),
    )
    return cursor.fetchone()["count"]


# ---------------------------------------------------------------- 대화방 차단
def is_conversation_blocked_by(cursor, conversation_id: int, blocker_member_id: int) -> bool:
    """이 대화방에서 내가 차단했는지. 다른 대화방의 차단은 보지 않는다(두 상대가 같은 사람인지 숨김)."""
    cursor.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM anonymous_conversation_blocks
            WHERE conversation_id = %s AND blocker_member_id = %s
        ) AS blocked
        """,
        (conversation_id, blocker_member_id),
    )
    return cursor.fetchone()["blocked"]


def insert_conversation_block(cursor, conversation_id: int, blocker_member_id: int, blocked_member_id: int) -> None:
    """대화방 차단 기록 + 실제 발송 제한(member_blocks 회원 쌍). 이미 있으면 그대로 둔다."""
    cursor.execute(
        """
        INSERT INTO anonymous_conversation_blocks (conversation_id, blocker_member_id, blocked_member_id)
        VALUES (%s, %s, %s)
        ON CONFLICT ON CONSTRAINT pk_anonymous_conversation_blocks DO NOTHING
        """,
        (conversation_id, blocker_member_id, blocked_member_id),
    )
    cursor.execute(
        """
        INSERT INTO member_blocks (blocker_member_id, blocked_member_id)
        VALUES (%s, %s)
        ON CONFLICT (blocker_member_id, blocked_member_id) DO NOTHING
        """,
        (blocker_member_id, blocked_member_id),
    )


def delete_conversation_block(cursor, conversation_id: int, blocker_member_id: int) -> int | None:
    """이 대화방의 내 차단 기록을 지운다. 지운 상대 ID(서버 내부용)를 반환하고, 없으면 None."""
    cursor.execute(
        """
        DELETE FROM anonymous_conversation_blocks
        WHERE conversation_id = %s AND blocker_member_id = %s
        RETURNING blocked_member_id
        """,
        (conversation_id, blocker_member_id),
    )
    row = cursor.fetchone()
    return row["blocked_member_id"] if row else None


def release_member_block_if_unused(cursor, blocker_member_id: int, blocked_member_id: int) -> None:
    """같은 상대를 다른 대화방에서도 차단해 두었다면 회원 쌍 차단을 유지하고, 아니면 해제한다."""
    cursor.execute(
        """
        DELETE FROM member_blocks AS mb
        WHERE mb.blocker_member_id = %s AND mb.blocked_member_id = %s
          AND NOT EXISTS (
              SELECT 1 FROM anonymous_conversation_blocks AS cb
              WHERE cb.blocker_member_id = %s AND cb.blocked_member_id = %s
          )
        """,
        (blocker_member_id, blocked_member_id, blocker_member_id, blocked_member_id),
    )


def list_blocks(cursor, blocker_member_id: int, limit: int) -> list[dict[str, Any]]:
    """내가 차단한 대화방 목록. 상대 회원 ID·닉네임은 읽지 않고 대화방 문맥(원문 제목)만 붙인다."""
    cursor.execute(
        f"""
        SELECT cb.conversation_id,
               cb.created_at,
               c.source_type,
               c.source_post_id AS _source_post_id,
               p.title AS source_title
        FROM anonymous_conversation_blocks AS cb
        JOIN anonymous_conversations AS c ON c.conversation_id = cb.conversation_id
        LEFT JOIN posts AS p ON p.post_id = c.source_post_id AND {_SOURCE_POST_GUARD}
        WHERE cb.blocker_member_id = %s
        ORDER BY cb.created_at DESC, cb.conversation_id DESC
        LIMIT %s
        """,
        (blocker_member_id, limit),
    )
    return list(cursor.fetchall())
