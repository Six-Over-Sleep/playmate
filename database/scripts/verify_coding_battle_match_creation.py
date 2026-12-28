"""Issue #273: PostgreSQL 경기 생성 통합 테스트."""

from contextlib import closing
from datetime import datetime
from getpass import getpass
from uuid import uuid4

import psycopg2
from psycopg2.extras import RealDictCursor

from verify_coding_battle_selection import (
    DB_CONFIG,
    verify_baseline,
)

from app.repositories.coding_battle_match_repository import (
    create_reserved_match,
    MatchCreationConflict,
)

from app.repositories.coding_battle_lobby_repository import (
    get_lobby,
    mark_ready,
    cancel_waiting_match,
    LobbyNotFound,
)

from app.services.coding_battle_service import (
    build_public_problem,
)


def make_reservation(members, difficulty):
    return {
        "state": "reserved",
        "reservation_id": str(uuid4()),
        "difficulty": difficulty,
        "players": [
            {
                "member_id": str(member),
                "ticket_id": str(uuid4()),
            }
            for member in members
        ],
    }


def select_members(cursor):
    cursor.execute("""
        SELECT m.member_id
        FROM public.members AS m
        JOIN public.member_enrollments AS e
            ON e.member_id = m.member_id
        WHERE m.member_status = 'ACTIVE'
          AND e.enrollment_status = 'ACTIVE'
          AND NOT EXISTS (
              SELECT 1
              FROM public.game_match_players AS p
              JOIN public.game_matches AS gm
                  ON gm.match_id = p.match_id
              JOIN public.games AS g
                  ON g.game_id = gm.game_id
              WHERE p.member_id = m.member_id
                AND g.slug = 'code-challenge'
                AND gm.game_mode = 'DUEL'
                AND gm.status IN ('WAITING', 'RUNNING')
          )
        GROUP BY m.member_id
        HAVING COUNT(*) = 1
        ORDER BY m.member_id
        LIMIT 2
    """)

    members = [
        row["member_id"]
        for row in cursor.fetchall()
    ]

    if len(members) != 2:
        raise RuntimeError(
            "Two eligible test members are required"
        )

    return members


def verify_match(cursor, game, members, difficulty, identifiers):
    reservation = make_reservation(
        members,
        difficulty,
    )

    identifiers.append(
        reservation["reservation_id"]
    )

    result = create_reserved_match(
        cursor,
        reservation,
    )

    match_id = int(result["match_id"])

    assert result["state"] == "matched"
    assert "rules_snapshot" not in result

    cursor.execute("""
        SELECT
            game_id,
            game_mode,
            status,
            max_players,
            question_id,
            rules_snapshot,
            started_at,
            deadline_at
        FROM public.game_matches
        WHERE match_id = %s
    """, (match_id,))

    match = cursor.fetchone()

    assert match["game_id"] == game["game_id"]
    assert match["game_mode"] == "DUEL"
    assert match["status"] == "WAITING"
    assert match["max_players"] == 2
    assert match["started_at"] is None
    assert match["deadline_at"] is None

    snapshot = match["rules_snapshot"]

    assert snapshot["matchmaking_reservation_id"] == (
        reservation["reservation_id"]
    )

    assert snapshot["problem"]["question_id"] == (
        match["question_id"]
    )

    public = build_public_problem(snapshot)

    assert public.difficulty == difficulty

    assert not {
        "answer_key",
        "hidden_tests",
        "solution_code",
        "judge_config",
    }.intersection(public.model_dump())

    cursor.execute("""
        SELECT
            p.member_id,
            p.cohort_id,
            p.player_status,
            e.cohort_id AS expected_cohort_id
        FROM public.game_match_players AS p
        JOIN public.member_enrollments AS e
            ON e.member_id = p.member_id
           AND e.enrollment_status = 'ACTIVE'
        WHERE p.match_id = %s
        ORDER BY p.member_id
    """, (match_id,))

    players = cursor.fetchall()

    assert len(players) == 2

    assert [
        player["member_id"]
        for player in players
    ] == sorted(members)

    for player in players:
        assert player["player_status"] == "JOINED"
        assert player["cohort_id"] == player["expected_cohort_id"]

    print(f"PASS: {difficulty.upper()} MATCH CREATED")
    print(f"PASS: {difficulty.upper()} TWO PLAYERS")

    # 동일 예약 ID 재시도
    retry = create_reserved_match(
        cursor,
        reservation,
    )

    assert retry == result

    print(f"PASS: {difficulty.upper()} IDEMPOTENCY")

    # 다른 예약 ID로 동일 사용자가 중복 참여하면 차단
    try:
        create_reserved_match(
            cursor,
            make_reservation(members, difficulty),
        )
    except MatchCreationConflict:
        print(
            f"PASS: {difficulty.upper()} "
            "DUPLICATE MATCH BLOCKED"
        )
    else:
        raise RuntimeError(
            "Duplicate active match was allowed"
        )


    # 경기 시작 상태 전이를 검증한 뒤 저장점으로 복원한다.
    cursor.execute("SAVEPOINT lobby_test")

    try:
        first, second = members

        initial = get_lobby(cursor, match_id, first)

        assert initial["state"] == "waiting"
        assert initial["problem"] is None

        # 다른 사용자는 경기 정보를 조회할 수 없다.
        try:
            get_lobby(cursor, match_id, 0)
        except LobbyNotFound:
            pass
        else:
            raise RuntimeError("Unauthorized lobby access")

        one_ready = mark_ready(
            cursor,
            match_id,
            first,
        )

        assert one_ready["state"] == "waiting"
        assert one_ready["problem"] is None

        assert sum(
            player["ready"]
            for player in one_ready["players"]
        ) == 1

        both_ready = mark_ready(
            cursor,
            match_id,
            second,
        )

        assert both_ready["state"] == "countdown"
        assert both_ready["problem"] is None

        assert all(
            player["ready"]
            for player in both_ready["players"]
        )

        started_at = datetime.fromisoformat(
            both_ready["started_at"]
        )

        deadline_at = datetime.fromisoformat(
            both_ready["deadline_at"]
        )

        expected_duration = {
            "easy": 180,
            "normal": 300,
            "hard": 600,
        }[difficulty]

        assert (
            deadline_at - started_at
        ).total_seconds() == expected_duration

        # 중복 준비 요청으로 시작 시각이 바뀌면 안 된다.
        retry = mark_ready(
            cursor,
            match_id,
            second,
        )

        assert retry["started_at"] == both_ready["started_at"]
        assert retry["deadline_at"] == both_ready["deadline_at"]

        print(
            f"PASS: {difficulty.upper()} "
            "READY AND COUNTDOWN"
        )

        print(
            f"PASS: {difficulty.upper()} "
            "PRESTART PROBLEM HIDDEN"
        )

        # 실제 서버 시각으로 카운트다운 종료를 검증한다.
        cursor.execute("SELECT pg_sleep(3.1)")

        player_a = get_lobby(
            cursor,
            match_id,
            first,
        )

        player_b = get_lobby(
            cursor,
            match_id,
            second,
        )

        assert player_a["state"] == "playing"
        assert player_b["state"] == "playing"

        assert player_a["problem"] is not None

        assert player_a["problem"] == player_b["problem"]

        assert player_a["started_at"] == player_b["started_at"]
        assert player_a["deadline_at"] == player_b["deadline_at"]

        assert not {
            "answer_key",
            "hidden_tests",
            "solution_code",
            "judge_config",
        }.intersection(player_a["problem"])

        print(
            f"PASS: {difficulty.upper()} "
            "SAME PROBLEM AND DEADLINE"
        )

    finally:
        cursor.execute(
            "ROLLBACK TO SAVEPOINT lobby_test"
        )

        cursor.execute(
            "RELEASE SAVEPOINT lobby_test"
        )

    # 실제 Repository의 경기 취소 기능도 검증한다.
    cancelled = cancel_waiting_match(
        cursor,
        match_id,
        members[0],
    )

    assert cancelled["state"] == "cancelled"
    assert cancelled["problem"] is None

    print(
        f"PASS: {difficulty.upper()} "
        "WAITING MATCH CANCELLED"
    )


