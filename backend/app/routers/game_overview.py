"""Unified dashboard endpoints, authenticated and never cached by a proxy."""
import asyncio
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from fastapi.concurrency import run_in_threadpool

from app.core.auth import get_current_member_id
from app.core import game_overview_live as live
from app.services import game_overview_service as service
from app.services.game_overview_service import Game, Period, Scope, Difficulty


def no_store(response: Response):
    response.headers['Cache-Control'] = 'no-store'


router = APIRouter(prefix='/api/gamezone', tags=['gamezone-overview'], dependencies=[Depends(no_store)])


@router.get('/rankings/overview')
async def overview(period: Period = 'all', scope: Scope = 'all', member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(service.rankings, member_id, period=period, scope=scope)


@router.get('/rankings/overall')
async def overall(
    period: Period = 'week',
    scope: Scope = 'all',
    limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0, le=100000),
    member_id: int = Depends(get_current_member_id),
):
    return await run_in_threadpool(
        service.overall_rankings,
        member_id,
        period,
        scope,
        limit,
        offset,
    )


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


@router.get('/events')
async def events(request: Request, member_id: int = Depends(get_current_member_id)):
    """Authenticated SSE. Periodic session validation; no private payload."""
    if not live.enabled():
        raise HTTPException(503, '실시간 갱신을 사용할 수 없습니다.')
    hub = live.get_hub(request.app)

    async def stream():
        event = hub.add(member_id)
        if event is None:
            yield 'event: unavailable\ndata: {}\n\n'
            return
        try:
            yield 'retry: 5000\n\n'
            last_auth = time.monotonic()
            while True:
                if await request.is_disconnected():
                    return
                if time.monotonic() - last_auth >= 30:
                    try:
                        await run_in_threadpool(get_current_member_id, request)
                    except HTTPException:
                        yield 'event: auth-expired\ndata: {}\n\n'
                        return
                    last_auth = time.monotonic()
                try:
                    await asyncio.wait_for(event.wait(), timeout=10)
                except TimeoutError:
                    yield ': heartbeat\n\n'
                    continue
                event.clear()
                # Limit burst notifications without ever holding a DB connection.
                await asyncio.sleep(0.5)
                event.clear()
                yield 'event: refresh\ndata: {}\n\n'
        finally:
            hub.remove(event)

    return StreamingResponse(stream(), media_type='text/event-stream', headers={
        'Cache-Control': 'no-store, no-transform', 'X-Accel-Buffering': 'no',
    })
