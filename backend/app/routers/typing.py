from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool

from app.core.auth import get_current_member_id
from app.schemas.typing import CompleteRequest
from app.services import typing_service as service

router = APIRouter(prefix="/api/gamezone/typing", tags=["gamezone-typing"])


@router.get("/progress")
async def progress(member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(service.progress, member_id)


@router.post("/complete")
async def complete(payload: CompleteRequest, member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(service.complete, member_id, **payload.model_dump())
