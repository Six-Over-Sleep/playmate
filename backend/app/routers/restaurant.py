"""PLAYMATE 교육장 주변 맛집 API 라우터 (Issue #228).

조회 3개(목록·음식 종류·상세), 후기 4개(목록·작성·수정·삭제), 스크랩 3개(등록·취소·마이페이지 목록) 총 10개.
모든 API는 로그인이 필요하다 (docs/RESTAURANT_API_GUIDE.md 공통 규칙). DB 처리는 restaurant_service에서 담당한다.

정적 경로(/categories, /scraps)는 /{restaurant_id}보다 먼저 선언해 동적 경로로 해석되지 않게 한다.
"""

from fastapi import APIRouter, Depends, Path, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.core.auth import get_current_member_id
from app.schemas.restaurant import (
    LIST_PAGE_SIZE_DEFAULT,
    PAGE_SIZE_MAX,
    REVIEW_PAGE_SIZE_DEFAULT,
    SCRAP_PAGE_SIZE_DEFAULT,
    MyRestaurantScrapListResponse,
    PageQuery,
    RestaurantCategoryCode,
    RestaurantCategoryListResponse,
    RestaurantDetail,
    RestaurantListQuery,
    RestaurantListResponse,
    RestaurantScrapResponse,
    RestaurantSort,
    ReviewCreateRequest,
    ReviewDeleteResponse,
    ReviewListResponse,
    ReviewMutationResponse,
    ReviewUpdateRequest,
)
from app.services import restaurant_service

router = APIRouter(
    prefix="/api/restaurants",
    tags=["restaurants"],
)


def _query_validation_error(error: ValidationError) -> RequestValidationError:
    """Schema 검증 실패를 다른 입력 오류와 같은 FastAPI 422 형식(loc 앞에 "query")으로 바꾼다."""
    return RequestValidationError([
        {**detail, "loc": ("query", *detail["loc"])}
        for detail in error.errors(include_url=False, include_context=False)
    ])


def list_query(
    q: str | None = Query(default=None, description="가게명 부분 검색(대소문자 무시). 앞뒤 공백 제거 후 50자 이하"),
    category: RestaurantCategoryCode | None = Query(default=None),
    sort: RestaurantSort = Query(default="distance"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=LIST_PAGE_SIZE_DEFAULT, ge=1, le=PAGE_SIZE_MAX),
) -> RestaurantListQuery:
    """Query 값을 계약 Schema(RestaurantListQuery)로 한 번 더 검증한다 (검색어 공백 제거·50자 제한).

    Schema 검증 실패는 다른 입력 오류와 같은 FastAPI 422 형식으로 돌려준다.
    """
    try:
        return RestaurantListQuery(q=q, category=category, sort=sort, page=page, page_size=page_size)
    except ValidationError as error:
        raise _query_validation_error(error) from None


def review_page_query(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=REVIEW_PAGE_SIZE_DEFAULT, ge=1, le=PAGE_SIZE_MAX),
) -> PageQuery:
    """후기 목록 page / page_size (기본 10, 1~50)."""
    try:
        return PageQuery(page=page, page_size=page_size)
    except ValidationError as error:
        raise _query_validation_error(error) from None


# GET /api/restaurants : 공개 음식점 목록 (홈 미리보기 겸용: ?sort=distance&page=1&page_size=4)
@router.get(
    "",
    response_model=RestaurantListResponse,
)
async def list_restaurants(
    member_id: int = Depends(get_current_member_id),     # 인증을 먼저 확인한다 (미로그인은 입력 오류보다 401 우선)
    query: RestaurantListQuery = Depends(list_query),
):
    """공개 음식점을 검색·카테고리 필터·정렬해 한 페이지 반환한다. 결과가 없으면 빈 목록이다."""

    return await run_in_threadpool(restaurant_service.list_restaurants, member_id, query)


# GET /api/restaurants/categories : 음식 종류 8종 (display_order 순서)
# /{restaurant_id}보다 먼저 선언해야 'categories'가 음식점 ID로 해석되지 않는다.
@router.get(
    "/categories",
    response_model=RestaurantCategoryListResponse,
)
async def list_categories(
    member_id: int = Depends(get_current_member_id),
):
    """필터 칩에 쓰는 음식 종류 목록을 반환한다."""

    return await run_in_threadpool(restaurant_service.list_categories)


def scrap_page_query(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=SCRAP_PAGE_SIZE_DEFAULT, ge=1, le=PAGE_SIZE_MAX),
) -> PageQuery:
    """마이페이지 스크랩 page / page_size (기본 10, 1~50)."""
    try:
        return PageQuery(page=page, page_size=page_size)
    except ValidationError as error:
        raise _query_validation_error(error) from None


