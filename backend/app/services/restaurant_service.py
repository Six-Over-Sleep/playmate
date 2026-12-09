"""맛집 목록·음식 종류·상세 조회와 후기 작성·수정·삭제 업무 (Issue #228). 스크랩 변경은 다음 단계에서 구현한다.

DB 행을 응답 형식(app/schemas/restaurant.py)으로 바꾼다.
- 공개 조건(visibility='VISIBLE' AND business_status='LICENSE_ACTIVE')은 Repository SQL이 강제한다.
- 비공개·폐업·인허가 미확인·없는 음식점의 상세는 모두 같은 404 메시지로 응답한다 (존재 여부를 구분해 알리지 않는다).
- 카카오맵 링크는 DB에 저장하지 않고 장소 ID로 만든다. 외부 평점·리뷰·이미지는 응답에 없다.
- 조회는 db_cursor(read_only=True)를 쓴다. 목록은 한 SQL이라 total과 목록이 같은 스냅샷이다.

후기 쓰기(작성·수정·삭제)는 한 트랜잭션(db_cursor(commit=True))에서 다음 순서로 처리한다.
    1) 공개 음식점 FOR SHARE 잠금 (없음·비공개 → 404, 본인 후기라도 예외 없음)
    2) 작성: INSERT … ON CONFLICT DO NOTHING (이미 있으면 409)
       수정·삭제: 후기 행 FOR UPDATE (없음·다른 음식점 → 404, 작성자 아님 → 403) → UPDATE / DELETE
    3) 같은 트랜잭션에서 평균·개수를 다시 계산해 응답 (커밋 전 오류는 전체 롤백)
잠금 순서는 항상 음식점 → 후기다. 전역 잠금은 쓰지 않는다.
"""

from decimal import Decimal
from typing import Any

from fastapi import HTTPException

from app.core.db_connect import db_cursor
from app.repositories import restaurant_repository
from app.schemas.restaurant import (
    PageQuery,
    RestaurantListQuery,
    ReviewCreateRequest,
    ReviewUpdateRequest,
    kakao_place_url,
)

NOT_FOUND_DETAIL = "음식점을 찾을 수 없습니다."
REVIEW_NOT_FOUND_DETAIL = "후기를 찾을 수 없습니다."
DUPLICATE_REVIEW_DETAIL = "이미 이 음식점에 후기를 작성했습니다."
UPDATE_FORBIDDEN_DETAIL = "본인 후기만 수정할 수 있습니다."
DELETE_FORBIDDEN_DETAIL = "본인 후기만 삭제할 수 있습니다."


def _rating(value: Decimal | float | None) -> float | None:
    """SQL에서 소수 첫째 자리로 반올림한 평균(numeric)을 float으로 바꾼다. 후기가 없으면 None."""
    return None if value is None else float(value)


def _to_summary(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "restaurant_id": row["restaurant_id"],
        "name": row["name"],
        "category_code": row["category_code"],
        "category_name": row["category_name"],
        "road_address": row["road_address"],
        "distance_m": row["distance_m"],
        "walk_minutes": row["walk_minutes"],
        "price_range": row["price_range"],
        "recommended_menu": row["recommended_menu"],
        "rating_avg": _rating(row["rating_avg"]),
        "review_count": row["review_count"],
        "business_status": row["business_status"],
        "kakao_place_url": kakao_place_url(row["kakao_place_id"]),
        "scrapped_by_me": row["scrapped_by_me"],
    }


