"""코딩 배틀 결과 및 개인 전적 API."""

import logging

import psycopg2

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Path,
    Query,
)

from fastapi.concurrency import run_in_threadpool

from app.core.auth import get_current_member_id

from app.routers.coding_battle import get_service

from app.repositories import (
    coding_battle_history_repository as history,
)

from app.repositories.coding_battle_lobby_repository import (
    LobbyNotFound,
    LobbyConflict,
)


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/coding-battle",
    tags=["coding-battle-result"],
    dependencies=[Depends(get_service)],
)


async def execute(operation, *args):
    try:
        return await run_in_threadpool(
            operation, *args
        )

    except LobbyNotFound as exc:
        raise HTTPException(
            404,
            detail="MATCH_NOT_FOUND",
        ) from exc

    except LobbyConflict as exc:
        raise HTTPException(
            409,
            detail="RESULT_NOT_READY",
        ) from exc

    except (
        psycopg2.Error,
        RuntimeError,
        ValueError,
        KeyError,
    ) as exc:
        logger.warning(
            "Coding battle result failure: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            503,
            detail="BATTLE_UNAVAILABLE",
        ) from exc


@router.get("/matches/{match_id}/result")
async def match_result(
    match_id: int = Path(gt=0, le=2**63 - 1),
    member_id: int = Depends(get_current_member_id),
):
    return await execute(
        history.read_result,
        match_id,
        member_id,
    )


@router.get("/stats")
async def personal_stats(
    limit: int = Query(default=20, ge=1, le=50),
    member_id: int = Depends(get_current_member_id),
):
    return await execute(
        history.read_stats,
        member_id,
        limit,
    )
