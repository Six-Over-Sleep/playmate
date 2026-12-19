"""경기 이탈 확정과 WebSocket 재접속 간 동시성 제어."""

from anyio import from_thread

from app.core.db_connect import db_cursor

from app.repositories.coding_battle_lobby_repository import (
    load_match,
    load_players,
)

from app.repositories.coding_battle_result_repository import (
    finish_locked_match,
    settle_locked_match,
    load_attempts,
)

from app.repositories.coding_battle_submission_repository import (
    get_server_now,
)

from app.services.coding_battle_policy import (
    PENDING_STATUSES,
)

from app.services.coding_battle_disconnect_policy import (
    decide_disconnect,
)


def lock_presence_members(cursor, member_ids):
    members = sorted(set(member_ids))

    if not members or any(
        type(member) is not int or member <= 0
        for member in members
    ):
        raise ValueError("Invalid presence member")

    # 같은 순서로 잠금을 획득해 교착 위험을 줄인다.
    for member_id in members:
        cursor.execute(
            """
            SELECT pg_advisory_xact_lock(
                hashtextextended(%s, 0)
            )
            """,
            (
                f"playmate:battle:presence:{member_id}",
            ),
        )


def configure_transaction(cursor):
    cursor.execute(
        "SET LOCAL lock_timeout = '3s'"
    )

    cursor.execute(
        "SET LOCAL statement_timeout = '10s'"
    )


def register_connection(presence, member_id):
    """run_in_threadpool에서 호출한다."""

    with db_cursor(commit=True) as cursor:
        configure_transaction(cursor)

        lock_presence_members(
            cursor, [member_id]
        )

        # 이탈 확정 중에는 새 연결이 소유권을 바꾸지 못한다.
        return from_thread.run(
            presence.connect,
            member_id,
        )


def settle_disconnected_match(
    cursor,
    match_id,
    member_id,
    read_presence,
):
    match = load_match(
        cursor,
        match_id,
        member_id,
        write=True,
    )

    # 정상 경기 종료가 이탈 판정보다 우선한다.
    match = settle_locked_match(
        cursor,
        match,
    )

    if match["status"] != "RUNNING":
        return match

    now = get_server_now(cursor)

    if not (
        match["started_at"]
        <= now
        < match["deadline_at"]
    ):
        return match

    attempts = load_attempts(
        cursor,
        match_id,
    )

    # 접수된 공식 제출을 임의로 무효화하지 않는다.
    if any(
        attempt["judge_status"] in PENDING_STATUSES
        for attempt in attempts
    ):
        return match

    players = load_players(
        cursor,
        match_id,
    )

    members = [
        player["member_id"]
        for player in players
    ]

    lock_presence_members(
        cursor,
        members,
    )

    # PostgreSQL 잠금을 유지한 채 최신 Redis 상태를 확인한다.
    presence = read_presence(members)

    now = get_server_now(cursor)

    # Redis 조회 중 마감 시각이 지났을 수도 있다.
    match = settle_locked_match(
        cursor,
        match,
        now=now,
    )

    if match["status"] != "RUNNING":
        return match

    outcome = decide_disconnect(
        members,
        presence,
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
        forfeiter_id=outcome.disconnected_member_id,
    )


def settle_disconnection(
    presence,
    match_id,
    member_id,
):
    """run_in_threadpool에서 호출하는 실제 서비스 진입점."""

    with db_cursor(commit=True) as cursor:
        configure_transaction(cursor)

        return settle_disconnected_match(
            cursor,
            match_id,
            member_id,
            lambda members: from_thread.run(
                presence.snapshot,
                members,
            ),
        )
