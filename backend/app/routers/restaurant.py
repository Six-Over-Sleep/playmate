"""PLAYMATE 교육장 주변 맛집 조회 API 라우터 (Issue #228).

이번 단계는 목록·음식 종류·상세 조회 3개만 제공한다. 후기·스크랩 API는 다음 단계에서 같은 prefix 아래에 추가한다.
모든 API는 로그인이 필요하다 (docs/RESTAURANT_API_GUIDE.md 공통 규칙). DB 처리는 restaurant_service에서 담당한다.

정적 경로(/categories, 이후 /scraps)는 /{restaurant_id}보다 먼저 선언해 동적 경로로 해석되지 않게 한다.
"""

from fastapi import APIRouter, Depends, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app.core.auth import get_current_member_id
from app.schemas.restaurant import (
    LIST_PAGE_SIZE_DEFAULT,
    PAGE_SIZE_MAX,
    RestaurantCategoryCode,
    RestaurantCategoryListResponse,
    RestaurantDetail,
    RestaurantListQuery,
    RestaurantListResponse,
    RestaurantSort,
)
from app.services import restaurant_service

router = APIRouter(
    prefix="/api/restaurants",
    tags=["restaurants"],
)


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
        raise RequestValidationError([
            {**detail, "loc": ("query", *detail["loc"])}
            for detail in error.errors(include_url=False, include_context=False)
        ]) from None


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
