"""맛집 목록·음식 종류·상세 조회 업무 (Issue #228). 후기 작성·스크랩 변경은 다음 단계에서 구현한다.

DB 행을 응답 형식(app/schemas/restaurant.py)으로 바꾼다.
- 공개 조건(visibility='VISIBLE' AND business_status='LICENSE_ACTIVE')은 Repository SQL이 강제한다.
- 비공개·폐업·인허가 미확인·없는 음식점의 상세는 모두 같은 404 메시지로 응답한다 (존재 여부를 구분해 알리지 않는다).
- 카카오맵 링크는 DB에 저장하지 않고 장소 ID로 만든다. 외부 평점·리뷰·이미지는 응답에 없다.
- 조회만 하므로 db_cursor(read_only=True)를 쓴다. 목록은 한 SQL이라 total과 목록이 같은 스냅샷이다.
"""

from decimal import Decimal
from typing import Any

from fastapi import HTTPException

from app.core.db_connect import db_cursor
from app.repositories import restaurant_repository
from app.schemas.restaurant import RestaurantListQuery, kakao_place_url

NOT_FOUND_DETAIL = "음식점을 찾을 수 없습니다."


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
