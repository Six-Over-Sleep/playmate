"""맛집 후기 API의 DB 없는 검증 (Issue #228, 4단계).

인증(401)·입력 검증(422)이 DB 접속 전에 끝나는지, Repository SQL이 고정 문장(동적 SQL 없음)이고
중복 판단을 UNIQUE 제약(ON CONFLICT ON CONSTRAINT)에 맡기는지, OpenAPI 등록을 본다.
실제 저장·권한·동시성·집계는 tests/integration/test_postgres_restaurant_review_228.py에서 PostgreSQL로 확인한다.
"""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.repositories import restaurant_repository as repo

REVIEWS = "/api/restaurants/1/reviews"
REVIEW = "/api/restaurants/1/reviews/1"


class FakeCursor:
    """실행한 SQL과 파라미터만 기록한다 (DB 없음)."""

    def __init__(self, rows=None, rowcount=1):
        self.calls = []
        self.rows = rows or []
        self.rowcount = rowcount

    def execute(self, sql, params=None):
        self.calls.append((sql, params))

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


# ---------------------------------------------------------------- 인증 -----------------------------------------
@pytest.mark.parametrize("method, path, body", [
    ("GET", REVIEWS, None),
    ("POST", REVIEWS, {"rating": 5, "content": "맛있어요"}),
    ("PATCH", REVIEW, {"rating": 4}),
    ("DELETE", REVIEW, None),
])
def test_review_endpoints_return_401_without_session(method, path, body):
    with TestClient(app) as client:
        response = client.request(method, path, json=body)
    assert response.status_code == 401 and response.json() == {"detail": "로그인이 필요합니다."}


@pytest.mark.parametrize("method, path, body", [
    ("POST", REVIEWS, {"rating": 0, "content": ""}),
    ("PATCH", REVIEW, {}),
    ("GET", REVIEWS + "?page_size=0", None),
])
def test_unauthenticated_invalid_input_is_401_not_422(method, path, body):
    # 로그인 여부를 먼저 확인한다 (미로그인 사용자에게 입력 규칙을 알려 주지 않는다).
    with TestClient(app) as client:
        response = client.request(method, path, json=body)
    assert response.status_code == 401


# ---------------------------------------------------------------- 입력 검증 (DB 접속 전 422) ----------------------
# conftest의 client는 인증만 대체하고 DB는 닫힌 가짜 주소다. DB에 닿으면 422가 아니라 오류가 난다.
@pytest.mark.parametrize("body", [
    {"rating": 0, "content": "본문"},
    {"rating": 6, "content": "본문"},
    {"rating": 4.5, "content": "본문"},
    {"rating": True, "content": "본문"},
    {"rating": "5", "content": "본문"},
    {"rating": None, "content": "본문"},
    {"rating": 5, "content": ""},
    {"rating": 5, "content": "   \n\t "},
    {"rating": 5, "content": "가" * 501},
    {"rating": 5, "content": None},
    {"rating": 5},
    {"content": "본문"},
    {"rating": 5, "content": "본문", "member_id": 2},
])
def test_invalid_create_body_is_422_before_db(client, body):
    response = client.post(REVIEWS, json=body)
    assert response.status_code == 422, response.text
    assert isinstance(response.json()["detail"], list)


@pytest.mark.parametrize("body", [
    {},
    {"rating": None},
    {"content": None},
    {"rating": None, "content": "본문"},
    {"rating": 0},
    {"rating": 4.5},
    {"rating": True},
    {"content": "  "},
    {"content": "가" * 501},
    {"member_id": 2},
    {"rating": 4, "restaurant_id": 2},
])
def test_invalid_update_body_is_422_before_db(client, body):
    response = client.patch(REVIEW, json=body)
    assert response.status_code == 422, response.text
    assert isinstance(response.json()["detail"], list)


