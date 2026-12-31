"""LINUX QUEST 저장소: 기존 GameZone 테이블(games, game_matches, game_match_players, game_attempts)과
081의 linux_quest_runs 만 사용한다. 회원별 스테이지 기록은 CLEARED 경기에서 집계한다.
모든 쿼리는 파라미터 바인딩을 쓴다."""
from __future__ import annotations

import json

GAME_SLUG = "linux-quest"


def official_ready(cursor) -> bool:
    cursor.execute(
        """
        SELECT to_regclass('public.linux_quest_runs') IS NOT NULL AS ready
        """
    )
    row = cursor.fetchone()
    return bool(row and row["ready"])


def game_id(cursor) -> int | None:
    cursor.execute(
        """
        SELECT game_id FROM public.games
        WHERE slug = %s AND status = 'PUBLISHED'
        """,
        (GAME_SLUG,),
    )
    row = cursor.fetchone()
    return row["game_id"] if row else None


def member_cohort(cursor, member_id: int) -> int | None:
    cursor.execute(
        """
        SELECT e.cohort_id
        FROM public.member_enrollments AS e
        WHERE e.member_id = %s
          AND e.enrollment_status IN ('ACTIVE', 'COMPLETED')
        ORDER BY (e.enrollment_status = 'ACTIVE') DESC, e.cohort_id DESC
        LIMIT 1
        """,
        (member_id,),
    )
    row = cursor.fetchone()
    return row["cohort_id"] if row else None


def lock_member_start(cursor, member_id: int) -> None:
    """같은 회원의 경기 시작을 트랜잭션 단위로 직렬화한다(동시 시작 시 진행 중 경기 1개 유지, 5xx 방지).
    다른 기능의 행을 잠그지 않도록 회원 행 대신 트랜잭션 범위 advisory lock 을 쓴다."""
    cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"linux-quest:start:{member_id}",))


def abandon_running(cursor, member_id: int, run_id: int | None = None) -> None:
    """실행 중인 경기를 포기 처리한다. run_id 를 주면 그 경기만, 없으면 회원의 모든 RUNNING 경기."""
    cursor.execute(
        """
        UPDATE public.linux_quest_runs
        SET run_status = 'ABANDONED', finished_at = clock_timestamp()
        WHERE member_id = %s AND run_status = 'RUNNING'
          AND (%s::bigint IS NULL OR match_id = %s::bigint)
        RETURNING match_id
        """,
        (member_id, run_id, run_id),
    )
    ids = [row["match_id"] for row in cursor.fetchall()]
    if ids:
        cursor.execute(
            """
            UPDATE public.game_matches
            SET status = 'CANCELLED', finished_at = GREATEST(clock_timestamp(), started_at)
            WHERE match_id = ANY(%s) AND status = 'RUNNING'
            """,
            (ids,),
        )
        cursor.execute(
            """
            UPDATE public.game_match_players SET player_status = 'LEFT'
            WHERE match_id = ANY(%s) AND member_id = %s AND player_status = 'JOINED'
            """,
            (ids, member_id),
        )


def create_run(cursor, *, member_id: int, game: int, cohort_id: int, mode: str, difficulty: str,
               stage_id: str | None, limit_seconds: int | None) -> dict:
    cursor.execute(
        """
        INSERT INTO public.game_matches (game_id, game_mode, host_member_id, status, max_players, started_at)
        VALUES (%s, 'SOLO', %s, 'RUNNING', 1, clock_timestamp())
        RETURNING match_id, started_at
        """,
        (game, member_id),
    )
    match = cursor.fetchone()
    cursor.execute(
        """
        INSERT INTO public.game_match_players (match_id, member_id, cohort_id, player_status)
        VALUES (%s, %s, %s, 'JOINED')
        """,
        (match["match_id"], member_id, cohort_id),
    )
    cursor.execute(
        """
        INSERT INTO public.linux_quest_runs (match_id, member_id, play_mode, difficulty, stage_id, deadline_at)
        VALUES (%s, %s, %s, %s, %s,
                CASE WHEN %s::int IS NULL THEN NULL
                     ELSE %s::timestamptz + make_interval(secs => %s::int) END)
        RETURNING match_id, play_mode, difficulty, stage_id, run_status, deadline_at, created_at
        """,
        (match["match_id"], member_id, mode, difficulty, stage_id, limit_seconds, match["started_at"],
         limit_seconds),
    )
    run = dict(cursor.fetchone())
    run["started_at"] = match["started_at"]
    return run


