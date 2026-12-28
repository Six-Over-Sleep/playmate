from app.core.db_connect import db_cursor
from app.services.coding_battle_service import build_public_problem


DIFFICULTIES = {
    1: ("easy", 180),
    3: ("normal", 300),
    5: ("hard", 600),
}


class LobbyNotFound(RuntimeError):
    pass


class LobbyConflict(RuntimeError):
    pass


def load_match(cursor, match_id, member_id, *, write=False):
    # 잠금 문구는 서버에서 선택하며 사용자 입력을 사용하지 않는다.
    lock = "FOR UPDATE OF m" if write else "FOR SHARE OF m"

    cursor.execute(
        """
        SELECT
            m.match_id,
            m.status,
            m.started_at,
            m.deadline_at,
            m.finished_at,
            m.winner_member_id,
            m.finish_reason,
            m.rules_snapshot
        FROM public.game_matches AS m
        JOIN public.games AS g
            ON g.game_id = m.game_id
        WHERE m.match_id = %s
          AND g.slug = 'code-challenge'
          AND m.game_mode = 'DUEL'
          AND EXISTS (
              SELECT 1
              FROM public.game_match_players AS p
              WHERE p.match_id = m.match_id
                AND p.member_id = %s
          )
        """ + lock,
        (match_id, member_id),
    )

    match = cursor.fetchone()

    if match is None:
        raise LobbyNotFound("Match not found")

    return match


def load_players(cursor, match_id):
    cursor.execute(
        """
        SELECT
            p.member_id,
            p.player_status,
            m.nickname,
            m.profile_image_url,
            m.member_status
        FROM public.game_match_players AS p
        JOIN public.members AS m
            ON m.member_id = p.member_id
        WHERE p.match_id = %s
        ORDER BY p.member_id
        """,
        (match_id,),
    )

    players = cursor.fetchall()

    if len(players) != 2:
        raise LobbyConflict("Invalid player count")

    return players


def get_lobby(cursor, match_id, member_id):
    # 함수 내부 import로 Repository 순환 참조를 방지한다.
    from app.repositories.coding_battle_submission_repository import (
        get_player_progress,
        public_player_progress,
    )

    match = load_match(
        cursor,
        match_id,
        member_id,
    )

    players = load_players(cursor, match_id)

    cursor.execute(
        "SELECT clock_timestamp() AS server_now"
    )

    now = cursor.fetchone()["server_now"]
    snapshot = match["rules_snapshot"]

    difficulty, duration = DIFFICULTIES[
        snapshot["problem"]["difficulty"]
    ]

    status = match["status"]
    started_at = match["started_at"]
    deadline_at = match["deadline_at"]

    phase = status.lower()

    if status == "RUNNING":
        if now < started_at:
            phase = "countdown"
        elif now >= deadline_at:
            phase = "finishing"
        else:
            phase = "playing"

    progress = get_player_progress(cursor, match_id)

    result = {
        "match_id": str(match_id),
        "state": phase,
        "winner_member_id": (
            str(match["winner_member_id"])
            if match["winner_member_id"] is not None
            else None
        ),
        "finish_reason": match["finish_reason"],
        "finished_at": (
            match["finished_at"].isoformat()
            if match["finished_at"]
            else None
        ),
        "difficulty": difficulty,
        "duration_seconds": duration,
        "server_now": now.isoformat(),
        "started_at": (
            started_at.isoformat()
            if started_at else None
        ),
        "deadline_at": (
            deadline_at.isoformat()
            if deadline_at else None
        ),
        "players": [
            {
                "member_id": str(player["member_id"]),
                "nickname": player["nickname"],
                "profile_image_url": player["profile_image_url"],
                "ready": player["player_status"] == "READY",
                "is_me": player["member_id"] == member_id,
                **public_player_progress(
                    progress.get(player["member_id"]),
                    is_me=player["member_id"] == member_id,
                    phase=phase,
                ),
            }
            for player in players
        ],
        "problem": None,
    }

    # 카운트다운이 끝나기 전에는 문제를 반환하지 않는다.
    if phase in {"playing", "finishing"}:
        result["problem"] = build_public_problem(
            snapshot
        ).model_dump()

    return result


