"""LINUX QUEST(게임존) API. 기존 Discord 세션 인증을 사용하며, 모든 명령은 서버의 가상 셸 엔진에서만 실행된다."""
from fastapi import APIRouter, Depends, Path, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from app.core.auth import get_current_member_id
from app.schemas.linux_quest import ActionRequest, CommandRequest, Difficulty, PracticeRequest, RunStartRequest
from app.services import linux_quest_service as service
from app.services.linux_quest_service import LinuxQuestError

router = APIRouter(prefix="/api/gamezone/linux-quest", tags=["gamezone-linux-quest"])


async def _call(fn, *args):
    try:
        return await run_in_threadpool(fn, *args)
    except LinuxQuestError as exc:
        return JSONResponse(status_code=exc.status, content={"detail": exc.message, "code": exc.code})


RunId = Path(gt=0, le=9_223_372_036_854_775_807)


@router.get("/catalog")
async def get_catalog(member_id: int = Depends(get_current_member_id)):
    return await _call(service.catalog)


@router.get("/stages/{stage_id}")
async def get_stage(stage_id: str = Path(pattern=r"^(easy|normal|hard)-[0-9]{2}$"),
                    member_id: int = Depends(get_current_member_id)):
    return await _call(service.stage_detail, stage_id)


@router.get("/progress")
async def get_progress(member_id: int = Depends(get_current_member_id)):
    return await _call(service.progress, member_id)


@router.get("/rankings")
async def get_rankings(difficulty: Difficulty = Query(...), member_id: int = Depends(get_current_member_id)):
    return await _call(service.rankings, member_id, difficulty)


@router.post("/runs", status_code=201)
async def start_run(payload: RunStartRequest, member_id: int = Depends(get_current_member_id)):
    return await _call(service.start_run, member_id, payload.mode, payload.difficulty, payload.stage_id)


@router.get("/runs/{run_id}")
async def get_run(run_id: int = RunId, member_id: int = Depends(get_current_member_id)):
    return await _call(service.get_run, member_id, run_id)


@router.post("/runs/{run_id}/commands")
async def run_command(payload: CommandRequest, run_id: int = RunId, member_id: int = Depends(get_current_member_id)):
    return await _call(service.act, member_id, run_id, "command", payload.command, str(payload.request_id))


@router.post("/runs/{run_id}/hints")
async def use_hint(payload: ActionRequest, run_id: int = RunId, member_id: int = Depends(get_current_member_id)):
    return await _call(service.act, member_id, run_id, "hint", None, str(payload.request_id))


@router.post("/runs/{run_id}/reset")
async def reset_stage(payload: ActionRequest, run_id: int = RunId, member_id: int = Depends(get_current_member_id)):
    return await _call(service.act, member_id, run_id, "reset", None, str(payload.request_id))


@router.post("/runs/{run_id}/skip")
async def skip_stage(payload: ActionRequest, run_id: int = RunId, member_id: int = Depends(get_current_member_id)):
    return await _call(service.act, member_id, run_id, "skip", None, str(payload.request_id))


@router.post("/runs/{run_id}/finish")
async def finish_run(run_id: int = RunId, member_id: int = Depends(get_current_member_id)):
    return await _call(service.finish, member_id, run_id)


@router.get("/runs/{run_id}/result")
async def get_result(run_id: int = RunId, member_id: int = Depends(get_current_member_id)):
    return await _call(service.run_result, member_id, run_id)


@router.post("/practice/execute")
async def practice_execute(payload: PracticeRequest, member_id: int = Depends(get_current_member_id)):
    return await _call(service.practice_execute, member_id, payload.mode, payload.difficulty, payload.stage_id,
                       [item.as_entry() for item in payload.history],
                       payload.entry.as_entry() if payload.entry else None)
