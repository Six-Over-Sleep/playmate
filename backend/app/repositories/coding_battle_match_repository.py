from uuid import UUID

from psycopg2.extras import Json

from app.core.db_connect import db_cursor
from app.services.coding_battle_service import prepare_match_problem


DIFFICULTIES = {
    "easy": 1,
    "normal": 3,
    "hard": 5,
}


class MatchCreationConflict(RuntimeError):
    pass


class MatchCreationRejected(MatchCreationConflict):
    pass


def validate_reservation(reservation: dict) -> tuple:
    if not isinstance(reservation, dict):
        raise ValueError("Invalid reservation")

    if reservation.get("state") != "reserved":
        raise ValueError("Reservation is not pending")

    difficulty = reservation.get("difficulty")

    if not isinstance(difficulty, str) or difficulty not in DIFFICULTIES:
        raise ValueError("Invalid difficulty")

    try:
        reservation_id = str(
            UUID(reservation["reservation_id"])
        )
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid reservation ID") from exc

    players = reservation.get("players")

    if not isinstance(players, list) or len(players) != 2:
        raise ValueError("Exactly two players are required")

    members = []

    for player in players:
        if not isinstance(player, dict):
            raise ValueError("Invalid player")

        value = player.get("member_id")

        if not isinstance(value, str) or not value.isascii() or not value.isdigit():
            raise ValueError("Invalid member ID")

        try:
            member_id = int(value)
        except ValueError as exc:
            raise ValueError("Invalid member ID") from exc

        if not 1 <= member_id <= 2**63 - 1:
            raise ValueError("Invalid member ID")

        members.append(member_id)

    if len(set(members)) != 2:
        raise ValueError("Duplicate players")

    return reservation_id, difficulty, members


