"""Authenticated, feature-gated solo records API."""
import logging
from typing import Literal

import psycopg2
from fastapi import APIRouter, Depends, HTTPException, Path, Response
from fastapi.concurrency import run_in_threadpool

from app.core.auth import get_current_member_id
from app.repositories.solo_record_repository import SoloRecordError
from app.schemas.solo_records import MazeFinish, MazeStart, TypingFinish, TypingStart
from app.services import solo_record_service as service

logger = logging.getLogger(__name__)
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def no_store(response: Response):
    response.headers.update(NO_STORE)


router = APIRouter(prefix="/api/gamezone/solo-records", tags=["gamezone-solo-records"],
                   dependencies=[Depends(no_store)])
RunId = Path(gt=0, le=2**63 - 1)


async def call(operation, *args):
    try:
        return await run_in_threadpool(operation, *args)
    except SoloRecordError as exc:
        raise HTTPException(exc.status, detail=exc.code, headers=NO_STORE) from exc
    except (psycopg2.Error, RuntimeError) as exc:
        logger.warning("Solo record unavailable (%s)", type(exc).__name__)
        raise HTTPException(503, detail="SOLO_RECORDS_UNAVAILABLE", headers=NO_STORE) from exc


@router.post("/typing/runs")
async def start_typing(payload: TypingStart, member_id: int = Depends(get_current_member_id)):
    return await call(service.start_typing, member_id, payload.request_id, payload.difficulty,
                      payload.problem_id, payload.version)


@router.post("/typing/runs/{match_id}/finish")
async def finish_typing(payload: TypingFinish, match_id: int = RunId,
                        member_id: int = Depends(get_current_member_id)):
    return await call(service.finish_typing, member_id, match_id, payload.request_id, payload.code, payload.pasted)


@router.post("/maze/runs")
async def start_maze(payload: MazeStart, member_id: int = Depends(get_current_member_id)):
    return await call(service.start_maze, member_id, payload.request_id, payload.difficulty)


@router.post("/maze/runs/{match_id}/finish")
async def finish_maze(payload: MazeFinish, match_id: int = RunId,
                      member_id: int = Depends(get_current_member_id)):
    return await call(service.finish_maze, member_id, match_id, payload.request_id,
                      [(event.problem_id, event.answer) for event in payload.events])


@router.post("/{game}/runs/{match_id}/cancel")
async def cancel(game: Literal["typing", "maze"], match_id: int = RunId,
                 member_id: int = Depends(get_current_member_id)):
    return await call(service.cancel, "typing-race" if game == "typing" else "maze", member_id, match_id)
