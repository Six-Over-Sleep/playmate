"""Unified dashboard endpoints, authenticated and never cached by a proxy."""
from fastapi import APIRouter, Depends, Query, Response
from fastapi.concurrency import run_in_threadpool

from app.core.auth import get_current_member_id
from app.services import game_overview_service as service
from app.services.game_overview_service import Game, Period, Scope, Difficulty


def no_store(response: Response):
    response.headers['Cache-Control'] = 'no-store'


router = APIRouter(prefix='/api/gamezone', tags=['gamezone-overview'], dependencies=[Depends(no_store)])


@router.get('/rankings/overview')
async def overview(period: Period = 'all', scope: Scope = 'all', member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(service.rankings, member_id, period=period, scope=scope)


@router.get('/rankings/{game}')
async def ranking(game: Game, difficulty: Difficulty | None = None, period: Period = 'all', scope: Scope = 'all',
                  limit: int = Query(20, ge=1, le=50), offset: int = Query(0, ge=0, le=100000),
                  member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(service.rankings, member_id, game, difficulty, period, scope, limit, offset)


@router.get('/me/stats')
@router.get('/me/summary')
async def stats(member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(service.stats, member_id)


@router.get('/me/records')
async def records(game: Game | None = None, limit: int = Query(20, ge=1, le=50),
                  offset: int = Query(0, ge=0, le=100000), member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(service.records, member_id, game, limit, offset)
