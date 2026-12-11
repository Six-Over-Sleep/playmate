"""Web board notification writes. The caller owns the transaction.

The existing Discord notification queue is deliberately not used here.
"""

# Mirrors board_service._can_access_board(write=False). Aliases b and receiver
# are internal, fixed SQL aliases. Keep the same predicate for reads/counts.
BOARD_READ_GUARD = """
    b.deleted_at IS NULL
    AND receiver.member_status = 'ACTIVE'
    AND (
        b.scope_type = 'LEGACY'
        OR (
            b.scope_type IN ('NATIONAL', 'INSTITUTION', 'PROGRAM', 'COHORT')
            AND (
                UPPER(BTRIM(COALESCE(receiver.role_code, ''))) = 'ADMIN'
                OR (
                    b.read_policy IN ('ALL_VERIFIED', 'SCOPE_ONLY')
                    AND EXISTS (
                        SELECT 1
                        FROM public.member_enrollments AS e
                        JOIN public.cohorts AS co ON co.cohort_id = e.cohort_id
                        WHERE e.member_id = receiver.member_id
                          AND e.enrollment_status IN ('ACTIVE', 'COMPLETED')
                          AND (
                              b.read_policy = 'ALL_VERIFIED'
                              OR b.scope_type = 'NATIONAL'
                              OR (b.scope_type = 'INSTITUTION' AND b.institution_id > 0 AND b.institution_id = co.institution_id)
                              OR (b.scope_type = 'PROGRAM' AND b.program_id > 0 AND b.program_id = co.program_id)
                              OR (b.scope_type = 'COHORT' AND b.cohort_id > 0 AND b.cohort_id = co.cohort_id)
                          )
                    )
                )
            )
        )
    )
"""

BOARD_POST_GUARD = """
    p.post_type = 'BOARD'
    AND p.deleted_at IS NULL
    AND COALESCE(p.post_status, 'PUBLISHED') = 'PUBLISHED'
    AND NOT EXISTS (SELECT 1 FROM public.recruits AS r WHERE r.post_id = p.post_id)
"""

_COMMENT_SOURCE = """
    SELECT
        c.post_id AS source_post_id,
        CASE WHEN c.parent_comment_id IS NULL THEN p0.author_member_id
             ELSE reply_target.author_member_id END AS receiver_id,
        c.author_member_id AS actor_id,
        CASE WHEN c.parent_comment_id IS NULL THEN 'COMMENT' ELSE 'REPLY' END AS kind,
        CASE WHEN c.parent_comment_id IS NULL THEN '내 게시물에 댓글이 달렸습니다.'
             ELSE '내 댓글에 답글이 달렸습니다.' END AS title,
        NULL::bigint AS target_post_id, c.comment_id AS target_comment_id,
        CASE WHEN c.parent_comment_id IS NULL THEN 'board:comment:'
             ELSE 'board:reply:' END || c.comment_id::text AS event_key
    FROM public.comments AS c
    JOIN public.posts AS p0 ON p0.post_id = c.post_id
    LEFT JOIN public.comments AS root ON root.comment_id = c.parent_comment_id
        AND root.post_id = c.post_id AND root.parent_comment_id IS NULL
    LEFT JOIN public.comments AS reply_target
        ON reply_target.comment_id = COALESCE(c.reply_to_comment_id, c.parent_comment_id)
        AND reply_target.post_id = c.post_id AND reply_target.deleted_at IS NULL
        AND (reply_target.comment_id = root.comment_id OR reply_target.parent_comment_id = root.comment_id)
    WHERE c.comment_id = %(target_id)s AND c.author_member_id = %(actor_id)s
      AND c.deleted_at IS NULL
      AND ((c.parent_comment_id IS NULL AND c.reply_to_comment_id IS NULL)
           OR (root.comment_id IS NOT NULL AND reply_target.comment_id IS NOT NULL))
"""

