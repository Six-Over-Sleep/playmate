"""Code Shuffle(python-block) 저장소.

기존 GameZone 공용 테이블(games, game_matches, game_match_players, game_attempts)과 082의 python_block_runs만 쓴다.
모든 쿼리는 파라미터 바인딩을 쓰고, 080 전용 컬럼(question_id·judge_status 등)은 쓰지 않는다(NULL 유지).

잠금 순서(서비스 전체 공통, 교착 방지)
  1. 회원 시작 advisory lock (시작 요청만)
  2. python_block_runs 행 FOR UPDATE
  3. games 행 FOR SHARE (새 경기 생성 직전만)
  4. game_matches → game_match_players 행 INSERT/UPDATE
  5. game_attempts INSERT
  6. member_levels 행 FOR UPDATE → member_xp_history INSERT (XP 서비스)
"""
from __future__ import annotations

import json
from datetime import datetime

GAME_SLUG = "python-block"

RUN_COLUMNS = """
    r.match_id, r.member_id, r.difficulty, r.problem_id, r.problem_version, r.problem_hash, r.is_ranked,
    r.run_status, r.time_limit_ms, r.deadline_at, r.max_attempts, r.attempts_used, r.remaining_ms_at_clear,
    r.score_policy_version, r.xp_status, r.xp_awarded, r.snapshot, r.created_at, r.finished_at,
    m.started_at, p.score, p.duration_ms
"""
RUN_FROM = """
    FROM public.python_block_runs AS r
    JOIN public.game_matches AS m ON m.match_id = r.match_id
    JOIN public.game_match_players AS p ON p.match_id = r.match_id AND p.member_id = r.member_id
"""


def db_now(cursor) -> datetime:
    """잠금을 얻은 뒤의 DB 기준 시각. FOR UPDATE 조회 안의 clock_timestamp()는 잠금 대기 전에 계산될 수 있다."""
    cursor.execute("SELECT clock_timestamp() AS now")
    return cursor.fetchone()["now"]


def game(cursor) -> dict | None:
    cursor.execute(
        """
        SELECT game_id, slug, title, status, game_type, category_code, supported_modes
        FROM public.games WHERE slug = %s
        """,
        (GAME_SLUG,),
    )
    return cursor.fetchone()


def lock_game(cursor) -> dict | None:
    """새 경기 생성 직전 게임 행의 최신 상태를 읽고 커밋까지 상태 변경을 막는다.

    FOR SHARE: 상태 UPDATE(FOR NO KEY UPDATE)와는 충돌하지만, 다른 회원의 시작(FOR SHARE)과
    game_matches FK 확인(FOR KEY SHARE)과는 충돌하지 않는 가장 약한 잠금이다.
    """
    cursor.execute("SELECT game_id, status FROM public.games WHERE slug = %s FOR SHARE", (GAME_SLUG,))
    return cursor.fetchone()


def member_cohort(cursor, member_id: int) -> int | None:
    """정상 회원의 현재 기수(ACTIVE 우선, 없으면 COMPLETED). 탈퇴 회원·기수 없음은 None."""
    cursor.execute(
        """
        SELECT e.cohort_id
        FROM public.member_enrollments AS e
        JOIN public.members AS mb ON mb.member_id = e.member_id
        WHERE e.member_id = %s
          AND mb.member_status = 'ACTIVE'
          AND e.enrollment_status IN ('ACTIVE', 'COMPLETED')
        ORDER BY (e.enrollment_status = 'ACTIVE') DESC, e.cohort_id DESC
        LIMIT 1
        """,
        (member_id,),
    )
    row = cursor.fetchone()
    return row["cohort_id"] if row else None


def lock_member_start(cursor, member_id: int) -> None:
    """같은 회원의 시작 요청을 트랜잭션 단위로 직렬화한다(회원 행 대신 advisory lock)."""
    cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"python-block:start:{member_id}",))


def lock_running_run(cursor, member_id: int) -> dict | None:
    cursor.execute(
        f"""
        SELECT {RUN_COLUMNS} {RUN_FROM}
        WHERE r.member_id = %s AND r.run_status = 'RUNNING'
        FOR UPDATE OF r
        """,
        (member_id,),
    )
    return cursor.fetchone()


def lock_run(cursor, run_id: int, member_id: int) -> dict | None:
    """회원 소유 경기만 잠근다. 다른 회원의 경기는 존재 여부와 관계없이 None."""
    cursor.execute(
        f"""
        SELECT {RUN_COLUMNS} {RUN_FROM}
        WHERE r.match_id = %s AND r.member_id = %s
        FOR UPDATE OF r
        """,
        (run_id, member_id),
    )
    return cursor.fetchone()