def create_reserved_match(cursor, reservation: dict) -> dict:
    reservation_id, difficulty, members = validate_reservation(
        reservation
    )

    # 동일 예약 ID의 동시 DB 저장을 직렬화한다.
    cursor.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        ("playmate:battle:" + reservation_id,),
    )

    # 회원 행을 동일한 순서로 잠가 중복 경기 생성을 방지한다.
    cursor.execute(
        """
        SELECT member_id, member_status
        FROM public.members
        WHERE member_id = ANY(%s::bigint[])
        ORDER BY member_id
        FOR UPDATE
        """,
        (sorted(members),),
    )

    accounts = cursor.fetchall()

    if len(accounts) != 2:
        raise MatchCreationRejected("Player not found")

    # 이미 저장된 예약이면 동일 경기 ID를 반환한다.
    cursor.execute(
        """
        SELECT
            m.match_id,
            m.rules_snapshot->'problem'->>'difficulty'
                AS difficulty,
            ARRAY(
                SELECT p.member_id
                FROM public.game_match_players AS p
                WHERE p.match_id = m.match_id
                ORDER BY p.member_id
            ) AS member_ids
        FROM public.game_matches AS m
        JOIN public.games AS g
            ON g.game_id = m.game_id
        WHERE g.slug = 'code-challenge'
          AND m.game_mode = 'DUEL'
          AND m.rules_snapshot->>'matchmaking_reservation_id' = %s
        """,
        (reservation_id,),
    )

    existing = cursor.fetchall()

    if existing:
        if len(existing) != 1:
            raise MatchCreationConflict(
                "Duplicate reservation records"
            )

        match = existing[0]

        if (
            list(match["member_ids"]) != sorted(members)
            or match["difficulty"] != str(DIFFICULTIES[difficulty])
        ):
            raise MatchCreationConflict(
                "Reservation data mismatch"
            )

        return {
            "match_id": str(match["match_id"]),
            "reservation_id": reservation_id,
            "state": "matched",
        }

    if any(
        account["member_status"] != "ACTIVE"
        for account in accounts
    ):
        raise MatchCreationRejected("Inactive player")

    # Redis 상태 유실 시에도 DB에서 활성 경기 참여 여부를 확인한다.
    cursor.execute(
        """
        SELECT m.match_id
        FROM public.game_matches AS m
        JOIN public.game_match_players AS p
            ON p.match_id = m.match_id
        JOIN public.games AS g
            ON g.game_id = m.game_id
        WHERE p.member_id = ANY(%s::bigint[])
          AND g.slug = 'code-challenge'
          AND m.game_mode = 'DUEL'
          AND m.status IN ('WAITING', 'RUNNING')
        LIMIT 1
        """,
        (members,),
    )

    if cursor.fetchone() is not None:
        raise MatchCreationRejected(
            "Player already in an active match"
        )

    cursor.execute(
        """
        SELECT member_id, cohort_id
        FROM public.member_enrollments
        WHERE member_id = ANY(%s::bigint[])
          AND enrollment_status = 'ACTIVE'
        ORDER BY member_id, cohort_id
        FOR SHARE
        """,
        (members,),
    )

    enrollments = cursor.fetchall()

    cohorts = {
        row["member_id"]: row["cohort_id"]
        for row in enrollments
    }

    if (
        len(enrollments) != 2
        or set(cohorts) != set(members)
    ):
        raise MatchCreationRejected(
            "Invalid player enrollment"
        )

    # 기존 랜덤 문제 출제 로직을 재사용한다.
    selected = prepare_match_problem(
        cursor,
        difficulty,
    )

    game_id = selected["game_id"]

    snapshot = {
        **selected["rules_snapshot"],
        "matchmaking_reservation_id": reservation_id,
    }

    question_id = snapshot["problem"]["question_id"]

    cursor.execute(
        """
        INSERT INTO public.game_matches (
            game_id,
            game_mode,
            host_member_id,
            status,
            max_players,
            question_id,
            rules_snapshot
        )
        VALUES (
            %s, 'DUEL', %s, 'WAITING', 2, %s, %s
        )
        RETURNING match_id
        """,
        (
            game_id,
            members[0],
            question_id,
            Json(snapshot),
        ),
    )

    match_id = cursor.fetchone()["match_id"]

    cursor.executemany(
        """
        INSERT INTO public.game_match_players (
            match_id,
            member_id,
            cohort_id,
            player_status
        )
        VALUES (%s, %s, %s, 'JOINED')
        """,
        [
            (match_id, member_id, cohorts[member_id])
            for member_id in members
        ],
    )

    # 정답 및 비공개 문제 스냅샷을 반환하지 않는다.
    return {
        "match_id": str(match_id),
        "reservation_id": reservation_id,
        "state": "matched",
    }


def persist_reserved_match(reservation: dict) -> dict:
    with db_cursor(commit=True) as cursor:
        return create_reserved_match(
            cursor,
            reservation,
        )


def find_active_match(member_id: int) -> dict | None:
    with db_cursor(read_only=True) as cursor:
        cursor.execute(
            """
            SELECT
                m.match_id,
                m.rules_snapshot->'problem'->>'difficulty'
                    AS difficulty
            FROM public.game_matches AS m
            JOIN public.game_match_players AS p
                ON p.match_id = m.match_id
            JOIN public.games AS g
                ON g.game_id = m.game_id
            WHERE p.member_id = %s
              AND g.slug = 'code-challenge'
              AND m.game_mode = 'DUEL'
              AND m.status IN ('WAITING', 'RUNNING')
            LIMIT 2
            """,
            (member_id,),
        )

        rows = cursor.fetchall()

        if not rows:
            return None

        if len(rows) != 1:
            raise MatchCreationConflict(
                "Multiple active matches"
            )

        row = rows[0]

        difficulties = {
            "1": "easy",
            "3": "normal",
            "5": "hard",
        }

        return {
            "state": "matched",
            "match_id": str(row["match_id"]),
            "difficulty": difficulties[row["difficulty"]],
        }
