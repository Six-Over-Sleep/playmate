"""맛집 조회 SQL (Issue #228, database/sql/071_restaurants.sql).

트랜잭션은 restaurant_service.py의 db_cursor가 담당한다. 이 파일에서는 commit/rollback하지 않는다.
음식점은 적재 스크립트(database/scripts/import_restaurants.py)만 저장하며, 여기서는 읽기만 한다.

공개 조건(PUBLIC_CONDITION): visibility = 'VISIBLE' AND business_status = 'LICENSE_ACTIVE'.
목록·검색·카테고리 필터·total·상세가 모두 이 조건을 쓴다. 1km 거리 조건은 적재 시 초기 공개 기준일 뿐 조회 조건이 아니다.

후기 집계는 음식점별로 먼저 GROUP BY한 결과(review_stats)를 붙이고, 스크랩 여부는 EXISTS로 확인한다.
후기와 스크랩을 같은 FROM에 JOIN하지 않으므로 행이 곱해지지 않는다 (후기 3 × 스크랩 4 = 12 같은 오집계 없음).
"""

from typing import Any

PUBLIC_CONDITION = "r.visibility = 'VISIBLE' AND r.business_status = 'LICENSE_ACTIVE'"

# 사용자 입력을 SQL에 넣지 않도록 허용된 sort 값마다 고정 ORDER BY를 둔다 (모든 정렬의 마지막은 restaurant_id).
# rating_avg는 응답과 같은 소수 첫째 자리 반올림 값으로 정렬한다 (화면의 별점과 정렬 순서가 어긋나지 않게).
ORDER_BY = {
    "distance": "f.distance_m ASC, f.restaurant_id ASC",
    "rating": "f.rating_avg DESC NULLS LAST, f.review_count DESC, f.distance_m ASC, f.restaurant_id ASC",
    "reviews": "f.review_count DESC, f.rating_avg DESC NULLS LAST, f.distance_m ASC, f.restaurant_id ASC",
}

_SUMMARY_COLUMNS = """
    r.restaurant_id,
    r.kakao_place_id,
    r.name,
    r.category_code,
    c.category_name,
    r.road_address,
    r.distance_m,
    r.walk_minutes,
    r.price_range,
    r.recommended_menu,
    r.business_status
"""

# 음식점별 수강생 후기 집계. 탈퇴 회원의 후기도 남아 있으므로 그대로 집계한다.
_REVIEW_STATS = """
    SELECT
        restaurant_id,
        ROUND(AVG(rating)::numeric, 1) AS rating_avg,
        COUNT(*) AS review_count
    FROM public.restaurant_reviews
    GROUP BY restaurant_id
"""


def like_pattern(keyword: str) -> str:
    """가게명 부분 검색 패턴. 사용자가 입력한 %·_·\\는 와일드카드가 아닌 글자로 찾도록 이스케이프한다."""
    escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def list_restaurants(
    cursor,
    member_id: int,
    keyword: str | None,
    category: str | None,
    sort: str,
    page: int,
    page_size: int,
) -> tuple[int, list[dict[str, Any]]]:
    """공개 음식점 한 페이지와 전체 개수를 **한 SQL**로 조회한다 (같은 스냅샷이라 total과 목록의 필터가 같다).

    total은 1행짜리 집계에서 나오고, 페이지 행은 그 행에 LEFT JOIN한다.
    그래서 범위를 벗어난 페이지에서도 total을 잃지 않는다 (restaurant_id가 NULL인 1행만 돌아온다).
    """
    order_by = ORDER_BY[sort]          # 허용된 값만 (Router·Schema에서 Literal로 검증, 그 밖의 값은 KeyError)
    offset = (page - 1) * page_size
    cursor.execute(
        f"""
        WITH review_stats AS ({_REVIEW_STATS}),
        filtered AS (
            SELECT
                {_SUMMARY_COLUMNS},
                s.rating_avg,
                COALESCE(s.review_count, 0) AS review_count
            FROM public.restaurants AS r
            JOIN public.restaurant_categories AS c
                ON c.category_code = r.category_code
            LEFT JOIN review_stats AS s
                ON s.restaurant_id = r.restaurant_id
            WHERE {PUBLIC_CONDITION}
                AND (%(category)s::text IS NULL OR r.category_code = %(category)s::text)
                AND (%(pattern)s::text IS NULL OR r.name ILIKE %(pattern)s::text ESCAPE '\\')
        ),
        ranked AS (
            SELECT f.*, ROW_NUMBER() OVER (ORDER BY {order_by}) AS position
            FROM filtered AS f
        )
        SELECT
            t.total,
            p.*,
            EXISTS (
                SELECT 1
                FROM public.restaurant_scraps AS sc
                WHERE sc.restaurant_id = p.restaurant_id
                    AND sc.member_id = %(member_id)s
            ) AS scrapped_by_me
        FROM (SELECT COUNT(*) AS total FROM filtered) AS t
        LEFT JOIN ranked AS p
            ON p.position > %(offset)s
            AND p.position <= %(offset)s + %(limit)s
        ORDER BY p.position
        """,
        {
            "member_id": member_id,
            "category": category,
            "pattern": like_pattern(keyword) if keyword else None,
            "offset": offset,
            "limit": page_size,
        },
    )
    rows = cursor.fetchall()
    total = rows[0]["total"] if rows else 0
    return total, [row for row in rows if row["restaurant_id"] is not None]