_POST_LIKE_SOURCE = """
    SELECT p0.post_id AS source_post_id, p0.author_member_id AS receiver_id,
           l.member_id AS actor_id, 'REACTION' AS kind,
           '내 게시물에 좋아요가 달렸습니다.' AS title,
           p0.post_id AS target_post_id, NULL::bigint AS target_comment_id,
           'board:post-like:' || p0.post_id::text || ':' || l.member_id::text AS event_key
    FROM public.post_reactions AS l
    JOIN public.posts AS p0 ON p0.post_id = l.post_id
    WHERE l.post_id = %(target_id)s AND l.member_id = %(actor_id)s
      AND l.reaction_type = 'LIKE'
"""

_COMMENT_LIKE_SOURCE = """
    SELECT c.post_id AS source_post_id, c.author_member_id AS receiver_id,
           l.member_id AS actor_id, 'REACTION' AS kind,
           '내 댓글에 좋아요가 달렸습니다.' AS title,
           NULL::bigint AS target_post_id, c.comment_id AS target_comment_id,
           'board:comment-like:' || c.comment_id::text || ':' || l.member_id::text AS event_key
    FROM public.comment_likes AS l
    JOIN public.comments AS c ON c.comment_id = l.comment_id
    WHERE l.comment_id = %(target_id)s AND l.member_id = %(actor_id)s
      AND c.deleted_at IS NULL
"""


def _insert(cursor, source: str, target_id: int, actor_id: int) -> bool:
    # source is one of the three internal SQL constants, never user input.
    # Store no nickname/body snapshot: edits to anonymity or content take effect at read time.
    cursor.execute(
        f"""
        INSERT INTO public.user_notifications (
            receiver_member_id, actor_member_id, notification_type, title,
            post_id, comment_id, event_key
        )
        SELECT target.receiver_id, target.actor_id, target.kind, target.title,
               target.target_post_id, target.target_comment_id, target.event_key
        FROM ({source}) AS target
        JOIN public.posts AS p ON p.post_id = target.source_post_id
        JOIN public.boards AS b ON b.board_id = p.board_id
        JOIN public.members AS receiver ON receiver.member_id = target.receiver_id
        JOIN public.members AS actor ON actor.member_id = target.actor_id
        LEFT JOIN public.notification_preferences AS pref
            ON pref.member_id = receiver.member_id AND pref.notification_type = target.kind
        WHERE target.receiver_id > 0 AND target.actor_id > 0
          AND target.receiver_id <> target.actor_id AND actor.member_status = 'ACTIVE'
          AND COALESCE(pref.enabled, TRUE)
          AND ({BOARD_POST_GUARD}) AND ({BOARD_READ_GUARD})
        ON CONFLICT (receiver_member_id, event_key) WHERE event_key IS NOT NULL DO NOTHING
        """,
        {"target_id": target_id, "actor_id": actor_id},
    )
    return cursor.rowcount > 0


def create_comment_notification(cursor, comment_id: int, actor_member_id: int) -> bool:
    """Classify a stored comment/reply and resolve its recipient from the DB."""
    return _insert(cursor, _COMMENT_SOURCE, comment_id, actor_member_id)


def create_post_like_notification(cursor, post_id: int, actor_member_id: int) -> bool:
    return _insert(cursor, _POST_LIKE_SOURCE, post_id, actor_member_id)


def create_comment_like_notification(cursor, comment_id: int, actor_member_id: int) -> bool:
    return _insert(cursor, _COMMENT_LIKE_SOURCE, comment_id, actor_member_id)


def delete_post_like_notification(cursor, post_id: int, actor_member_id: int) -> bool:
    """Remove only this actor's exact board-like event after a successful unlike."""
    cursor.execute(
        """
        DELETE FROM public.user_notifications AS n
        USING public.posts AS p
        WHERE p.post_id = %(target_id)s AND n.post_id = p.post_id
          AND n.comment_id IS NULL AND n.notification_type = 'REACTION'
          AND n.receiver_member_id = p.author_member_id
          AND n.actor_member_id = %(actor_id)s AND n.event_key = %(event_key)s
        """,
        {"target_id": post_id, "actor_id": actor_member_id,
         "event_key": f"board:post-like:{post_id}:{actor_member_id}"},
    )
    return cursor.rowcount > 0