RUN_COLUMNS = """
    r.match_id, r.member_id, r.play_mode, r.difficulty, r.stage_id, r.run_status, r.deadline_at,
    r.cleared_count, r.score, r.hints_used, r.command_count, r.duration_ms, r.xp_awarded, r.result,
    r.created_at, r.finished_at, m.started_at, clock_timestamp() AS db_now
"""


def lock_run(cursor, run_id: int, member_id: int) -> dict | None:
    cursor.execute(
        f"""
        SELECT {RUN_COLUMNS}
        FROM public.linux_quest_runs AS r
        JOIN public.game_matches AS m ON m.match_id = r.match_id
        WHERE r.match_id = %s AND r.member_id = %s
        FOR UPDATE OF r
        """,
        (run_id, member_id),
    )
    return cursor.fetchone()


def get_run(cursor, run_id: int, member_id: int) -> dict | None:
    cursor.execute(
        f"""
        SELECT {RUN_COLUMNS}
        FROM public.linux_quest_runs AS r
        JOIN public.game_matches AS m ON m.match_id = r.match_id
        WHERE r.match_id = %s AND r.member_id = %s
        """,
        (run_id, member_id),
    )
    return cursor.fetchone()


def running_run(cursor, member_id: int) -> dict | None:
    cursor.execute(
        """
        SELECT match_id, play_mode, difficulty, stage_id, deadline_at
        FROM public.linux_quest_runs
        WHERE member_id = %s AND run_status = 'RUNNING'
        """,
        (member_id,),
    )
    return cursor.fetchone()


def entries(cursor, run_id: int, member_id: int) -> list[dict]:
    cursor.execute(
        """
        SELECT submission
        FROM public.game_attempts
        WHERE match_id = %s AND member_id = %s
        ORDER BY attempt_no
        """,
        (run_id, member_id),
    )
    return [row["submission"] for row in cursor.fetchall()]


def request_seen(cursor, member_id: int, request_id: str) -> int | None:
    cursor.execute(
        """
        SELECT match_id FROM public.game_attempts
        WHERE member_id = %s AND request_id = %s
        """,
        (member_id, request_id),
    )
    row = cursor.fetchone()
    return row["match_id"] if row else None


def add_attempt(cursor, *, run_id: int, member_id: int, attempt_no: int, request_id: str, submission: dict,
                elapsed_ms: int) -> None:
    cursor.execute(
        """
        INSERT INTO public.game_attempts
            (match_id, member_id, question_id, attempt_no, request_id, submission, is_correct, points_awarded, elapsed_ms)
        VALUES (%s, %s, NULL, %s, %s, %s::jsonb, NULL, 0, %s)
        """,
        (run_id, member_id, attempt_no, request_id, json.dumps(submission, ensure_ascii=False), elapsed_ms),
    )


def update_progress(cursor, run_id: int, *, cleared_count: int, hints_used: int, command_count: int) -> None:
    cursor.execute(
        """
        UPDATE public.linux_quest_runs
        SET cleared_count = %s, hints_used = %s, command_count = %s
        WHERE match_id = %s
        """,
        (cleared_count, hints_used, command_count, run_id),
    )


def finalize(cursor, run_id: int, member_id: int, *, status: str, score: int, duration_ms: int,
             cleared_count: int, hints_used: int, command_count: int, xp_awarded: int, result: dict) -> None:
    cursor.execute(
        """
        UPDATE public.linux_quest_runs
        SET run_status = %s, score = %s, duration_ms = %s, cleared_count = %s, hints_used = %s,
            command_count = %s, xp_awarded = %s, result = %s::jsonb, finished_at = clock_timestamp()
        WHERE match_id = %s AND member_id = %s AND run_status = 'RUNNING'
        """,
        (status, score, duration_ms, cleared_count, hints_used, command_count, xp_awarded,
         json.dumps(result, ensure_ascii=False), run_id, member_id),
    )
    cursor.execute(
        """
        UPDATE public.game_matches
        SET status = %s, finished_at = GREATEST(clock_timestamp(), started_at)
        WHERE match_id = %s AND status = 'RUNNING'
        """,
        ("EXPIRED" if status == "EXPIRED" else "FINISHED", run_id),
    )
    cursor.execute(
        """
        UPDATE public.game_match_players
        SET player_status = 'FINISHED', score = %s, duration_ms = %s, is_valid = TRUE,
            finalized_at = clock_timestamp()
        WHERE match_id = %s AND member_id = %s
        """,
        (score, duration_ms, run_id, member_id),
    )
    if status in ("CLEARED", "FINISHED", "EXPIRED"):
        from app.core.game_overview_live import mark_changed
        mark_changed(cursor)


