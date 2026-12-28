"""Redis 매칭 예약과 PostgreSQL 경기 생성 연결."""

from uuid import UUID, uuid4

from anyio import from_thread
from fastapi.concurrency import run_in_threadpool

from app.core.db_connect import db_cursor

from app.repositories.coding_battle_match_repository import (
    MatchCreationRejected,
    create_reserved_match,
    find_active_match,
)


def public_queue_state(state: dict) -> dict:
    """클라이언트에 허용된 상태 정보만 반환한다."""
    fields = (
        "state",
        "ticket_id",
        "difficulty",
        "queued_at",
        "expires_at",
        "match_id",
    )

    return {
        key: state[key]
        for key in fields
        if key in state
    }


def _persist_reservation(service, reservation_id: str) -> dict:
    identifier = str(UUID(reservation_id))

    with db_cursor(commit=True) as cursor:
        cursor.execute(
            "SET LOCAL lock_timeout = '3s'"
        )

        cursor.execute(
            "SET LOCAL statement_timeout = '10s'"
        )

        # 동일 예약의 DB 저장과 해제를 직렬화한다.
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            ("playmate:battle:" + identifier,),
        )

        reservation = from_thread.run(
            service.get_reservation,
            identifier,
        )

        if reservation is None:
            return {"state": "not_found"}

        if reservation["state"] != "reserved":
            return reservation

        try:
            return create_reserved_match(
                cursor,
                reservation,
            )

        except MatchCreationRejected:
            # DB 쓰기 이전에 거절된 예약만 해제한다.
            return from_thread.run(
                service.release,
                identifier,
            )

        except LookupError as exc:
            # KeyError 등 예상하지 못한 오류는 해제하지 않는다.
            if type(exc) is not LookupError:
                raise

            return from_thread.run(
                service.release,
                identifier,
            )


async def resolve_reservation(
    service,
    reservation_id: str,
) -> dict:
    result = await run_in_threadpool(
        _persist_reservation,
        service,
        reservation_id,
    )

    if result["state"] != "matched":
        return result

    # DB 커밋 성공 이후에만 Redis를 확정한다.
    confirmation = await service.confirm(
        reservation_id,
        int(result["match_id"]),
    )

    if confirmation["state"] == "conflict":
        raise RuntimeError(
            "Redis confirmation conflict"
        )

    # Redis 데이터가 유실되어도 DB 경기는 유효하다.
    return result


async def get_queue_state(
    service,
    member_id: int,
) -> dict:
    active = await run_in_threadpool(
        find_active_match,
        member_id,
    )

    if active:
        return active

    current = await service.status(member_id)

    if current["state"] == "matched":
        return {"state": "idle"}

    return public_queue_state(current)


async def advance_queue(
    service,
    member_id: int,
    difficulty: str | None = None,
) -> dict:
    current = await service.status(member_id)

    # 이전 요청이 중단된 예약도 같은 ID로 복구한다.
    if current["state"] == "reserved":
        result = await resolve_reservation(
            service,
            current["reservation_id"],
        )

        if result["state"] == "released":
            return {"state": "rejected"}

        return await get_queue_state(
            service,
            member_id,
        )

    active = await run_in_threadpool(
        find_active_match,
        member_id,
    )

    if active:
        return active

    if current["state"] == "matched":
        await service.clear_match(
            member_id,
            int(current["match_id"]),
        )

    if difficulty is not None:
        current = await service.join(
            member_id,
            difficulty,
        )
    else:
        current = await service.status(member_id)

    if current["state"] != "waiting":
        return public_queue_state(current)

    reservation = await service.reserve(
        current["difficulty"],
        str(uuid4()),
    )

    if reservation["state"] == "reserved":
        result = await resolve_reservation(
            service,
            reservation["reservation_id"],
        )

        own_reservation = any(
            player["member_id"] == str(member_id)
            for player in reservation["players"]
        )

        if own_reservation and result["state"] == "released":
            return {"state": "rejected"}

    return await get_queue_state(
        service,
        member_id,
    )


async def cancel_queue(
    service,
    member_id: int,
    ticket_id: str,
) -> dict:
    active = await run_in_threadpool(
        find_active_match,
        member_id,
    )

    if active:
        return active

    result = await service.cancel(
        member_id,
        ticket_id,
    )

    return public_queue_state(result)