def delete_comment_like_notification(cursor, comment_id: int, actor_member_id: int) -> bool:
    cursor.execute(
        """
        DELETE FROM public.user_notifications AS n
        USING public.comments AS c
        WHERE c.comment_id = %(target_id)s AND n.comment_id = c.comment_id
          AND n.post_id IS NULL AND n.notification_type = 'REACTION'
          AND n.receiver_member_id = c.author_member_id
          AND n.actor_member_id = %(actor_id)s AND n.event_key = %(event_key)s
        """,
        {"target_id": comment_id, "actor_id": actor_member_id,
         "event_key": f"board:comment-like:{comment_id}:{actor_member_id}"},
    )
    return cursor.rowcount > 0


# All list/count/read operations share the same scope, target and event checks.
# Never use n.title/body as a display snapshot: anonymity and content can change.
_VISIBLE_FROM = f"""
    FROM public.user_notifications AS n
    JOIN public.members AS receiver ON receiver.member_id = n.receiver_member_id
    JOIN public.members AS actor ON actor.member_id = n.actor_member_id
    LEFT JOIN public.comments AS c ON c.comment_id = n.comment_id
    JOIN public.posts AS p ON p.post_id = COALESCE(n.post_id, c.post_id)
    JOIN public.boards AS b ON b.board_id = p.board_id
    LEFT JOIN public.comments AS reply_target
      ON reply_target.comment_id = COALESCE(c.reply_to_comment_id, c.parent_comment_id)
      AND reply_target.post_id = p.post_id AND reply_target.deleted_at IS NULL
    LEFT JOIN public.comments AS root
      ON root.comment_id = c.parent_comment_id AND root.post_id = p.post_id
      AND root.parent_comment_id IS NULL
    WHERE n.receiver_member_id = %(member_id)s
      AND n.dismissed_at IS NULL AND n.actor_member_id <> n.receiver_member_id
      AND n.dm_message_id IS NULL AND n.achievement_id IS NULL
      AND actor.member_status = 'ACTIVE'
      AND ({BOARD_POST_GUARD}) AND ({BOARD_READ_GUARD})
      AND (n.comment_id IS NULL OR c.deleted_at IS NULL)
      AND (
          (n.notification_type = 'COMMENT' AND n.post_id IS NULL
           AND c.comment_id IS NOT NULL AND c.author_member_id = n.actor_member_id
           AND c.parent_comment_id IS NULL AND c.reply_to_comment_id IS NULL
           AND p.author_member_id = n.receiver_member_id
           AND n.event_key = 'board:comment:' || c.comment_id::text)
          OR
          (n.notification_type = 'REPLY' AND n.post_id IS NULL
           AND c.comment_id IS NOT NULL AND c.author_member_id = n.actor_member_id
           AND root.comment_id IS NOT NULL AND reply_target.author_member_id = n.receiver_member_id
           AND (reply_target.comment_id = root.comment_id OR reply_target.parent_comment_id = root.comment_id)
           AND n.event_key = 'board:reply:' || c.comment_id::text)
          OR
          (n.notification_type = 'REACTION' AND n.comment_id IS NULL
           AND n.post_id = p.post_id AND p.author_member_id = n.receiver_member_id
           AND n.event_key = 'board:post-like:' || p.post_id::text || ':' || n.actor_member_id::text
           AND EXISTS (SELECT 1 FROM public.post_reactions AS l
                       WHERE l.post_id = p.post_id AND l.member_id = n.actor_member_id
                         AND l.reaction_type = 'LIKE'))
          OR
          (n.notification_type = 'REACTION' AND n.post_id IS NULL
           AND c.comment_id IS NOT NULL AND c.author_member_id = n.receiver_member_id
           AND n.event_key = 'board:comment-like:' || c.comment_id::text || ':' || n.actor_member_id::text
           AND EXISTS (SELECT 1 FROM public.comment_likes AS l
                       WHERE l.comment_id = c.comment_id AND l.member_id = n.actor_member_id))
      )
"""

