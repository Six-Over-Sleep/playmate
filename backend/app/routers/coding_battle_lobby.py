import logging

import psycopg2

from fastapi import APIRouter, Depends, HTTPException, Path
from fastapi.concurrency import run_in_threadpool

from pydantic import BaseModel, ConfigDict, StrictBool
from redis.exceptions import RedisError

from app.core.auth import get_current_member_id
from app.services.coding_battle_presence import BattlePresence

from app.routers.coding_battle import (
    get_service,
    verify_origin,
)

from app.repositories import (
    coding_battle_lobby_repository as lobby,
    coding_battle_result_repository as result,
)


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/coding-battle/matches",
    tags=["coding-battle-lobby"],
)


class ReadyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    runtime_ready: StrictBool


async def execute_lobby(
    operation,
    match_id,
    member_id,
    service,
    *,
    notify=False,
):
    try:
        result = await run_in_threadpool(
            operation,
            match_id,
            member_id,
        )

    except lobby.LobbyNotFound as exc:
        raise HTTPException(
            404, detail="MATCH_NOT_FOUND"
        ) from exc

    except lobby.LobbyConflict as exc:
        raise HTTPException(
            409, detail="MATCH_STATE_CONFLICT"
        ) from exc

    except (RuntimeError, psycopg2.Error, ValueError, KeyError) as exc:
        logger.warning(
            "Battle lobby failure: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            503, detail="BATTLE_UNAVAILABLE"
        ) from exc

    if notify:
        # DB 커밋 이후에만 참가자에게 변경 신호를 전달한다.
        try:
            await service.notify_members([
                player["member_id"]
                for player in result["players"]
            ])

        except RedisError:
            logger.warning("Lobby notification failed")

    return result


@router.get("/{match_id}")
async def get_match(
    match_id: int = Path(gt=0, le=2**63 - 1),
    member_id: int = Depends(get_current_member_id),
    service=Depends(get_service),
):
    snapshot = await execute_lobby(
        lobby.read_lobby,
        match_id,
        member_id,
        service,
    )

    if snapshot["state"] in {"finished", "cancelled"}:
        return snapshot

    players = snapshot["players"]
    member_ids = [int(p["member_id"]) for p in players]

    try:
        states = await BattlePresence(
            service.client
        ).snapshot(member_ids)

    except RedisError:
        # 접속 정보를 확인할 수 없어도 DB 경기 상태는 반환한다.
        states = {}

    return {
        **snapshot,
        "players": [
            {
                **player,
                "connection_state": states.get(
                    int(player["member_id"]), {}
                ).get("state", "unknown"),
                "reconnect_until_ms": states.get(
                    int(player["member_id"]), {}
                ).get("grace_until_ms"),
            }
            for player in players
        ],
    }


@router.post(
    "/{match_id}/ready",
    dependencies=[Depends(verify_origin)],
)
async def ready(
    payload: ReadyRequest,
    match_id: int = Path(gt=0, le=2**63 - 1),
    member_id: int = Depends(get_current_member_id),
    service=Depends(get_service),
):
    if not payload.runtime_ready:
        raise HTTPException(
            409,
            detail="PYTHON_RUNTIME_NOT_READY",
        )

    return await execute_lobby(
        lobby.ready_lobby,
        match_id,
        member_id,
        service,
        notify=True,
    )


@router.post(
    "/{match_id}/cancel",
    dependencies=[Depends(verify_origin)],
)
async def cancel(
    match_id: int = Path(gt=0, le=2**63 - 1),
    member_id: int = Depends(get_current_member_id),
    service=Depends(get_service),
):
    return await execute_lobby(
        lobby.cancel_lobby,
        match_id,
        member_id,
        service,
        notify=True,
    )


@router.post(
    "/{match_id}/forfeit",
    dependencies=[Depends(verify_origin)],
)
async def forfeit(
    match_id: int = Path(gt=0, le=2**63 - 1),
    member_id: int = Depends(get_current_member_id),
    service=Depends(get_service),
):
    return await execute_lobby(
        result.forfeit,
        match_id,
        member_id,
        service,
        notify=True,
    )
