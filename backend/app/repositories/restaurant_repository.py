"""맛집 조회·후기 SQL (Issue #228, database/sql/071_restaurants.sql).

트랜잭션은 restaurant_service.py의 db_cursor가 담당한다. 이 파일에서는 commit/rollback하지 않는다.
음식점은 적재 스크립트(database/scripts/import_restaurants.py)만 저장하며, 여기서는 읽기·공유 잠금만 한다.
후기(restaurant_reviews)는 이 파일의 후기 함수만 쓰고 지운다 (4단계).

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


# -- 후기 (4단계) ----------------------------------------------------------------------------------------------------
# 작성자 표시는 기존 커뮤니티 방식: 탈퇴 회원은 author_id·avatar를 숨기고 '탈퇴한 사용자'로 표시한다 (후기·집계는 유지).
# is_owner는 현재 회원이 쓴 후기이고 작성자가 탈퇴하지 않았을 때만 true다 (탈퇴 회원 세션은 인증에서 이미 401).
_REVIEW_COLUMNS = """
    rv.review_id,
    rv.rating,
    rv.content,
    CASE WHEN m.member_status = 'WITHDRAWN' THEN NULL ELSE rv.member_id END AS author_id,
    CASE
        WHEN m.member_status = 'WITHDRAWN' THEN '탈퇴한 사용자'
        ELSE COALESCE(NULLIF(m.nickname, ''), '익명')
    END AS author_name,
    CASE
        WHEN m.member_status = 'WITHDRAWN' THEN NULL
        ELSE NULLIF(m.profile_image_url, '')
    END AS author_avatar_url,
    (rv.member_id = %(member_id)s AND m.member_status IS DISTINCT FROM 'WITHDRAWN') AS is_owner,
    rv.created_at,
    rv.updated_at