_CATEGORY_FILTER = {
    "all": "",
    "comment": "AND n.notification_type IN ('COMMENT', 'REPLY')",
    "like": "AND n.notification_type = 'REACTION'",
}


def list_notifications(cursor, member_id: int, category: str, limit: int, before=None):
    """Return only safe display fields, newest first. Fetch limit+1 for keyset pagination."""
    category_filter = _CATEGORY_FILTER[category]
    params = {"member_id": member_id, "limit": limit + 1}
    boundary = ""
    if before is not None:
        boundary = "AND (n.created_at, n.notification_id) < (%(before_at)s, %(before_id)s)"
        params.update(before_at=before[0], before_id=before[1])
    cursor.execute(f"""
        SELECT n.notification_id,
               CASE WHEN n.notification_type = 'COMMENT' THEN 'POST_COMMENT'
                    WHEN n.notification_type = 'REPLY' THEN 'COMMENT_REPLY'
                    WHEN n.comment_id IS NULL THEN 'POST_LIKE'
                    ELSE 'COMMENT_LIKE' END AS type,
               CASE WHEN n.notification_type = 'REACTION' OR c.is_anonymous IS DISTINCT FROM FALSE
                    THEN '익명' ELSE COALESCE(NULLIF(BTRIM(actor.nickname), ''), '익명') END AS display_name,
               CASE WHEN n.notification_type IN ('COMMENT', 'REPLY')
                    THEN LEFT(c.body, 500) ELSE NULL END AS preview_text,
               p.board_id, p.post_id, n.comment_id, p.title AS post_title,
               n.created_at, n.read_at
        {_VISIBLE_FROM}
        {category_filter} {boundary}
        ORDER BY n.created_at DESC, n.notification_id DESC
        LIMIT %(limit)s
        """, params)
    return list(cursor.fetchall())


def unread_counts(cursor, member_id: int):
    cursor.execute(f"""
        SELECT COUNT(*) AS total,
               COUNT(*) FILTER (WHERE n.notification_type IN ('COMMENT', 'REPLY')) AS comment,
               COUNT(*) FILTER (WHERE n.notification_type = 'REACTION') AS like
        {_VISIBLE_FROM}
        AND n.read_at IS NULL
        """, {"member_id": member_id})
    return dict(cursor.fetchone())


def mark_read(cursor, member_id: int, notification_id: int) -> bool:
    # Retain the first read time; already-read notifications still return success.
    cursor.execute(f"""
        WITH visible AS (SELECT n.notification_id {_VISIBLE_FROM}
                         AND n.notification_id = %(notification_id)s)
        UPDATE public.user_notifications AS target
        SET read_at = COALESCE(target.read_at, GREATEST(clock_timestamp(), target.created_at))
        FROM visible
        WHERE target.notification_id = visible.notification_id
          AND target.receiver_member_id = %(member_id)s AND target.dismissed_at IS NULL
        """, {"member_id": member_id, "notification_id": notification_id})
    return cursor.rowcount > 0


def mark_all_read(cursor, member_id: int) -> int:
    cursor.execute(f"""
        WITH visible AS (SELECT n.notification_id {_VISIBLE_FROM} AND n.read_at IS NULL)
        UPDATE public.user_notifications AS target
        SET read_at = GREATEST(clock_timestamp(), target.created_at)
        FROM visible
        WHERE target.notification_id = visible.notification_id
          AND target.receiver_member_id = %(member_id)s
          AND target.read_at IS NULL AND target.dismissed_at IS NULL
        """, {"member_id": member_id})
    return cursor.rowcount