def test_content_500_chars_after_strip_is_accepted_by_schema():
    from app.schemas.restaurant import ReviewCreateRequest, ReviewUpdateRequest

    assert ReviewCreateRequest(rating=5, content="  " + "가" * 500 + "\n").content == "가" * 500
    assert ReviewUpdateRequest(content=" 수정 ").changes() == {"content": "수정"}
    assert ReviewUpdateRequest(rating=3).changes() == {"rating": 3}


@pytest.mark.parametrize("query", ["page=0", "page_size=0", "page_size=51", "page=x"])
def test_invalid_review_page_query_is_422_before_db(client, query):
    response = client.get(f"{REVIEWS}?{query}")
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][0] == "query"


@pytest.mark.parametrize("method, path", [
    ("GET", "/api/restaurants/abc/reviews"),
    ("POST", "/api/restaurants/abc/reviews"),
    ("PATCH", "/api/restaurants/1/reviews/abc"),
    ("DELETE", "/api/restaurants/1/reviews/abc"),
])
def test_non_integer_ids_are_422(client, method, path):
    body = {"rating": 5, "content": "본문"} if method in {"POST", "PATCH"} else None
    response = client.request(method, path, json=body)
    assert response.status_code == 422


# ---------------------------------------------------------------- Repository SQL --------------------------------
def test_insert_uses_unique_constraint_as_final_guard():
    cursor = FakeCursor(rows=[])
    assert repo.insert_review(cursor, 1, 2, 5, "본문") is None          # 충돌 → None (Service가 409)
    sql, params = cursor.calls[0]
    # 이 UNIQUE 제약만 409 대상이다. FK·CHECK 위반은 그대로 예외로 올라간다.
    assert "ON CONFLICT ON CONSTRAINT uq_restaurant_reviews_restaurant_member DO NOTHING" in sql
    assert "RETURNING review_id" in sql
    assert params == (1, 2, 5, "본문")
    assert repo.insert_review(FakeCursor(rows=[{"review_id": 7}]), 1, 2, 5, "본문") == 7


@pytest.mark.parametrize("changes", [{"rating": 3}, {"content": "새 본문"}, {"rating": 3, "content": "새 본문"}])
def test_update_is_one_fixed_statement_with_flags(changes):
    cursor = FakeCursor()
    assert repo.update_review(cursor, 1, 9, 2, changes) is True
    sql, params = cursor.calls[0]
    reference = FakeCursor()
    repo.update_review(reference, 1, 9, 2, {"rating": 1})
    assert sql == reference.calls[0][0]                                # 보낸 필드와 무관하게 같은 SQL
    assert params["set_rating"] is ("rating" in changes)
    assert params["set_content"] is ("content" in changes)
    assert params["rating"] == changes.get("rating") and params["content"] == changes.get("content")
    assert "CASE WHEN %(set_rating)s THEN %(rating)s ELSE rating END" in sql
    assert "AND member_id = %(member_id)s" in sql                       # 작성자 조건을 UPDATE에도 둔다
    assert "updated_at = CURRENT_TIMESTAMP" in sql


def test_write_locks_and_delete_conditions():
    cursor = FakeCursor(rows=[{"restaurant_id": 1}])
    assert repo.lock_public_restaurant(cursor, 1) is True
    sql = cursor.calls[0][0]
    assert repo.PUBLIC_CONDITION in sql and sql.rstrip().endswith("FOR SHARE")
    assert repo.lock_public_restaurant(FakeCursor(rows=[]), 1) is False

    cursor = FakeCursor(rows=[{"review_id": 9, "member_id": 2}])
    assert repo.lock_review(cursor, 1, 9) == {"review_id": 9, "member_id": 2}
    sql, params = cursor.calls[0]
    assert "AND restaurant_id = %s" in sql and sql.rstrip().endswith("FOR UPDATE") and params == (9, 1)

    cursor = FakeCursor(rowcount=0)
    assert repo.delete_review(cursor, 1, 9, 2) is False
    sql, params = cursor.calls[0]
    assert sql.strip().startswith("DELETE FROM public.restaurant_reviews") and params == (9, 1, 2)