def get_run(cursor, run_id: int, member_id: int) -> dict | None:
    cursor.execute(
        f"""
        SELECT {RUN_COLUMNS} {RUN_FROM}
        WHERE r.match_id = %s AND r.member_id = %s
        """,
        (run_id, member_id),
    )
    return cursor.fetchone()


def latest_running_id(cursor, member_id: int) -> int | None:
    cursor.execute(
        "SELECT match_id FROM public.python_block_runs WHERE member_id = %s AND run_status = 'RUNNING'",
        (member_id,),
    )
    row = cursor.fetchone()
    return row["match_id"] if row else None


def ranked_problem_ids(cursor, member_id: int) -> set[str]:
    """공식 도전을 이미 사용한 문제(상태 무관). 첫 플레이 판정의 기준."""
    cursor.execute(
        "SELECT DISTINCT problem_id FROM public.python_block_runs WHERE member_id = %s AND is_ranked",
        (member_id,),
    )
    return {row["problem_id"] for row in cursor.fetchall()}


def last_problem_id(cursor, member_id: int, difficulty: str) -> str | None:
    cursor.execute(
        """
        SELECT problem_id FROM public.python_block_runs
        WHERE member_id = %s AND difficulty = %s
        ORDER BY created_at DESC, match_id DESC LIMIT 1
        """,
        (member_id, difficulty),
    )
    row = cursor.fetchone()
    return row["problem_id"] if row else None