def main():
    password = getpass(
        "Docker PostgreSQL password: "
    )

    identifiers = []

    with closing(
        psycopg2.connect(
            **DB_CONFIG,
            password=password,
        )
    ) as conn:
        try:
            with conn.cursor(
                cursor_factory=RealDictCursor,
            ) as cursor:

                cursor.execute(
                    "SET LOCAL statement_timeout = '60s'"
                )
                cursor.execute(
                    "SET LOCAL lock_timeout = '5s'"
                )

                game = verify_baseline(cursor)

                print("PASS: TEST DATABASE BASELINE")

                members = select_members(cursor)

                print("PASS: ELIGIBLE PLAYERS")

                # DRAFT 문제로 실제 경기 생성 불가
                try:
                    create_reserved_match(
                        cursor,
                        make_reservation(members, "easy"),
                    )
                except LookupError:
                    print("PASS: DRAFT PROBLEM BLOCKED")
                else:
                    raise RuntimeError(
                        "Draft problem was exposed"
                    )

                # 동일 트랜잭션 내에서만 게임과 문제 공개
                cursor.execute("""
                    UPDATE public.games
                    SET status = 'PUBLISHED'
                    WHERE game_id = %s
                """, (game["game_id"],))

                cursor.execute("""
                    UPDATE public.game_questions
                    SET status = 'PUBLISHED'
                    WHERE game_id = %s
                """, (game["game_id"],))

                for difficulty in (
                    "easy",
                    "normal",
                    "hard",
                ):
                    verify_match(
                        cursor,
                        game,
                        members,
                        difficulty,
                        identifiers,
                    )

        finally:
            conn.rollback()
            print("ROLLBACK: COMPLETE")

        try:
            with conn.cursor(
                cursor_factory=RealDictCursor,
            ) as cursor:

                verify_baseline(cursor)

                cursor.execute("""
                    SELECT COUNT(*) AS total
                    FROM public.game_matches
                    WHERE rules_snapshot
                        ->>'matchmaking_reservation_id'
                        = ANY(%s::text[])
                """, (identifiers,))

                assert cursor.fetchone()["total"] == 0

                print("PASS: TEST MATCHES REMOVED")
                print("PASS: 2000 DRAFT PROBLEMS RESTORED")

        finally:
            conn.rollback()

    print("=" * 50)
    print("POSTGRESQL MATCH CREATION: PASS")
    print("Difficulty: EASY / NORMAL / HARD")
    print("Persistent test rows: 0")
    print("=" * 50)


if __name__ == "__main__":
    main()
