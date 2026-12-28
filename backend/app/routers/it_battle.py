"""IT Battle API; uses the existing authenticated session dependency."""
from typing import Literal
from fastapi import APIRouter, Depends, Path, Query, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from app.core.auth import get_current_member_id
from app.schemas.it_battle import RunStartRequest, SubmissionRequest, AdvanceRequest
from app.services import it_battle_service as service

NO_STORE={"Cache-Control":"no-store","Pragma":"no-cache"}
def no_store(response:Response):
    response.headers.update(NO_STORE)

router=APIRouter(prefix="/api/gamezone/it-quiz",tags=["gamezone-it-battle"],dependencies=[Depends(no_store)])
RunId=Path(gt=0,le=9223372036854775807)

async def call(fn,*args):
    try:
        return await run_in_threadpool(fn,*args)
    except service.BattleError as exc:
        return JSONResponse(status_code=exc.status,content={"detail":exc.message,"code":exc.code},headers=NO_STORE)

@router.get("/config")
async def config(member_id:int=Depends(get_current_member_id)):
    return await call(service.config,member_id)

@router.post("/runs",status_code=201)
async def start(payload:RunStartRequest,response:Response,member_id:int=Depends(get_current_member_id)):
    result=await call(service.start,member_id,payload.difficulty,str(payload.request_id))
    if isinstance(result,dict) and not result["created"]:
        response.status_code=200
    return result

@router.get("/runs/current")
async def current(member_id:int=Depends(get_current_member_id)):
    return await call(service.current,member_id)

@router.get("/runs/{run_id}")
async def get_run(run_id:int=RunId,member_id:int=Depends(get_current_member_id)):
    return await call(service.get_run,member_id,run_id)

@router.post("/runs/{run_id}/submissions")
async def submit(payload:SubmissionRequest,run_id:int=RunId,member_id:int=Depends(get_current_member_id)):
    return await call(service.submit,member_id,run_id,payload.question_id,payload.selected,str(payload.request_id))

@router.post("/runs/{run_id}/next")
async def advance(payload:AdvanceRequest,run_id:int=RunId,member_id:int=Depends(get_current_member_id)):
    return await call(service.advance,member_id,run_id,payload.question_id)

@router.post("/runs/{run_id}/abandon")
async def abandon(run_id:int=RunId,member_id:int=Depends(get_current_member_id)):
    return await call(service.abandon,member_id,run_id)

@router.get("/me/records")
async def records(limit:int=Query(default=20,ge=1,le=100),member_id:int=Depends(get_current_member_id)):
    return await call(service.records,member_id,limit)

@router.get("/rankings")
async def rankings(difficulty:Literal["easy","medium","hard"]=Query(default="medium"),
                   limit:int=Query(default=20,ge=1,le=100),member_id:int=Depends(get_current_member_id)):
    return await call(service.rankings,member_id,difficulty,limit)