def create_run(cursor, *, game_id: int, member_id: int, cohort_id: int, difficulty: str, problem_id: str,
               problem_version: int, problem_hash: str, is_ranked: bool, time_limit_ms: int, max_attempts: int,
               score_policy_version: int, snapshot: dict) -> int:
    """한 트랜잭션에서 game_matches → game_match_players → python_block_runs 순서로 넣는다."""
    cursor.execute(
        """
        INSERT INTO public.game_matches (game_id, game_mode, host_member_id, status, max_players, started_at)
        VALUES (%s, 'SOLO', %s, 'RUNNING', 1, clock_timestamp())
        RETURNING match_id, started_at
        """,
        (game_id, member_id),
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
        INSERT INTO public.python_block_runs
            (match_id, member_id, difficulty, problem_id, problem_version, problem_hash, is_ranked,
             time_limit_ms, deadline_at, max_attempts, score_policy_version, snapshot)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s,
                %s::timestamptz + %s * INTERVAL '1 millisecond', %s, %s, %s::jsonb)
        """,
        (match["match_id"], member_id, difficulty, problem_id, problem_version, problem_hash, is_ranked,
         time_limit_ms, match["started_at"], time_limit_ms, max_attempts, score_policy_version,
         json.dumps(snapshot, ensure_ascii=False)),
    )
    return match["match_id"]


def attempt_by_request(cursor, member_id: int, request_id: str) -> dict | None:
    """같은 회원의 request_id 사용 기록. 다른 경기·게임의 내용은 호출자가 응답에 쓰지 않는다."""
    cursor.execute(
        """
        SELECT match_id, attempt_no, submission, is_correct, points_awarded, elapsed_ms
        FROM public.game_attempts
        WHERE member_id = %s AND request_id = %s
        """,
        (member_id, request_id),
    )
    return cursor.fetchone()


def insert_attempt(cursor, *, run_id: int, member_id: int, attempt_no: int, request_id: str, order: list[str],
                   is_correct: bool, points: int, elapsed_ms: int, submitted_at: datetime) -> bool:
    """제출 기록. request_id가 다른 트랜잭션에서 먼저 쓰였으면 False(UNIQUE 충돌을 500으로 만들지 않는다)."""
    cursor.execute(
        """
        INSERT INTO public.game_attempts
            (match_id, member_id, question_id, attempt_no, request_id, submission, is_correct, points_awarded,
             elapsed_ms, submitted_at)
        VALUES (%s, %s, NULL, %s, %s, %s::jsonb, %s, %s, %s, %s)
        ON CONFLICT (member_id, request_id) DO NOTHING
        RETURNING attempt_id
        """,
        (run_id, member_id, attempt_no, request_id, json.dumps({"order": order}), is_correct, points, elapsed_ms,
         submitted_at),
    )
    return cursor.fetchone() is not None


def attempts(cursor, run_id: int, member_id: int) -> list[dict]:
    cursor.execute(
        """
        SELECT attempt_no, submission, is_correct, points_awarded, elapsed_ms
        FROM public.game_attempts
        WHERE match_id = %s AND member_id = %s
        ORDER BY attempt_no
        """,
        (run_id, member_id),
    )
    return list(cursor.fetchall())


def record_wrong(cursor, run_id: int) -> None:
    cursor.execute(
        """
        UPDATE public.python_block_runs SET attempts_used = attempts_used + 1
        WHERE match_id = %s AND run_status = 'RUNNING'
        """,
        (run_id,),
    )
    _require_one(cursor)


def finish_run(cursor, run: dict, *, status: str, finished_at: datetime, count_submission: bool,
               remaining_ms: int | None, score: int, duration_ms: int, finalized_at: datetime) -> None:
    """전용 상태 → 공용 경기 → 참가자 결과를 같은 트랜잭션에서 확정한다(XP 상태는 별도 UPDATE)."""
    cursor.execute(
        """
        UPDATE public.python_block_runs
        SET run_status = %s, finished_at = %s,
            attempts_used = attempts_used + %s,
            remaining_ms_at_clear = %s
        WHERE match_id = %s AND run_status = 'RUNNING'
        """,
        (status, finished_at, 1 if count_submission else 0, remaining_ms, run["match_id"]),
    )
    _require_one(cursor)
    match_status = {"CLEARED": "FINISHED", "FAILED": "FINISHED", "EXPIRED": "EXPIRED", "ABANDONED": "CANCELLED"}
    cursor.execute(
        """
        UPDATE public.game_matches SET status = %s, finished_at = %s
        WHERE match_id = %s AND status = 'RUNNING'
        """,
        (match_status[status], finished_at, run["match_id"]),
    )
    _require_one(cursor)
    # 공식 결과만 is_valid=TRUE: 공용 랭킹 뷰(v_game_member_rankings)는 is_valid=TRUE를 합산하므로
    # 연습 기록은 FALSE로 남겨 반복 합산을 막는다.
    cursor.execute(
        """
        UPDATE public.game_match_players
        SET player_status = %s, score = %s, duration_ms = %s, is_valid = %s, finalized_at = %s
        WHERE match_id = %s AND member_id = %s AND finalized_at IS NULL
        """,
        ("LEFT" if status == "ABANDONED" else "FINISHED", score, duration_ms, bool(run["is_ranked"]),
         finalized_at, run["match_id"], run["member_id"]),
    )
    _require_one(cursor)
    if status in ("CLEARED", "FAILED", "EXPIRED"):
        from app.core.game_overview_live import mark_changed
        mark_changed(cursor)


def set_xp(cursor, run_id: int, status: str, amount: int) -> None:
    cursor.execute(
        """
        UPDATE public.python_block_runs SET xp_status = %s, xp_awarded = %s
        WHERE match_id = %s AND run_status <> 'RUNNING' AND xp_status = 'PENDING'
        """,
        (status, amount, run_id),
    )
    _require_one(cursor)


def _require_one(cursor) -> None:
    if cursor.rowcount != 1:
        raise RuntimeError("python-block 경기 상태가 예상과 다릅니다.")


# ---------------------------------------------------------------- 개인 기록·랭킹 (읽기 전용, 스냅샷 미조회)
def running_deadline(cursor, member_id: int) -> dict | None:
    cursor.execute(
        """
        SELECT match_id, deadline_at FROM public.python_block_runs
        WHERE member_id = %s AND run_status = 'RUNNING'
        """,
        (member_id,),
    )
    return cursor.fetchone()


def record_summary(cursor, member_id: int, difficulty: str | None, score_policy_version: int) -> dict[str, dict]:
    """종료 경기 집계. 반환 키: all / ranked / practice(해당 경기가 없으면 키 없음)."""
    cursor.execute(
        """
        SELECT CASE WHEN GROUPING(r.is_ranked) = 1 THEN 'all'
                    WHEN r.is_ranked THEN 'ranked' ELSE 'practice' END AS scope,
               COUNT(*) AS finished_count,
               COUNT(*) FILTER (WHERE r.run_status = 'CLEARED') AS cleared_count,
               COUNT(*) FILTER (WHERE r.run_status = 'FAILED') AS failed_count,
               COUNT(*) FILTER (WHERE r.run_status = 'EXPIRED') AS expired_count,
               COUNT(*) FILTER (WHERE r.run_status = 'ABANDONED') AS abandoned_count,
               COALESCE(SUM(r.attempts_used), 0)::bigint AS submission_count,
               COALESCE(SUM(r.xp_awarded), 0)::bigint AS xp_awarded,
               MIN(p.duration_ms) FILTER (WHERE r.run_status = 'CLEARED') AS fastest_clear_ms,
               MAX(p.score) FILTER (WHERE r.run_status = 'CLEARED' AND r.score_policy_version = %(version)s)
                   AS best_score,
               COALESCE(SUM(p.score) FILTER (WHERE r.run_status = 'CLEARED'
                                               AND r.score_policy_version = %(version)s), 0)::bigint AS total_score
        FROM public.python_block_runs AS r
        JOIN public.game_match_players AS p ON p.match_id = r.match_id AND p.member_id = r.member_id
        WHERE r.member_id = %(member_id)s
          AND r.run_status <> 'RUNNING'
          AND (%(difficulty)s::text IS NULL OR r.difficulty = %(difficulty)s)
        GROUP BY GROUPING SETS ((r.is_ranked), ())
        """,
        {"member_id": member_id, "difficulty": difficulty, "version": score_policy_version},
    )
    return {row["scope"]: dict(row) for row in cursor.fetchall()}


def recent_runs(cursor, member_id: int, difficulty: str | None, ranked: bool | None, limit: int,
                offset: int) -> list[dict]:
    cursor.execute(
        """
        SELECT r.match_id AS run_id, r.problem_id, r.difficulty, r.is_ranked, r.run_status, r.attempts_used,
               p.score, p.duration_ms, r.xp_status, r.xp_awarded, r.finished_at, r.score_policy_version
        FROM public.python_block_runs AS r
        JOIN public.game_match_players AS p ON p.match_id = r.match_id AND p.member_id = r.member_id
        WHERE r.member_id = %(member_id)s
          AND r.run_status <> 'RUNNING'
          AND (%(difficulty)s::text IS NULL OR r.difficulty = %(difficulty)s)
          AND (%(ranked)s::boolean IS NULL OR r.is_ranked = %(ranked)s)
        ORDER BY r.finished_at DESC, r.match_id DESC
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        {"member_id": member_id, "difficulty": difficulty, "ranked": ranked, "limit": limit, "offset": offset},
    )
    return [dict(row) for row in cursor.fetchall()]