def mark_ready(cursor, match_id, member_id):
    match = load_match(
        cursor,
        match_id,
        member_id,
        write=True,
    )

    if match["status"] == "RUNNING":
        return get_lobby(
            cursor, match_id, member_id
        )

    if match["status"] != "WAITING":
        raise LobbyConflict("Match is not waiting")

    players = load_players(cursor, match_id)

    if any(
        player["member_status"] != "ACTIVE"
        or player["player_status"] not in {"JOINED", "READY"}
        for player in players
    ):
        raise LobbyConflict("Player unavailable")

    cursor.execute(
        """
        UPDATE public.game_match_players
        SET player_status = 'READY'
        WHERE match_id = %s
          AND member_id = %s
          AND player_status = 'JOINED'
        """,
        (match_id, member_id),
    )

    all_ready = all(
        player["member_id"] == member_id
        or player["player_status"] == "READY"
        for player in players
    )

    if all_ready:
        snapshot = match["rules_snapshot"]

        difficulty, duration = DIFFICULTIES[
            snapshot["problem"]["difficulty"]
        ]

        rules = snapshot["rules"]
        rule = rules["difficulties"][difficulty]

        if (
            rules["countdown_seconds"] != 3
            or rule["duration_seconds"] != duration
        ):
            raise LobbyConflict("Invalid match rules")

        # 경기 행 잠금으로 두 번째 준비 요청의 중복 시작을 방지한다.
        cursor.execute(
            """
            WITH timing AS (
                SELECT clock_timestamp()
                    + INTERVAL '3 seconds' AS starts
            )
            UPDATE public.game_matches AS m
            SET
                status = 'RUNNING',
                started_at = timing.starts,
                deadline_at = timing.starts
                    + make_interval(secs => %s)
            FROM timing
            WHERE m.match_id = %s
              AND m.status = 'WAITING'
            """,
            (duration, match_id),
        )

        if cursor.rowcount != 1:
            raise LobbyConflict("Match start conflict")

    return get_lobby(
        cursor, match_id, member_id
    )


def cancel_waiting_match(cursor, match_id, member_id):
    match = load_match(
        cursor,
        match_id,
        member_id,
        write=True,
    )

    if match["status"] == "CANCELLED":
        return get_lobby(
            cursor, match_id, member_id
        )

    if match["status"] != "WAITING":
        raise LobbyConflict("Match already started")

    cursor.execute(
        """
        UPDATE public.game_matches
        SET
            status = 'CANCELLED',
            finish_reason = 'CANCELLED'
        WHERE match_id = %s
          AND status = 'WAITING'
        """,
        (match_id,),
    )

    cursor.execute(
        """
        UPDATE public.game_match_players
        SET player_status = 'LEFT'
        WHERE match_id = %s
        """,
        (match_id,),
    )

    return get_lobby(
        cursor, match_id, member_id
    )



def read_lobby(match_id, member_id):
    from app.repositories.coding_battle_result_repository import (
        needs_settlement,
        settle_locked_match,
    )

    with db_cursor(commit=True) as cursor:
        cursor.execute(
            "SET LOCAL lock_timeout = '3s'"
        )

        cursor.execute(
            "SET LOCAL statement_timeout = '10s'"
        )

        # 쓰기 잠금이 필요한 경우에만 경기 종료를 시도한다.
        if needs_settlement(
            cursor, match_id, member_id
        ):
            match = load_match(
                cursor,
                match_id,
                member_id,
                write=True,
            )

            settle_locked_match(cursor, match)

        return get_lobby(
            cursor, match_id, member_id
        )


def ready_lobby(match_id, member_id):
    with db_cursor(commit=True) as cursor:
        return mark_ready(
            cursor, match_id, member_id
        )


def cancel_lobby(match_id, member_id):
    with db_cursor(commit=True) as cursor:
        return cancel_waiting_match(
            cursor, match_id, member_id
        )
