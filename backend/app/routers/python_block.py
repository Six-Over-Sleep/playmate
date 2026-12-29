"""Code Shuffle(python-block, 게임존) API. 기존 세션 인증을 사용하며, 제출 코드는 실행하지 않고 블록 순서만 판정한다.

모든 응답에 Cache-Control: no-store를 붙여 공용 캐시·브라우저 저장을 막는다(경기 상태·정답 공개 응답 포함).
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.core.auth import get_current_member_id
from app.schemas.python_block import (
    BIGINT_MAX,
    ConfigOut,
    CurrentRunOut,
    DifficultyFilter,
    HintOut,
    ModeFilter,
    RECORDS_LIMIT_DEFAULT,
    RECORDS_LIMIT_MAX,
    RankingsOut,
    RecordsOut,
    ResultOut,
    RunOut,
    RunStartRequest,
    StartOut,
    SubmissionOut,
    SubmissionRequest,
)
from app.services import python_block_records_service as records_service
from app.services import python_block_service as service
from app.services.python_block_service import PythonBlockError

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _no_store(response: Response) -> None:
    response.headers.update(NO_STORE)


router = APIRouter(prefix="/api/gamezone/python-block", tags=["gamezone-python-block"],
                   dependencies=[Depends(_no_store)])


async def _call(fn, *args):
    try:
        return await run_in_threadpool(fn, *args)
    except PythonBlockError as exc:
        return JSONResponse(status_code=exc.status, content={"detail": exc.message, "code": exc.code},
                            headers=NO_STORE)


RunId = Path(gt=0, le=BIGINT_MAX)


class _HintRoute(APIRoute):
    """의존성 인증 및 파라미터 검증 실패도 캐시되지 않게 한다."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                response = await handler(request)
            except HTTPException as exc:
                exc.headers = {**(exc.headers or {}), **NO_STORE}
                raise
            except RequestValidationError:
                return JSONResponse(status_code=422, headers=NO_STORE,
                                    content={"detail": [{"msg": "잘못된 경기 번호 또는 힌트 단계입니다."}]})
            response.headers.update(NO_STORE)
            return response

        return handle


async def get_hint(request: Request, level: Literal["1", "2"], run_id: int = RunId,
                   member_id: int = Depends(get_current_member_id)):
    if len(request.query_params.getlist("level")) != 1:
        raise HTTPException(422, detail=[{"msg": "힌트 단계는 한 번만 지정하세요."}])
    return await _call(service.get_hint, member_id, run_id, int(level))


router.add_api_route("/runs/{run_id}/hints", get_hint, methods=["GET"],
                     response_model=HintOut, route_class_override=_HintRoute)


@router.get("/config", response_model=ConfigOut)
async def get_config(member_id: int = Depends(get_current_member_id)):
    return await _call(service.config, member_id)


@router.post("/runs", response_model=StartOut, status_code=201)
async def start_run(payload: RunStartRequest, response: Response, member_id: int = Depends(get_current_member_id)):
    outcome = await _call(service.start_run, member_id, payload.difficulty, payload.retry_of)
    if isinstance(outcome, JSONResponse):
        return outcome
    created, run = outcome
    if not created:
        response.status_code = 200
    return {"created": created, "run": run}


@router.get("/runs/current", response_model=CurrentRunOut)
async def get_current_run(member_id: int = Depends(get_current_member_id)):
    return await _call(service.current_run, member_id)


@router.get("/runs/{run_id}", response_model=RunOut)
async def get_run(run_id: int = RunId, member_id: int = Depends(get_current_member_id)):
    return await _call(service.get_run, member_id, run_id)


@router.post("/runs/{run_id}/submissions", response_model=SubmissionOut)
async def submit(payload: SubmissionRequest, run_id: int = RunId, member_id: int = Depends(get_current_member_id)):
    return await _call(service.submit, member_id, run_id, str(payload.request_id), list(payload.order))


@router.post("/runs/{run_id}/abandon", response_model=RunOut)
async def abandon(run_id: int = RunId, member_id: int = Depends(get_current_member_id)):
    return await _call(service.abandon, member_id, run_id)


@router.get("/runs/{run_id}/result", response_model=ResultOut)
async def get_result(run_id: int = RunId, member_id: int = Depends(get_current_member_id)):
    return await _call(service.result, member_id, run_id)


@router.get("/me/records", response_model=RecordsOut)
async def get_my_records(
    difficulty: DifficultyFilter = "ALL",
    mode: ModeFilter = "ALL",
    limit: int = Query(default=RECORDS_LIMIT_DEFAULT, ge=1, le=RECORDS_LIMIT_MAX),
    offset: int = Query(default=0, ge=0, le=BIGINT_MAX),
    member_id: int = Depends(get_current_member_id),
):
    return await _call(records_service.records, member_id, difficulty, mode, limit, offset)


@router.get("/rankings", response_model=RankingsOut)
async def get_rankings(difficulty: DifficultyFilter = "ALL", member_id: int = Depends(get_current_member_id)):
    return await _call(records_service.rankings, member_id, difficulty)
