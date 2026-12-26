"""종료된 코딩 배틀 결과 및 개인 전적 조회."""

from app.core.db_connect import db_cursor

from app.repositories.coding_battle_lobby_repository import (
    load_match,
    load_players,
    LobbyConflict,
)

from app.services.coding_battle_policy import (
    CHARGED_STATUSES,
)

from app.services.coding_battle_service import (
    build_public_problem,
)


def get_awarded_xp(cursor, match, match_id, member_id):
    """Read the actual XP award without modifying the ledger."""
    if (
        match["status"] != "FINISHED"
        or match["finish_reason"] != "ACCEPTED"
        or match["winner_member_id"] != member_id
    ):
        return 0

    cursor.execute(
        """
        SELECT xp_change
        FROM public.member_xp_history
        WHERE member_id = %s
          AND event_key = %s
          AND source_type = 'CODING_BATTLE'
          AND xp_change > 0
        """,
        (
            member_id,
            f"CODING_BATTLE:MATCH:{match_id}",
        ),
    )

    row = cursor.fetchone()

    return int(row["xp_change"]) if row else 0


def outcome_for(member_id, winner_id):
    if winner_id is None:
        return "draw"

    return "win" if member_id == winner_id else "loss"


def elapsed_seconds(started_at, finished_at):
    if started_at is None or finished_at is None:
        return None

    return max(
        0,
        int((finished_at - started_at).total_seconds()),
    )


def load_review_attempts(cursor, match_id):
    cursor.execute(
        """
        SELECT
            attempt_id,
            member_id,
            attempt_no,
            accepted_seq,
            judge_status,
            submitted_at,
            submission->>'source_code' AS source_code,
            submission->'verdict' AS verdict
        FROM public.game_attempts
        WHERE match_id = %s
          AND judge_status IS NOT NULL
        ORDER BY accepted_seq
        """,
        (match_id,),
    )

    return cursor.fetchall()


def serialize_attempt(attempt):
    verdict = attempt.get("verdict") or {}

    # 채점 원문 및 비공개 TC를 응답에 포함하지 않는다.
    return {
        "submission_id": str(attempt["attempt_id"]),
        "attempt_no": attempt["attempt_no"],
        "accepted_seq": str(attempt["accepted_seq"]),
        "judge_status": attempt["judge_status"],
        "submitted_at": attempt["submitted_at"].isoformat(),
        "code": attempt.get("source_code"),
        "passed_count": verdict.get("passed_count"),
        "total_count": verdict.get("total_count"),
        "charge_attempt": (
            attempt["judge_status"] in CHARGED_STATUSES
        ),
    }


def get_match_result(cursor, match_id, member_id):
    # 참가자만 접근할 수 있으며 경기 행의 공유 잠금을 사용한다.
    match = load_match(cursor, match_id, member_id)

    if match["status"] not in {"FINISHED", "CANCELLED"}:
        raise LobbyConflict("RESULT_NOT_READY")

    players = load_players(cursor, match_id)

    opponent = next(
        player for player in players
        if player["member_id"] != member_id
    )

    winner_id = match["winner_member_id"]
    finished_at = match["finished_at"]
    snapshot = match["rules_snapshot"]

    response = {
        "match_id": str(match_id),
        "outcome": (
            "cancelled"
            if match["status"] == "CANCELLED"
            else outcome_for(member_id, winner_id)
        ),
        "finish_reason": match["finish_reason"],
        "winner_member_id": (
            str(winner_id)
            if winner_id is not None
            else None
        ),
        "finished_at": (
            finished_at.isoformat()
            if finished_at is not None
            else None
        ),
        "elapsed_seconds": elapsed_seconds(
            match["started_at"],
            finished_at,
        ),
        "solve_elapsed_seconds": None,
        "difficulty": {
            1: "easy",
            3: "normal",
            5: "hard",
        }[snapshot["problem"]["difficulty"]],
        "opponent": {
            "member_id": str(opponent["member_id"]),
            "nickname": opponent["nickname"],
            "profile_image_url": opponent["profile_image_url"],
        },
        "xp_awarded": get_awarded_xp(
            cursor, match, match_id, member_id
        ),
        "used_attempts": 0,
        "passed_count": None,
        "total_count": None,
        "code": None,
        "opponent_code": None,
        "solution_code": None,
        "explanation": None,
        "problem": None,
        "submissions": [],
    }

    # 시작 전 취소 또는 무효 경기는 문제 정답을 공개하지 않는다.
    if match["status"] == "CANCELLED":
        return response

    attempts = load_review_attempts(cursor, match_id)

    own = [
        attempt for attempt in attempts
        if attempt["member_id"] == member_id
    ]

    other = [
        attempt for attempt in attempts
        if attempt["member_id"] == opponent["member_id"]
    ]

    latest = own[-1] if own else None

    last_charged = next(
        (
            attempt for attempt in reversed(own)
            if attempt["judge_status"] in CHARGED_STATUSES
        ),
        None,
    )

    accepted = next(
        (
            attempt for attempt in own
            if attempt["judge_status"] == "ACCEPTED"
        ),
        None,
    )

    if accepted is not None:
        response["solve_elapsed_seconds"] = elapsed_seconds(
            match["started_at"],
            accepted["submitted_at"],
        )

    verdict = (
        last_charged.get("verdict") or {}
        if last_charged is not None
        else {}
    )

    answer = snapshot["problem"]["answer_key"]

    public_problem = build_public_problem(
        snapshot
    ).model_dump()

    public_problem["question_id"] = str(
        public_problem["question_id"]
    )

    response.update({
        "used_attempts": sum(
            attempt["judge_status"] in CHARGED_STATUSES
            for attempt in own
        ),
        "passed_count": verdict.get("passed_count"),
        "total_count": verdict.get("total_count"),
        "code": (
            latest["source_code"]
            if latest else None
        ),
        "opponent_code": (
            other[-1]["source_code"]
            if other else None
        ),
        "solution_code": answer["solution_code"],
        "explanation": answer["explanation"],
        "problem": public_problem,
        "submissions": [
            serialize_attempt(attempt)
            for attempt in own
        ],
    })

    return response