def stage_records(cursor, member_id: int) -> list[dict]:
    """회원별 스테이지 최고 기록. 별도 기록 테이블 없이 확정(CLEARED)된 스토리 경기에서 집계한다.
    xp_awarded 는 그 스테이지에서 실제 지급된 XP(최초 클리어 1회, member_xp_history event_key 로 중복 차단)."""
    cursor.execute(
        """
        SELECT r.stage_id, r.difficulty,
               MAX(r.score) AS best_score,
               MAX(COALESCE((r.result ->> 'stars')::int, 1)) AS best_stars,
               MIN(r.duration_ms) AS best_duration_ms,
               MIN(r.command_count) AS fewest_commands,
               COUNT(*)::int AS clear_count,
               MAX(r.xp_awarded) AS xp_awarded,
               MIN(r.finished_at) AS first_cleared_at
        FROM public.linux_quest_runs AS r
        WHERE r.member_id = %s AND r.play_mode = 'STORY' AND r.run_status = 'CLEARED'
        GROUP BY r.stage_id, r.difficulty
        ORDER BY r.stage_id
        """,
        (member_id,),
    )
    return list(cursor.fetchall())


def time_attack_bests(cursor, member_id: int) -> list[dict]:
    cursor.execute(
        """
        SELECT DISTINCT ON (r.difficulty) r.difficulty, r.cleared_count, r.score, r.duration_ms, r.finished_at
        FROM public.linux_quest_runs AS r
        WHERE r.member_id = %s AND r.play_mode = 'TIME_ATTACK' AND r.run_status IN ('FINISHED', 'EXPIRED')
        ORDER BY r.difficulty, r.cleared_count DESC, r.score DESC, r.duration_ms ASC
        """,
        (member_id,),
    )
    return list(cursor.fetchall())


def time_attack_ranking(cursor, difficulty: str) -> list[dict]:
    cursor.execute(
        """
        SELECT DISTINCT ON (r.member_id)
            r.member_id, mb.nickname, r.cleared_count, r.score, r.duration_ms, r.finished_at
        FROM public.linux_quest_runs AS r
        JOIN public.members AS mb ON mb.member_id = r.member_id
        WHERE r.play_mode = 'TIME_ATTACK' AND r.difficulty = %s
          AND r.run_status IN ('FINISHED', 'EXPIRED') AND mb.member_status = 'ACTIVE'
        ORDER BY r.member_id, r.cleared_count DESC, r.score DESC, r.duration_ms ASC
        """,
        (difficulty,),
    )
    rows = list(cursor.fetchall())
    rows.sort(key=lambda row: (-row["cleared_count"], -row["score"], row["duration_ms"] or 0))
    return rows


def achievement_codes(cursor, member_id: int) -> list[str]:
    cursor.execute(
        """
        SELECT d.achievement_code
        FROM public.member_achievements AS m
        JOIN public.achievement_definitions AS d ON d.achievement_id = m.achievement_id
        WHERE m.member_id = %s AND d.achievement_code LIKE 'LQ\\_%%'
        """,
        (member_id,),
    )
    return [row["achievement_code"] for row in cursor.fetchall()]


def grant_achievement(cursor, member_id: int, code: str, run_id: int) -> bool:
    cursor.execute(
        """
        INSERT INTO public.member_achievements (member_id, achievement_id, award_event_key, award_metadata)
        SELECT %s, d.achievement_id, %s, %s::jsonb
        FROM public.achievement_definitions AS d
        WHERE d.achievement_code = %s AND d.is_active = TRUE
        ON CONFLICT DO NOTHING
        RETURNING achievement_id
        """,
        (member_id, f"LINUX_QUEST:{code}", json.dumps({"game": "linux-quest", "match_id": run_id}), code),
    )
    return cursor.fetchone() is not None


def xp_policy(cursor) -> dict[str, int]:
    """미션 패널 표시용. 실제 지급은 linux_quest_xp_service 가 같은 정책을 트랜잭션 안에서 다시 읽는다."""
    cursor.execute(
        """
        SELECT activity_type, xp_amount
        FROM public.xp_award_policies
        WHERE activity_type IN ('LINUX_QUEST_EASY', 'LINUX_QUEST_NORMAL', 'LINUX_QUEST_HARD')
        """
    )
    return {row["activity_type"].removeprefix("LINUX_QUEST_"): row["xp_amount"] for row in cursor.fetchall()}