def test_review_columns_mask_withdrawn_author():
    columns = repo._REVIEW_COLUMNS
    assert "WHEN m.member_status = 'WITHDRAWN' THEN NULL ELSE rv.member_id END AS author_id" in columns
    assert "WHEN m.member_status = 'WITHDRAWN' THEN '탈퇴한 사용자'" in columns
    assert "WHEN m.member_status = 'WITHDRAWN' THEN NULL\n        ELSE NULLIF(m.profile_image_url, '')" in columns
    assert "m.member_status IS DISTINCT FROM 'WITHDRAWN') AS is_owner" in columns


def test_list_reviews_returns_none_for_hidden_and_empty_items_for_no_reviews():
    assert repo.list_reviews(FakeCursor(rows=[]), 1, 1, 1, 10) is None
    empty = FakeCursor(rows=[{"rating_avg": None, "review_count": 0, "review_id": None}])
    assert repo.list_reviews(empty, 1, 1, 3, 10) == {"rating_avg": None, "review_count": 0, "items": []}
    sql, params = empty.calls[0]
    assert "ORDER BY rv.created_at DESC, rv.review_id DESC" in sql
    assert params["limit"] == 10 and params["offset"] == 20


@pytest.mark.parametrize("page, page_size, offset", [
    (1, 10, 0), (3, 10, 20),
    (10**18, 10, repo.BIGINT_MAX),                                   # (10**18 - 1) * 10 > bigint 최댓값
    (repo.BIGINT_MAX // 7 + 1, 7, repo.BIGINT_MAX),                  # 정확히 최댓값
    (repo.BIGINT_MAX // 7, 7, repo.BIGINT_MAX - 7),                  # 최댓값 바로 아래는 그대로
    (repo.BIGINT_MAX // 2 + 2, 2, repo.BIGINT_MAX),                  # 최댓값 + 1 → 최댓값
])
def test_page_offset_is_capped_at_bigint_max(page, page_size, offset):
    assert repo.page_offset(page, page_size) == offset


def test_review_and_scrap_lists_bind_capped_offset():
    reviews = FakeCursor(rows=[{"rating_avg": None, "review_count": 0, "review_id": None}])
    repo.list_reviews(reviews, 1, 1, 10**18, 10)
    scraps = FakeCursor(rows=[{"total": 0, "restaurant_id": None}])
    assert repo.list_member_scraps(scraps, 1, 10**18, 10) == (0, [])
    assert reviews.calls[0][1]["offset"] == scraps.calls[0][1]["offset"] == repo.BIGINT_MAX


# ---------------------------------------------------------------- OpenAPI ---------------------------------------
def test_openapi_has_read_review_and_scrap_operations():
    paths = app.openapi()["paths"]
    operations = {
        (method.upper(), path)
        for path, item in paths.items() if path.startswith("/api/restaurants")
        for method in item
    }
    assert operations == {
        ("GET", "/api/restaurants"),
        ("GET", "/api/restaurants/categories"),
        ("GET", "/api/restaurants/{restaurant_id}"),
        ("GET", "/api/restaurants/{restaurant_id}/reviews"),
        ("POST", "/api/restaurants/{restaurant_id}/reviews"),
        ("PATCH", "/api/restaurants/{restaurant_id}/reviews/{review_id}"),
        ("DELETE", "/api/restaurants/{restaurant_id}/reviews/{review_id}"),
        # 5단계 스크랩 3개
        ("GET", "/api/restaurants/scraps"),
        ("PUT", "/api/restaurants/{restaurant_id}/scrap"),
        ("DELETE", "/api/restaurants/{restaurant_id}/scrap"),
    }
    post = paths["/api/restaurants/{restaurant_id}/reviews"]["post"]
    assert "201" in post["responses"]
    assert post["responses"]["201"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/ReviewMutationResponse")
    delete = paths["/api/restaurants/{restaurant_id}/reviews/{review_id}"]["delete"]
    assert delete["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/ReviewDeleteResponse")