def get_personal_stats(cursor, member_id, limit=20):
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("Invalid history limit")

    # 경기당 참가자 행이 하나이므로 별도 중복 제거가 필요 없다.
    cursor.execute(
        """
        SELECT
            COUNT(*) AS total,
            COUNT(*) FILTER (
                WHERE m.winner_member_id = p.member_id
            ) AS wins,
            COUNT(*) FILTER (
                WHERE m.winner_member_id IS NOT NULL
                  AND m.winner_member_id <> p.member_id
            ) AS losses,
            COUNT(*) FILTER (
                WHERE m.winner_member_id IS NULL
            ) AS draws
        FROM public.game_match_players p
        JOIN public.game_matches m
            ON m.match_id = p.match_id
        JOIN public.games g
            ON g.game_id = m.game_id
        WHERE p.member_id = %s
          AND g.slug = 'code-challenge'
          AND m.game_mode = 'DUEL'
          AND m.status = 'FINISHED'
        """,
        (member_id,),
    )

    counts = dict(cursor.fetchone())

    total = counts["total"]

    cursor.execute(
        """
        SELECT
            m.match_id,
            m.winner_member_id,
            m.finish_reason,
            m.started_at,
            m.finished_at,
            m.rules_snapshot->'problem'->>'difficulty'
                AS difficulty,
            m.rules_snapshot #>>
                '{problem,public_payload,title}'
                AS problem_title,
            opponent.member_id AS opponent_id,
            opponent.nickname AS opponent_nickname
        FROM public.game_match_players p
        JOIN public.game_matches m
            ON m.match_id = p.match_id
        JOIN public.games g
            ON g.game_id = m.game_id
        JOIN public.game_match_players other
            ON other.match_id = p.match_id
           AND other.member_id <> p.member_id
        JOIN public.members opponent
            ON opponent.member_id = other.member_id
        WHERE p.member_id = %s
          AND g.slug = 'code-challenge'
          AND m.game_mode = 'DUEL'
          AND m.status = 'FINISHED'
        ORDER BY m.finished_at DESC, m.match_id DESC
        LIMIT %s
        """,
        (member_id, limit),
    )

    history = [
        {
            "match_id": str(row["match_id"]),
            "outcome": outcome_for(
                member_id,
                row["winner_member_id"],
            ),
            "finish_reason": row["finish_reason"],
            "difficulty": {
                "1": "easy",
                "3": "normal",
                "5": "hard",
            }[row["difficulty"]],
            "problem_title": row["problem_title"],
            "opponent_id": str(row["opponent_id"]),
            "opponent_nickname": row["opponent_nickname"],
            "finished_at": row["finished_at"].isoformat(),
            "elapsed_seconds": elapsed_seconds(
                row["started_at"],
                row["finished_at"],
            ),
        }
        for row in cursor.fetchall()
    ]

    return {
        **counts,
        "win_rate": (
            round(counts["wins"] / total * 100, 1)
            if total else 0.0
        ),
        "recent_matches": history,
    }


def read_result(match_id, member_id):
    with db_cursor() as cursor:

        cursor.execute(
            "SET LOCAL lock_timeout = '3s'"
        )

        cursor.execute(
            "SET LOCAL statement_timeout = '10s'"
        )

        return get_match_result(
            cursor, match_id, member_id
        )


def read_stats(member_id, limit=20):
    with db_cursor() as cursor:

        # 전적과 최근 기록이 동일한 DB 스냅샷을 보도록 한다.
        cursor.execute(
            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"
        )

        cursor.execute(
            "SET LOCAL statement_timeout = '10s'"
        )

        return get_personal_stats(
            cursor, member_id, limit
        )
