"""코딩 배틀 만료 경기 및 연결 이탈 자동 정리."""

import asyncio
import logging

from anyio import from_thread
from fastapi.concurrency import run_in_threadpool

from app.core.db_connect import db_cursor

from app.repositories.coding_battle_lobby_repository import (
    load_match,
    load_players,
    cancel_waiting_match,
)

from app.repositories.coding_battle_disconnect_repository import (
    configure_transaction,
    settle_disconnected_match,
)

from app.services.coding_battle_presence import (
    BattlePresence,
)

from app.services.coding_battle_matchmaking import (
    CodingBattleMatchmaking,
)


from app.services.coding_battle_reservation_recovery import (
    sweep_reservations,
)


logger = logging.getLogger(__name__)

CLEANUP_INTERVAL_SECONDS = 5
BATCH_SIZE = 20
WAITING_TIMEOUT_SECONDS = 120

TERMINAL_STATUSES = {
    "FINISHED",
    "CANCELLED",
}


def list_candidates(after_id=0):
    with db_cursor() as cursor:
        configure_transaction(cursor)

        cursor.execute(
            """
            SELECT
                m.match_id,
                m.host_member_id
            FROM public.game_matches m
            JOIN public.games g
                ON g.game_id = m.game_id
            WHERE g.slug = 'code-challenge'
              AND m.game_mode = 'DUEL'
              AND m.match_id > %s
              AND (
                  m.status = 'RUNNING'
                  OR (
                      m.status = 'WAITING'
                      AND m.created_at <= clock_timestamp()
                          - make_interval(secs => %s)
                  )
              )
            ORDER BY m.match_id
            LIMIT %s
            """,
            (
                after_id,
                WAITING_TIMEOUT_SECONDS,
                BATCH_SIZE,
            ),
        )

        return cursor.fetchall()


def cleanup_match(presence, match_id, member_id):
    """경기 하나를 독립 트랜잭션으로 처리한다."""

    with db_cursor(commit=True) as cursor:
        configure_transaction(cursor)

        match = load_match(
            cursor,
            match_id,
            member_id,
            write=True,
        )

        status = match["status"]

        # 다른 요청이 이미 종료한 경기는 처리하지 않는다.
        if status in TERMINAL_STATUSES:
            return []

        if status == "WAITING":
            # 경기 잠금 획득 후 대기실 만료 여부를 재검증.
            cursor.execute(
                """
                SELECT
                    created_at <= clock_timestamp()
                        - make_interval(secs => %s)
                        AS expired
                FROM public.game_matches
                WHERE match_id = %s
                """,
                (
                    WAITING_TIMEOUT_SECONDS,
                    match_id,
                ),
            )

            if not cursor.fetchone()["expired"]:
                return []

            cancel_waiting_match(
                cursor,
                match_id,
                member_id,
            )

        elif status == "RUNNING":
            settled = settle_disconnected_match(
                cursor,
                match_id,
                member_id,
                lambda members: from_thread.run(
                    presence.snapshot,
                    members,
                ),
            )

            if settled["status"] not in TERMINAL_STATUSES:
                return []

        else:
            return []

        players = load_players(cursor, match_id)

        # with 블록이 정상 종료되어 COMMIT된 이후 반환된다.
        return [
            player["member_id"]
            for player in players
        ]


async def sweep_batch(
    presence,
    matchmaking,
    *,
    after_id=0,
    stop=None,
):
    candidates = await run_in_threadpool(
        list_candidates,
        after_id,
    )

    next_id = after_id

    for candidate in candidates:

        if stop is not None and stop.is_set():
            return next_id

        match_id = candidate["match_id"]

        # 실패 경기 때문에 이후 경기 처리가 막히지 않도록 한다.
        next_id = match_id

        try:
            members = await run_in_threadpool(
                cleanup_match,
                presence,
                match_id,
                candidate["host_member_id"],
            )

            if members:
                logger.info(
                    "Coding battle match settled: %s",
                    match_id,
                )

                # COMMIT 성공 이후에만 변경 신호를 전달한다.
                await matchmaking.notify_members(
                    members
                )

        except Exception as exc:
            logger.warning(
                "Battle cleanup failed: match=%s error=%s",
                match_id,
                type(exc).__name__,
            )

    # 마지막 페이지에 도달하면 처음부터 다시 검사한다.
    # 앞쪽의 오래된 경기 때문에 뒤쪽이 굶주리는 것을 방지한다.
    if len(candidates) < BATCH_SIZE:
        return 0

    return next_id


async def run_cleanup_loop(client, stop):
    presence = BattlePresence(client)
    matchmaking = CodingBattleMatchmaking(client)

    after_id = 0
    reservation_cursor = 0

    logger.info("Coding battle cleanup started")

    try:
        while not stop.is_set():

            try:
                after_id = await sweep_batch(
                    presence,
                    matchmaking,
                    after_id=after_id,
                    stop=stop,
                )

            except Exception as exc:
                logger.warning(
                    "Battle cleanup cycle failed: %s",
                    type(exc).__name__,
                )

            if stop.is_set():
                break

            try:
                reservation_cursor = await sweep_reservations(
                    matchmaking,
                    scan_cursor=reservation_cursor,
                    stop=stop,
                )

            except Exception as exc:
                logger.warning(
                    "Battle reservation sweep failed: %s",
                    type(exc).__name__,
                )

            if stop.is_set():
                break

            try:
                await asyncio.wait_for(
                    stop.wait(),
                    timeout=CLEANUP_INTERVAL_SECONDS,
                )

            except TimeoutError:
                pass

    finally:
        logger.info("Coding battle cleanup stopped")
