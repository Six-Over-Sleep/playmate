"""Redis 예약과 PostgreSQL 경기 상태 복구."""

import logging

from uuid import UUID

from anyio import from_thread
from fastapi.concurrency import run_in_threadpool

from app.core.db_connect import db_cursor

from app.repositories.coding_battle_disconnect_repository import (
    configure_transaction,
)


logger = logging.getLogger(__name__)

RESERVATION_TIMEOUT_MS = 120000
RESERVATION_SCAN_COUNT = 20

ACTIVE_STATUSES = {"WAITING", "RUNNING"}
TERMINAL_STATUSES = {"FINISHED", "CANCELLED"}


def find_reserved_match(cursor, reservation_id):
    cursor.execute(
        """
        SELECT
            m.match_id,
            m.status,
            ARRAY(
                SELECT p.member_id
                FROM public.game_match_players p
                WHERE p.match_id = m.match_id
                ORDER BY p.member_id
            ) AS member_ids
        FROM public.game_matches m
        JOIN public.games g
            ON g.game_id = m.game_id
        WHERE g.slug = 'code-challenge'
          AND m.game_mode = 'DUEL'
          AND m.rules_snapshot
              ->>'matchmaking_reservation_id' = %s
        LIMIT 2
        """,
        (reservation_id,),
    )

    rows = cursor.fetchall()

    if len(rows) > 1:
        raise RuntimeError("Duplicate reservation matches")

    return rows[0] if rows else None


def reconcile_reservation(service, reservation_id):
    identifier = str(UUID(reservation_id))

    with db_cursor(commit=True) as cursor:
        configure_transaction(cursor)

        # 기존 경기 생성 함수와 동일한 예약 잠금.
        cursor.execute(
            """
            SELECT pg_advisory_xact_lock(
                hashtextextended(%s, 0)
            )
            """,
            ("playmate:battle:" + identifier,),
        )

        reservation = from_thread.run(
            service.get_reservation,
            identifier,
        )

        if reservation is None:
            return {"state": "not_found"}

        match = find_reserved_match(
            cursor,
            identifier,
        )

        if match is not None:
            expected_members = sorted(
                int(player["member_id"])
                for player in reservation["players"]
            )

            if list(match["member_ids"]) != expected_members:
                raise RuntimeError(
                    "Reservation participant mismatch"
                )

            if match["status"] in ACTIVE_STATUSES:
                if reservation["state"] == "reserved":
                    confirmation = from_thread.run(
                        service.confirm,
                        identifier,
                        match["match_id"],
                    )

                    if confirmation["state"] == "matched":
                        return {
                            "state": "recovered",
                            "match_id": str(match["match_id"]),
                        }

                    if confirmation["state"] == "conflict":
                        # DB 경기는 유효하다. 손상된 Redis 연결만 정리.
                        return from_thread.run(
                            service.retire_reservation,
                            identifier,
                        )

                    return confirmation

                if reservation["state"] == "matched":
                    if reservation.get("match_id") != str(
                        match["match_id"]
                    ):
                        raise RuntimeError(
                            "Reservation match ID mismatch"
                        )

                    return {"state": "active"}

                raise RuntimeError(
                    "Invalid active reservation state"
                )

            if match["status"] in TERMINAL_STATUSES:
                return from_thread.run(
                    service.retire_reservation,
                    identifier,
                )

            raise RuntimeError("Unknown match status")

        # DB에 경기가 없다는 사실이 확인된 경우만 만료 검사.
        seconds, microseconds = from_thread.run(
            service.client.time,
        )

        now_ms = (
            seconds * 1000
            + microseconds // 1000
        )

        created_at = reservation.get("created_at")

        if type(created_at) is not int:
            raise RuntimeError("Invalid reservation timestamp")

        if now_ms - created_at < RESERVATION_TIMEOUT_MS:
            return {"state": "pending"}

        return from_thread.run(
            service.retire_reservation,
            identifier,
        )


async def sweep_reservations(
    service,
    *,
    scan_cursor=0,
    stop=None,
):
    next_cursor, identifiers = (
        await service.scan_reservations(
            cursor=scan_cursor,
            count=RESERVATION_SCAN_COUNT,
        )
    )

    for identifier in identifiers:
        if stop is not None and stop.is_set():
            break

        try:
            result = await run_in_threadpool(
                reconcile_reservation,
                service,
                identifier,
            )

            if result["state"] == "retired":
                await service.notify_members([
                    player["member_id"]
                    for player in result.get("players", [])
                ])

        except Exception as exc:
            # 저장 여부를 확인하지 못하면 예약을 보존한다.
            logger.warning(
                "Battle reservation recovery failed: %s",
                type(exc).__name__,
            )

    return next_cursor