def list_categories(cursor) -> list[dict[str, Any]]:
    """음식 종류 8종을 display_order 순서로 조회한다 (공개 음식점이 없는 종류도 포함)."""
    cursor.execute(
        """
        SELECT category_code, category_name, display_order
        FROM public.restaurant_categories
        ORDER BY display_order, category_code
        """
    )
    return cursor.fetchall()


def get_restaurant(cursor, restaurant_id: int, member_id: int) -> dict[str, Any] | None:
    """공개 음식점 상세 한 건과 현재 회원의 후기·스크랩 여부를 조회한다. 없거나 비공개면 None.

    my_review는 (restaurant_id, member_id) UNIQUE라 최대 1행이므로 LEFT JOIN해도 행이 늘지 않는다.
    """
    cursor.execute(
        f"""
        SELECT
            {_SUMMARY_COLUMNS},
            r.business_hours,
            r.latitude,
            r.longitude,
            r.source_collected_at,
            s.rating_avg,
            COALESCE(s.review_count, 0) AS review_count,
            EXISTS (
                SELECT 1
                FROM public.restaurant_scraps AS sc
                WHERE sc.restaurant_id = r.restaurant_id
                    AND sc.member_id = %(member_id)s
            ) AS scrapped_by_me,
            mr.review_id AS my_review_id,
            mr.rating AS my_review_rating,
            mr.content AS my_review_content,
            mr.created_at AS my_review_created_at,
            mr.updated_at AS my_review_updated_at,
            CASE WHEN m.member_status = 'WITHDRAWN' THEN NULL ELSE mr.member_id END AS my_review_author_id,
            CASE
                WHEN m.member_status = 'WITHDRAWN' THEN '탈퇴한 사용자'
                ELSE COALESCE(NULLIF(m.nickname, ''), '익명')
            END AS my_review_author_name,
            CASE
                WHEN m.member_status = 'WITHDRAWN' THEN NULL
                ELSE NULLIF(m.profile_image_url, '')
            END AS my_review_author_avatar_url
        FROM public.restaurants AS r
        JOIN public.restaurant_categories AS c
            ON c.category_code = r.category_code
        LEFT JOIN (
            SELECT
                restaurant_id,
                ROUND(AVG(rating)::numeric, 1) AS rating_avg,
                COUNT(*) AS review_count
            FROM public.restaurant_reviews
            WHERE restaurant_id = %(restaurant_id)s
            GROUP BY restaurant_id
        ) AS s
            ON s.restaurant_id = r.restaurant_id
        LEFT JOIN public.restaurant_reviews AS mr
            ON mr.restaurant_id = r.restaurant_id
            AND mr.member_id = %(member_id)s
        LEFT JOIN public.members AS m
            ON m.member_id = mr.member_id
        WHERE r.restaurant_id = %(restaurant_id)s
            AND {PUBLIC_CONDITION}
        """,
        {"restaurant_id": restaurant_id, "member_id": member_id},
    )
    return cursor.fetchone()