def problem_progress(cursor, member_id: int, active: list[tuple[str, str]]) -> list[dict]:
    """활성 문제 (problem_id, 난이도) 목록 기준 공식 도전·클리어 수. 문제당 공식 경기는 최대 1건(부분 UNIQUE)."""
    cursor.execute(
        """
        SELECT a.difficulty,
               COUNT(*) AS active_count,
               COUNT(r.match_id) AS attempted_count,
               COUNT(*) FILTER (WHERE r.run_status = 'CLEARED') AS cleared_count
        FROM unnest(%s::text[], %s::text[]) AS a(problem_id, difficulty)
        LEFT JOIN public.python_block_runs AS r
          ON r.member_id = %s AND r.problem_id = a.problem_id AND r.is_ranked
        GROUP BY a.difficulty
        """,
        ([item[0] for item in active], [item[1] for item in active], member_id),
    )
    return [dict(row) for row in cursor.fetchall()]


def ranking(cursor, member_id: int, difficulty: str | None, score_policy_version: int, size: int) -> list[dict]:
    """상위 size명과 요청 회원 행. member_id는 is_me 판정·동점 정렬용이며 응답에 쓰지 않는다."""
    cursor.execute(
        """
        WITH totals AS (
            SELECT r.member_id, SUM(p.score)::bigint AS total_score, COUNT(*) AS cleared_count,
                   MAX(p.score) AS best_score
            FROM public.python_block_runs AS r
            JOIN public.game_match_players AS p ON p.match_id = r.match_id AND p.member_id = r.member_id
            WHERE r.is_ranked AND r.run_status = 'CLEARED'
              AND r.score_policy_version = %(version)s
              AND (%(difficulty)s::text IS NULL OR r.difficulty = %(difficulty)s)
              AND p.is_valid AND p.finalized_at IS NOT NULL
            GROUP BY r.member_id
        ), ranked AS (
            SELECT t.*, COALESCE(NULLIF(mb.nickname, ''), '회원') AS nickname,
                   RANK() OVER (ORDER BY t.total_score DESC) AS rank,
                   ROW_NUMBER() OVER (ORDER BY t.total_score DESC, t.member_id) AS position,
                   COUNT(*) OVER () AS total_participants
            FROM totals AS t
            JOIN public.members AS mb ON mb.member_id = t.member_id
            WHERE mb.member_status = 'ACTIVE'
        )
        SELECT member_id, nickname, total_score, cleared_count, best_score, rank, position, total_participants
        FROM ranked
        WHERE position <= %(size)s OR member_id = %(member_id)s
        ORDER BY position
        """,
        {"member_id": member_id, "difficulty": difficulty, "version": score_policy_version, "size": size},
    )
    return list(cursor.fetchall())
