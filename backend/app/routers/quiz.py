"""학습실 API. 기존 Discord 세션 인증을 사용한다."""
from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool
from app.core.auth import get_current_member_id
from app.schemas.quiz import QuizCategoryListResponse
from app.services import quiz_service

router = APIRouter(prefix="/api/quiz", tags=["quiz"])


@router.get("/categories", response_model=QuizCategoryListResponse)
async def list_categories(member_id: int = Depends(get_current_member_id)):
    """활성 카테고리 및 출제 가능한 문제 수 조회."""
    return await run_in_threadpool(quiz_service.list_categories, member_id)


from fastapi import Path
from app.schemas.quiz import QuizStartRequest, QuizSession, QuizSubmitRequest, QuizResult


@router.post('/sessions', response_model=QuizSession, status_code=201)
async def start_session(payload: QuizStartRequest, member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(quiz_service.start_session, member_id, payload.category_code)


@router.get('/sessions/{session_id}', response_model=QuizSession)
async def get_session(session_id: int = Path(gt=0), member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(quiz_service.get_session, member_id, session_id)


@router.post('/sessions/{session_id}/submit', response_model=QuizResult)
async def submit_session(payload: QuizSubmitRequest, session_id: int = Path(gt=0), member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(quiz_service.submit_session, member_id, session_id, payload)


@router.get('/sessions/{session_id}/result', response_model=QuizResult)
async def get_result(session_id: int = Path(gt=0), member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(quiz_service.get_result, member_id, session_id)


# Review, bookmark and statistics endpoints use existing session authentication.
from fastapi import HTTPException, Query
from app.schemas.quiz_review import ReviewStartRequest, ReviewSubmitRequest
from app.services import quiz_review_service as review


@router.get('/wrong-notes')
async def wrong_notes(member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(review.wrong_summary, member_id)


@router.post('/reviews', status_code=201)
async def start_review(payload: ReviewStartRequest, member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(review.start_review, member_id, payload)


@router.get('/reviews/{review_id}')
async def get_review(review_id: int = Path(gt=0), member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(review.get_review, member_id, review_id)


@router.post('/reviews/{review_id}/submit')
async def submit_review(payload: ReviewSubmitRequest, review_id: int = Path(gt=0), member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(review.submit_review, member_id, review_id, payload)


@router.get('/scraps/ids')
async def scrap_ids(member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(review.scrap_ids, member_id)


@router.get('/scraps')
async def list_scraps(category_code: str | None = Query(default=None, min_length=1, max_length=30), page: int = Query(1, ge=1, le=10000), member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(review.list_scraps, member_id, category_code, page)


@router.put('/scraps/{question_id}')
async def add_scrap(question_id: str = Path(min_length=1, max_length=30), member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(review.add_scrap, member_id, question_id)


@router.delete('/scraps/{question_id}')
async def remove_scrap(question_id: str = Path(min_length=1, max_length=30), member_id: int = Depends(get_current_member_id)):
    return await run_in_threadpool(review.remove_scrap, member_id, question_id)


@router.get('/stats')
async def learning_stats(days: int = Query(0, ge=0, le=30), member_id: int = Depends(get_current_member_id)):
    if days not in (0, 7, 30):
        raise HTTPException(422, "조회 기간은 0, 7, 30일 중 하나여야 합니다.")
    return await run_in_threadpool(review.stats, member_id, days)
