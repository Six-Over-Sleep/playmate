"""코딩 배틀 경기 종료 및 결과 확정."""

from app.core.db_connect import db_cursor

from app.repositories.coding_battle_lobby_repository import (
    load_match,
    load_players,
    get_lobby,
    LobbyConflict,
)

from app.services.coding_battle_outcome import decide_outcome
from app.services.coding_battle_xp_service import award


def load_attempts(cursor, match_id):
    cursor.execute(
        """
        SELECT
            member_id,
            accepted_seq,
            judge_status,
            submitted_at
        FROM public.game_attempts
        WHERE match_id = %s
        ORDER BY accepted_seq
        """,
        (match_id,),
    )

    return cursor.fetchall()


def finish_locked_match(
    cursor,
    match,
    *,
    winner_member_id,
    finish_reason,
    now,
    forfeiter_id=None,
):
    """호출자가 경기 행의 FOR UPDATE 잠금을 보유해야 한다."""

    if match["status"] != "RUNNING":
        return match

    match_id = match["match_id"]

    final_status = (
        "CANCELLED"
        if finish_reason == "VOID"
        else "FINISHED"
    )

    if finish_reason == "VOID" and (
        winner_member_id is not None
        or forfeiter_id is not None
    ):
        raise ValueError("Invalid void match outcome")

    if now < match["started_at"]:
        raise LobbyConflict("Match not started")

    # 결과가 확정된 뒤 불필요한 후순위 채점을 종료한다.
    cursor.execute(
        """
        UPDATE public.game_attempts
        SET
            judge_status = 'CANCELLED',
            is_correct = NULL
        WHERE match_id = %s
          AND judge_status IN ('QUEUED', 'RUNNING')
        """,
        (match_id,),
    )

    cursor.execute(
        """
        UPDATE public.game_matches
        SET
            status = %s,
            winner_member_id = %s,
            finish_reason = %s,
            finished_at = %s
        WHERE match_id = %s
          AND status = 'RUNNING'
        """,
        (
            final_status,
            winner_member_id,
            finish_reason,
            now,
            match_id,
        ),
    )

    if cursor.rowcount != 1:
        raise RuntimeError("Match finalization conflict")

    cursor.execute(
        """
        UPDATE public.game_match_players
        SET player_status = CASE
            WHEN %s THEN 'LEFT'
            WHEN member_id = %s THEN 'LEFT'
            ELSE 'FINISHED'
        END
        WHERE match_id = %s
        """,
        (
            finish_reason == "VOID",
            forfeiter_id,
            match_id,
        ),
    )

    if cursor.rowcount != 2:
        raise RuntimeError("Invalid finalized player count")

    # Award XP only for a server-verified correct answer.
    if finish_reason == "ACCEPTED" and winner_member_id is not None:
        award(
            cursor,
            member_id=winner_member_id,
            match_id=match_id,
            difficulty=match["rules_snapshot"]["problem"]["difficulty"],
            at=now,
        )

    if final_status == "FINISHED":
        from app.core.game_overview_live import mark_changed
        mark_changed(cursor)

    return {
        **match,
        "status": final_status,
        "winner_member_id": winner_member_id,
        "finish_reason": finish_reason,
        "finished_at": now,
    }


def settle_locked_match(cursor, match, *, now=None):
    """현재 제출 상태를 기반으로 확정 가능한 경기만 종료한다."""

    from app.repositories.coding_battle_submission_repository import (
        expire_pending,
        get_server_now,
    )

    if match["status"] != "RUNNING":
        return match

    now = now if now is not None else get_server_now(cursor)

    if now < match["started_at"]:
        return match

    match_id = match["match_id"]

    # 만료된 선행 제출로 인한 무한 대기를 방지한다.
    expire_pending(cursor, match_id, now)

    players = load_players(cursor, match_id)

    attempts = load_attempts(cursor, match_id)

    outcome = decide_outcome(
        [player["member_id"] for player in players],
        attempts,
        started_at=match["started_at"],
        deadline_at=match["deadline_at"],
        now=now,
    )

    if outcome is None:
        return match

    return finish_locked_match(
        cursor,
        match,
        winner_member_id=outcome.winner_member_id,
        finish_reason=outcome.finish_reason,
        now=now,
    )


def needs_settlement(cursor, match_id, member_id):
    """일반 상태 조회 시 불필요한 쓰기 잠금을 줄인다."""

    from app.services.coding_battle_policy import (
        PENDING_TIMEOUT_SECONDS,
    )

    cursor.execute(
        """
        SELECT EXISTS (
            SELECT 1
            FROM public.game_matches m
            JOIN public.games g
                ON g.game_id = m.game_id
            WHERE m.match_id = %s
              AND g.slug = 'code-challenge'
              AND m.game_mode = 'DUEL'
              AND m.status = 'RUNNING'
              AND EXISTS (
                  SELECT 1
                  FROM public.game_match_players p
                  WHERE p.match_id = m.match_id
                    AND p.member_id = %s
              )
              AND (
                  m.deadline_at <= clock_timestamp()
                  OR EXISTS (
                      SELECT 1
                      FROM public.game_attempts a
                      WHERE a.match_id = m.match_id
                        AND a.judge_status IN (
                            'QUEUED', 'RUNNING'
                        )
                        AND a.submitted_at <=
                            clock_timestamp()
                            - make_interval(secs => %s)
                  )
              )
        ) AS due
        """,
        (
            match_id,
            member_id,
            PENDING_TIMEOUT_SECONDS,
        ),
    )

    return cursor.fetchone()["due"]


def forfeit_match(cursor, match_id, member_id):
    from app.repositories.coding_battle_submission_repository import (
        get_server_now,
    )

    match = load_match(
        cursor,
        match_id,
        member_id,
        write=True,
    )

    now = get_server_now(cursor)

    # 이미 확정 가능한 정상 결과가 기권보다 우선한다.
    match = settle_locked_match(
        cursor,
        match,
        now=now,
    )

    if match["status"] in {"FINISHED", "CANCELLED"}:
        return get_lobby(
            cursor, match_id, member_id
        )

    if (
        match["status"] != "RUNNING"
        or now < match["started_at"]
    ):
        raise LobbyConflict("Match not started")

    if now >= match["deadline_at"]:
        raise LobbyConflict("Submission deadline passed")

    players = load_players(cursor, match_id)

    opponent = next(
        player["member_id"]
        for player in players
        if player["member_id"] != member_id
    )

    finish_locked_match(
        cursor,
        match,
        winner_member_id=opponent,
        finish_reason="FORFEIT",
        now=now,
        forfeiter_id=member_id,
    )

    return get_lobby(
        cursor, match_id, member_id
    )


def forfeit(match_id, member_id):
    with db_cursor(commit=True) as cursor:
        cursor.execute(
            "SET LOCAL lock_timeout = '3s'"
        )
        cursor.execute(
            "SET LOCAL statement_timeout = '10s'"
        )

        return forfeit_match(
            cursor, match_id, member_id
        )