"""


def list_reviews(cursor, restaurant_id: int, member_id: int, page: int, page_size: int) -> dict[str, Any] | None:
    """공개 음식점의 후기 한 페이지와 집계를 한 SQL로 조회한다 (같은 스냅샷). 음식점이 없거나 비공개면 None.

    결과 행: 음식점이 공개면 최소 1행(stats). 페이지에 후기가 없으면 review_id가 NULL인 1행이다.
    정렬은 created_at DESC, review_id DESC (idx_restaurant_reviews_restaurant_created와 같은 순서).
    """
    cursor.execute(
        f"""
        WITH target AS (
            SELECT r.restaurant_id
            FROM public.restaurants AS r
            WHERE r.restaurant_id = %(restaurant_id)s
                AND {PUBLIC_CONDITION}
        ),
        stats AS (
            SELECT
                ROUND(AVG(rating)::numeric, 1) AS rating_avg,
                COUNT(*) AS review_count
            FROM public.restaurant_reviews
            WHERE restaurant_id = %(restaurant_id)s
        ),
        page_rows AS (
            SELECT {_REVIEW_COLUMNS}
            FROM public.restaurant_reviews AS rv
            JOIN public.members AS m
                ON m.member_id = rv.member_id
            WHERE rv.restaurant_id = %(restaurant_id)s
            ORDER BY rv.created_at DESC, rv.review_id DESC
            LIMIT %(limit)s OFFSET %(offset)s
        )
        SELECT s.rating_avg, s.review_count, p.*
        FROM target
        CROSS JOIN stats AS s
        LEFT JOIN page_rows AS p
            ON TRUE
        ORDER BY p.created_at DESC NULLS LAST, p.review_id DESC NULLS LAST
        """,
        {
            "restaurant_id": restaurant_id,
            "member_id": member_id,
            "limit": page_size,
            "offset": (page - 1) * page_size,
        },
    )
    rows = cursor.fetchall()
    if not rows:
        return None
    return {
        "rating_avg": rows[0]["rating_avg"],
        "review_count": rows[0]["review_count"],
        "items": [row for row in rows if row["review_id"] is not None],
    }


def lock_public_restaurant(cursor, restaurant_id: int) -> bool:
    """후기 쓰기 전에 공개 음식점 행을 FOR SHARE로 잠근다. 없거나 비공개면 False.

    - FOR SHARE끼리는 충돌하지 않으므로 같은 음식점에 여러 회원이 동시에 후기를 써도 서로 기다리지 않는다.
    - 적재 스크립트의 FOR UPDATE·UPDATE(폐업 숨김)와는 충돌한다. 먼저 잠근 쪽이 끝날 때까지 다른 쪽이 기다린다.
      폐업 숨김이 먼저 커밋되면 READ COMMITTED가 WHERE를 최신 행으로 다시 확인하므로 0행 → 404가 된다.
    - 잠금 순서는 항상 음식점(공유) → 후기 행이다. 적재 스크립트는 후기를 건드리지 않으므로 교착이 생기지 않는다.
    """
    cursor.execute(
        f"""
        SELECT r.restaurant_id
        FROM public.restaurants AS r
        WHERE r.restaurant_id = %(restaurant_id)s
            AND {PUBLIC_CONDITION}
        FOR SHARE
        """,
        {"restaurant_id": restaurant_id},
    )
    return cursor.fetchone() is not None


def insert_review(cursor, restaurant_id: int, member_id: int, rating: int, content: str) -> int | None:
    """후기를 저장하고 review_id를 반환한다. 이미 같은 회원의 후기가 있으면 None (→ 409).

    중복 판단의 최종 방어선은 UNIQUE(restaurant_id, member_id)다. 사전 SELECT 없이 ON CONFLICT로 처리하므로
    동시에 두 번 요청해도 한 건만 저장되고, 트랜잭션이 오류 상태가 되지 않는다.
    이 제약만 대상으로 하므로 FK·CHECK 위반 같은 다른 무결성 오류는 409로 바꾸지 않고 그대로 올라간다.
    """
    cursor.execute(
        """
        INSERT INTO public.restaurant_reviews (restaurant_id, member_id, rating, content)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT ON CONSTRAINT uq_restaurant_reviews_restaurant_member DO NOTHING
        RETURNING review_id
        """,
        (restaurant_id, member_id, rating, content),
    )
    row = cursor.fetchone()
    return None if row is None else row["review_id"]


def lock_review(cursor, restaurant_id: int, review_id: int) -> dict[str, Any] | None:
    """이 음식점의 후기 한 건을 FOR UPDATE로 잠그고 작성자를 반환한다. 없거나 다른 음식점의 후기면 None.

    수정·삭제가 동시에 와도 한 건씩 차례로 처리된다 (권한 확인과 변경 사이에 다른 요청이 끼지 않는다).
    """
    cursor.execute(
        """
        SELECT review_id, member_id
        FROM public.restaurant_reviews
        WHERE review_id = %s
            AND restaurant_id = %s
        FOR UPDATE
        """,
        (review_id, restaurant_id),
    )
    return cursor.fetchone()


def update_review(cursor, restaurant_id: int, review_id: int, member_id: int, changes: dict[str, Any]) -> bool:
    """보낸 필드만 바꾼다 (고정 SQL + 플래그, 동적 SQL 없음). 보내지 않은 필드는 DB의 현재 값을 유지한다.

    값을 Python에서 읽어 다시 쓰지 않으므로 동시에 온 부분 수정(별점만 / 본문만)이 서로를 덮어쓰지 않는다.
    updated_at은 기존 게시글·댓글 수정과 같이 수정 요청마다 갱신한다 (같은 값으로 수정해도 갱신).
    """
    cursor.execute(
        """
        UPDATE public.restaurant_reviews
        SET rating = CASE WHEN %(set_rating)s THEN %(rating)s ELSE rating END,
            content = CASE WHEN %(set_content)s THEN %(content)s ELSE content END,
            updated_at = CURRENT_TIMESTAMP
        WHERE review_id = %(review_id)s
            AND restaurant_id = %(restaurant_id)s
            AND member_id = %(member_id)s
        """,
        {
            "set_rating": "rating" in changes,
            "rating": changes.get("rating"),
            "set_content": "content" in changes,
            "content": changes.get("content"),
            "review_id": review_id,
            "restaurant_id": restaurant_id,
            "member_id": member_id,
        },
    )
    return cursor.rowcount == 1


def delete_review(cursor, restaurant_id: int, review_id: int, member_id: int) -> bool:
    """후기를 물리 삭제한다 (복구 불가). 삭제했으면 True."""
    cursor.execute(
        """
        DELETE FROM public.restaurant_reviews
        WHERE review_id = %s
            AND restaurant_id = %s
            AND member_id = %s
        """,
        (review_id, restaurant_id, member_id),
    )
    return cursor.rowcount == 1


def get_review(cursor, restaurant_id: int, review_id: int, member_id: int) -> dict[str, Any] | None:
    """응답용 후기 한 건 (작성자 마스킹 포함)."""
    cursor.execute(
        f"""
        SELECT {_REVIEW_COLUMNS}
        FROM public.restaurant_reviews AS rv
        JOIN public.members AS m
            ON m.member_id = rv.member_id
        WHERE rv.review_id = %(review_id)s
            AND rv.restaurant_id = %(restaurant_id)s
        """,
        {"review_id": review_id, "restaurant_id": restaurant_id, "member_id": member_id},
    )
    return cursor.fetchone()


def review_stats(cursor, restaurant_id: int) -> dict[str, Any]:
    """음식점의 후기 평균(소수 첫째 자리)과 수. 같은 트랜잭션에서 쓰기 직후 다시 계산한다 (별도 집계 컬럼 없음)."""
    cursor.execute(
        """
        SELECT
            ROUND(AVG(rating)::numeric, 1) AS rating_avg,
            COUNT(*) AS review_count
        FROM public.restaurant_reviews
        WHERE restaurant_id = %s
        """,
        (restaurant_id,),
    )
    return cursor.fetchone()
