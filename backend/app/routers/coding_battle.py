import logging
import os

from typing import Literal
from uuid import UUID

import psycopg2

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    Response,
)

from pydantic import BaseModel, ConfigDict
from redis.exceptions import RedisError

from app.core.auth import get_current_member_id

from app.services.coding_battle_matchmaking import (
    CodingBattleMatchmaking,
)

from app.services import (
    coding_battle_queue_service as queue,
)


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/coding-battle",
    tags=["coding-battle"],
)


class QueueJoinRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    difficulty: Literal["easy", "normal", "hard"]


def verify_origin(request: Request):
    allowed = {
        value.strip()
        for value in os.getenv(
            "FRONTEND_ORIGINS",
            "",
        ).split(",")
        if value.strip()
    }

    origin = request.headers.get("origin")

    if (
        not origin
        or origin in {"null", "*"}
        or origin not in allowed
    ):
        raise HTTPException(
            403,
            detail="ORIGIN_NOT_ALLOWED",
        )


def get_service(
    request: Request,
    response: Response,
):
    response.headers["Cache-Control"] = "no-store"

    client = getattr(
        request.app.state,
        "battle_redis",
        None,
    )

    if client is None:
        raise HTTPException(
            503,
            detail="BATTLE_UNAVAILABLE",
        )

    return CodingBattleMatchmaking(client)


async def execute(operation):
    try:
        result = await operation

    except (
        RedisError,
        psycopg2.Error,
        RuntimeError,
    ) as exc:
        # 내부 DB 주소와 비밀번호 및 스냅샷을 노출하지 않는다.
        logger.warning(
            "Coding battle queue failure: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            503,
            detail="BATTLE_TEMPORARILY_UNAVAILABLE",
        ) from exc

    state = result["state"]

    if state in {"conflict", "ticket_mismatch"}:
        raise HTTPException(
            409,
            detail="BATTLE_STATE_CONFLICT",
        )

    if state == "queue_full":
        raise HTTPException(
            429,
            detail="BATTLE_QUEUE_FULL",
        )

    return result


@router.post(
    "/queue",
    dependencies=[Depends(verify_origin)],
)
async def join_queue(
    payload: QueueJoinRequest,
    member_id: int = Depends(get_current_member_id),
    service=Depends(get_service),
):
    return await execute(
        queue.advance_queue(
            service,
            member_id,
            payload.difficulty,
        )
    )


@router.get("/queue")
async def queue_status(
    member_id: int = Depends(get_current_member_id),
    service=Depends(get_service),
):
    return await execute(
        queue.get_queue_state(
            service,
            member_id,
        )
    )


@router.post(
    "/queue/reconcile",
    dependencies=[Depends(verify_origin)],
)
async def reconcile_queue(
    member_id: int = Depends(get_current_member_id),
    service=Depends(get_service),
):
    return await execute(
        queue.advance_queue(
            service,
            member_id,
        )
    )


@router.delete(
    "/queue/{ticket_id}",
    dependencies=[Depends(verify_origin)],
)
async def cancel_queue(
    ticket_id: UUID,
    member_id: int = Depends(get_current_member_id),
    service=Depends(get_service),
):
    return await execute(
        queue.cancel_queue(
            service,
            member_id,
            str(ticket_id),
        )
    )