def _to_review(row: dict[str, Any]) -> dict[str, Any]:
    """Repository의 후기 행(작성자 마스킹 완료)을 Review 응답으로 바꾼다."""
    return {
        "review_id": row["review_id"],
        "rating": row["rating"],
        "content": row["content"],
        "author_id": row["author_id"],
        "author_name": row["author_name"],
        "author_avatar_url": row["author_avatar_url"],
        "is_owner": row["is_owner"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _stats(row: dict[str, Any]) -> dict[str, Any]:
    return {"rating_avg": _rating(row["rating_avg"]), "review_count": row["review_count"]}


def list_restaurants(member_id: int, query: RestaurantListQuery) -> dict[str, Any]:
    """공개 음식점 목록 한 페이지. 결과가 없거나 페이지 범위를 넘으면 items=[]이고 total은 그대로다."""
    with db_cursor(read_only=True) as cursor:
        total, rows = restaurant_repository.list_restaurants(
            cursor, member_id, query.q, query.category, query.sort, query.page, query.page_size
        )
    return {
        "items": [_to_summary(row) for row in rows],
        "total": total,
        "page": query.page,
        "page_size": query.page_size,
    }


def list_categories() -> dict[str, Any]:
    """음식 종류 8종 (display_order 순서)."""
    with db_cursor(read_only=True) as cursor:
        rows = restaurant_repository.list_categories(cursor)
    return {"items": [dict(row) for row in rows]}


def get_restaurant(restaurant_id: int, member_id: int) -> dict[str, Any]:
    """공개 음식점 상세. 없거나 볼 수 없으면 404 (사유를 구분하지 않는다)."""
    with db_cursor(read_only=True) as cursor:
        row = restaurant_repository.get_restaurant(cursor, restaurant_id, member_id)
    if row is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    my_review = None
    if row["my_review_id"] is not None:
        my_review = {
            "review_id": row["my_review_id"],
            "rating": row["my_review_rating"],
            "content": row["my_review_content"],
            "author_id": row["my_review_author_id"],
            "author_name": row["my_review_author_name"],
            "author_avatar_url": row["my_review_author_avatar_url"],
            "is_owner": True,          # 현재 회원의 후기만 조회하므로 항상 본인
            "created_at": row["my_review_created_at"],
            "updated_at": row["my_review_updated_at"],
        }
    return {
        **_to_summary(row),
        "business_hours": row["business_hours"],
        "latitude": row["latitude"],
        "longitude": row["longitude"],
        "source_collected_at": row["source_collected_at"],
        "my_review": my_review,
    }


# -- 후기 ----------------------------------------------------------------------------------------------------------
def list_reviews(restaurant_id: int, member_id: int, query: PageQuery) -> dict[str, Any]:
    """공개 음식점의 후기 최신순 한 페이지와 집계. total은 review_count와 같다."""
    with db_cursor(read_only=True) as cursor:
        result = restaurant_repository.list_reviews(cursor, restaurant_id, member_id, query.page, query.page_size)
    if result is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    stats = _stats(result)
    return {
        "items": [_to_review(row) for row in result["items"]],
        "total": stats["review_count"],
        "page": query.page,
        "page_size": query.page_size,
        **stats,
    }


def _lock_restaurant(cursor, restaurant_id: int) -> None:
    if not restaurant_repository.lock_public_restaurant(cursor, restaurant_id):
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)


def _lock_own_review(cursor, restaurant_id: int, review_id: int, member_id: int, forbidden_detail: str) -> None:
    """후기 행을 잠그고 작성자인지 확인한다. 없거나 다른 음식점의 후기면 404, 작성자가 아니면 403."""
    row = restaurant_repository.lock_review(cursor, restaurant_id, review_id)
    if row is None:
        raise HTTPException(status_code=404, detail=REVIEW_NOT_FOUND_DETAIL)
    if row["member_id"] != member_id:
        raise HTTPException(status_code=403, detail=forbidden_detail)


def _mutation_result(cursor, restaurant_id: int, review_id: int, member_id: int) -> dict[str, Any]:
    row = restaurant_repository.get_review(cursor, restaurant_id, review_id, member_id)
    stats = restaurant_repository.review_stats(cursor, restaurant_id)
    return {"review": _to_review(row), **_stats(stats)}


def create_review(restaurant_id: int, member_id: int, payload: ReviewCreateRequest) -> dict[str, Any]:
    """후기 작성 (회원당 음식점별 1개). 이미 있으면 409."""
    with db_cursor(commit=True) as cursor:
        _lock_restaurant(cursor, restaurant_id)
        review_id = restaurant_repository.insert_review(
            cursor, restaurant_id, member_id, payload.rating, payload.content
        )
        if review_id is None:
            raise HTTPException(status_code=409, detail=DUPLICATE_REVIEW_DETAIL)
        return _mutation_result(cursor, restaurant_id, review_id, member_id)


def update_review(
    restaurant_id: int, review_id: int, member_id: int, payload: ReviewUpdateRequest
) -> dict[str, Any]:
    """보낸 필드만 수정한다. 작성자만 가능하다."""
    with db_cursor(commit=True) as cursor:
        _lock_restaurant(cursor, restaurant_id)
        _lock_own_review(cursor, restaurant_id, review_id, member_id, UPDATE_FORBIDDEN_DETAIL)
        if not restaurant_repository.update_review(cursor, restaurant_id, review_id, member_id, payload.changes()):
            # 행을 잠근 뒤라 도달하지 않는다. 도달하면 커밋하지 않도록 오류로 끝낸다.
            raise RuntimeError("잠근 후기를 수정하지 못했습니다.")
        return _mutation_result(cursor, restaurant_id, review_id, member_id)


def delete_review(restaurant_id: int, review_id: int, member_id: int) -> dict[str, Any]:
    """후기를 물리 삭제한다. 작성자만 가능하다. 이미 지운 후기를 다시 지우면 404."""
    with db_cursor(commit=True) as cursor:
        _lock_restaurant(cursor, restaurant_id)
        _lock_own_review(cursor, restaurant_id, review_id, member_id, DELETE_FORBIDDEN_DETAIL)
        if not restaurant_repository.delete_review(cursor, restaurant_id, review_id, member_id):
            raise RuntimeError("잠근 후기를 삭제하지 못했습니다.")
        stats = restaurant_repository.review_stats(cursor, restaurant_id)
        return {"review_id": review_id, **_stats(stats)}
