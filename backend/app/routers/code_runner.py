"""CODE RUNNER(게임존 파이썬 미로 탈출, 이슈 #292) API. 기존 Discord 세션 인증을 사용한다.

한 판에 호출은 진행 현황 1번, 클리어 1번뿐이다. 플레이 중 이동·오답 판정은 프론트가 문제은행으로 처리한다.
"""
from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool

from app.core.auth import get_current_member_id
from app.schemas.code_runner import ClearRequest
from app.services import code_runner_service as service

router = APIRouter(prefix="/api/gamezone/code-runner", tags=["gamezone-code-runner"])


@router.get("/progress")
async def get_progress(member_id: int = Depends(get_current_member_id)):
    """난이도별 최초 클리어 XP와 클리어 여부."""
    return await run_in_threadpool(service.progress, member_id)


@router.post("/clear")
async def post_clear(payload: ClearRequest, member_id: int = Depends(get_current_member_id)):
    """서버 재채점 후 난이도 최초 클리어 시 1회 XP 지급. 갱신된 XP·레벨을 함께 돌려준다."""
    answers = [(a.problem_id, a.answer) for a in payload.answers]
    return await run_in_threadpool(service.clear, member_id, payload.difficulty, answers)