# GET /api/restaurants/scraps : 마이페이지 내 맛집 스크랩 (스크랩 최신순)
# /{restaurant_id}보다 먼저 선언해야 'scraps'가 음식점 ID로 해석되지 않는다.
@router.get(
    "/scraps",
    response_model=MyRestaurantScrapListResponse,
)
async def list_my_scraps(
    member_id: int = Depends(get_current_member_id),
    query: PageQuery = Depends(scrap_page_query),
):
    """현재 회원의 맛집 스크랩만 반환한다. 볼 수 없게 된 음식점은 is_available=false로 남는다."""

    return await run_in_threadpool(restaurant_service.list_my_scraps, member_id, query)


# GET /api/restaurants/{restaurant_id} : 공개 음식점 상세 (없음·비공개·폐업·미확인은 404)
@router.get(
    "/{restaurant_id}",
    response_model=RestaurantDetail,
)
async def get_restaurant(
    restaurant_id: int,
    member_id: int = Depends(get_current_member_id),
):
    """음식점 한 건과 내 후기·스크랩 여부를 반환한다."""

    return await run_in_threadpool(restaurant_service.get_restaurant, restaurant_id, member_id)


# -- 후기 ----------------------------------------------------------------------------------------------------------
# 모든 후기 API는 공개 음식점(VISIBLE + LICENSE_ACTIVE)에만 동작한다. 그 밖에는 본인 후기여도 404다.
# 작성자는 항상 세션 회원(member_id)이며 요청 본문의 작성자 값은 받지 않는다 (정의되지 않은 필드는 422).


# GET /api/restaurants/{restaurant_id}/reviews : 후기 목록 (최신순) + 평균·개수
@router.get(
    "/{restaurant_id}/reviews",
    response_model=ReviewListResponse,
)
async def list_reviews(
    restaurant_id: int,
    member_id: int = Depends(get_current_member_id),
    query: PageQuery = Depends(review_page_query),
):
    """후기를 created_at DESC, review_id DESC 순으로 한 페이지 반환한다."""

    return await run_in_threadpool(restaurant_service.list_reviews, restaurant_id, member_id, query)


# POST /api/restaurants/{restaurant_id}/reviews : 후기 작성 (회원당 음식점별 1개, 중복 409)
@router.post(
    "/{restaurant_id}/reviews",
    response_model=ReviewMutationResponse,
    status_code=201,
)
async def create_review(
    restaurant_id: int,
    payload: ReviewCreateRequest,
    member_id: int = Depends(get_current_member_id),
):
    """후기를 저장하고 갱신된 평균·개수와 함께 반환한다."""

    return await run_in_threadpool(restaurant_service.create_review, restaurant_id, member_id, payload)


# PATCH /api/restaurants/{restaurant_id}/reviews/{review_id} : 후기 수정 (보낸 필드만, 작성자만)
@router.patch(
    "/{restaurant_id}/reviews/{review_id}",
    response_model=ReviewMutationResponse,
)
async def update_review(
    restaurant_id: int,
    payload: ReviewUpdateRequest,
    review_id: int = Path(),
    member_id: int = Depends(get_current_member_id),
):
    """별점·본문 중 보낸 필드만 바꾸고 갱신된 평균·개수와 함께 반환한다."""

    return await run_in_threadpool(
        restaurant_service.update_review, restaurant_id, review_id, member_id, payload
    )


# DELETE /api/restaurants/{restaurant_id}/reviews/{review_id} : 후기 삭제 (물리 삭제, 작성자만)
@router.delete(
    "/{restaurant_id}/reviews/{review_id}",
    response_model=ReviewDeleteResponse,
)
async def delete_review(
    restaurant_id: int,
    review_id: int = Path(),
    member_id: int = Depends(get_current_member_id),
):
    """후기를 지우고 갱신된 평균·개수를 반환한다 (마지막 후기면 rating_avg=null, review_count=0)."""

    return await run_in_threadpool(restaurant_service.delete_review, restaurant_id, review_id, member_id)


# -- 스크랩 --------------------------------------------------------------------------------------------------------
# PUT /api/restaurants/{restaurant_id}/scrap : 스크랩 등록 (멱등, 공개 음식점만)
@router.put(
    "/{restaurant_id}/scrap",
    response_model=RestaurantScrapResponse,
)
async def scrap_restaurant(
    restaurant_id: int,
    member_id: int = Depends(get_current_member_id),
):
    """이미 스크랩한 음식점도 200이다 (토글 아님)."""

    return await run_in_threadpool(restaurant_service.scrap_restaurant, restaurant_id, member_id)


# DELETE /api/restaurants/{restaurant_id}/scrap : 스크랩 취소 (멱등, 비공개·폐업 음식점도 가능)
@router.delete(
    "/{restaurant_id}/scrap",
    response_model=RestaurantScrapResponse,
)
async def unscrap_restaurant(
    restaurant_id: int,
    member_id: int = Depends(get_current_member_id),
):
    """스크랩하지 않은 음식점도 200이다. 음식점 자체가 없으면 404."""

    return await run_in_threadpool(restaurant_service.unscrap_restaurant, restaurant_id, member_id)
