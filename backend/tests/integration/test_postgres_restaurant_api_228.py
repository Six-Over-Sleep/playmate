"""맛집 조회 API(목록·음식 종류·상세)를 실제 PostgreSQL과 HTTP 경로로 검증한다 (Issue #228).

PLAYMATE_LOCAL_TEST_DB_URL(로컬 + DB 이름에 test)이 있을 때만 실행한다. 공용·운영 DB는 쓰지 않는다.
그 DB에 **새 임시 데이터베이스**(restaurant_api_test_<무작위>)를 만들어 public.members(가상 회원)와 071을 적용하고,
앱의 DB_* 환경변수를 그 임시 DB로 바꾼 뒤 실제 경로로 호출한다:
    서명 세션 쿠키 → get_current_member_id(public.members 확인) → Router → Service → Repository → PostgreSQL
의존성 대체(dependency_overrides)를 쓰지 않는다. 끝나면 연결 풀을 닫고 임시 DB를 지운 뒤 삭제를 확인한다.
음식점·회원·후기·스크랩은 모두 가상 데이터다 (실제 원본은 적재하지 않는다).
"""

import secrets
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

import psycopg2
import psycopg2.extras
import pytest
from fastapi.testclient import TestClient

from backend.tests.session_auth import session_headers
from database.scripts.import_restaurants import connect_local_test_db
from tests.local_test_db import require_local_test_db_url

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = (ROOT / "database" / "sql" / "071_restaurants.sql").read_text(encoding="utf-8")
# get_current_member_id가 읽는 컬럼 + 후기 작성자 표시 컬럼만 둔 가상 회원 테이블
MEMBERS = """
CREATE TABLE public.members (
    member_id BIGINT PRIMARY KEY,
    discord_id VARCHAR(30) NOT NULL,
    nickname VARCHAR(50),
    profile_image_url VARCHAR(500),
    member_status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE',
    session_version INTEGER NOT NULL DEFAULT 0
);
INSERT INTO public.members (member_id, discord_id, nickname, profile_image_url, member_status) VALUES
    (1, '1001', '민혁', '/uploads/avatars/1.png', 'ACTIVE'),
    (2, '1002', '효원', NULL, 'ACTIVE'),
    (3, '1003', '세번째', NULL, 'ACTIVE'),
    (4, '1004', '떠난회원', '/uploads/avatars/4.png', 'WITHDRAWN');
"""
SUMMARY_KEYS = {
    "restaurant_id", "name", "category_code", "category_name", "road_address", "latitude", "longitude", "distance_m", "walk_minutes",
    "price_range", "recommended_menu", "rating_avg", "review_count", "business_status", "kakao_place_url",
    "map_search_url", "scrapped_by_me",
}
DETAIL_KEYS = SUMMARY_KEYS | {"business_hours", "source_collected_at", "my_review"}
REVIEW_KEYS = {"review_id", "rating", "content", "author_id", "author_name", "author_avatar_url", "is_owner",
               "created_at", "updated_at"}
NOT_FOUND = {"detail": "음식점을 찾을 수 없습니다."}


@pytest.fixture
def api(monkeypatch):
    base = require_local_test_db_url()
    name = f"restaurant_api_test_{secrets.token_hex(4)}"
    admin = connect_local_test_db(base)
    admin.autocommit = True
    try:
        with admin.cursor() as cur:
            cur.execute(f'CREATE DATABASE "{name}"')
    except psycopg2.Error as error:
        admin.close()
        pytest.skip(f"임시 데이터베이스를 만들 수 없음: {type(error).__name__}")
    url = urlunsplit(urlsplit(base)._replace(path=f"/{name}"))
    target = urlsplit(url)
    conn = connect_local_test_db(url)
    conn.autocommit = True

    from app.core import db_connect

    try:
        with conn.cursor() as cur:
            cur.execute(MEMBERS)
            cur.execute(MIGRATION)
        db_connect.close_pool()
        # 앱의 DB 연결(db_connect 풀)을 이 임시 DB로만 향하게 한다 (.env·conftest의 가짜 값 대신)
        for key, value in {
            "DB_HOST": target.hostname, "DB_PORT": str(target.port or 5432),
            "DB_USER": unquote(target.username or "postgres"), "DB_PASSWORD": unquote(target.password or "unused"),
            "DB_NAME": name, "DB_SSLMODE": "disable", "APP_ENV": "test",
        }.items():
            monkeypatch.setenv(key, value)

        from app.main import app

        with TestClient(app) as client:
            yield client, conn
    finally:
        db_connect.close_pool()
        conn.close()
        with admin.cursor() as cur:
            cur.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            cur.execute("SELECT COUNT(*) FROM pg_database WHERE datname = %s", (name,))
            assert cur.fetchone()[0] == 0
        admin.close()


def q(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall() if cur.description else None


_place = iter(range(1, 1_000_000))


def restaurant(conn, name, **over):
    """가상 음식점. 기본은 공개(VISIBLE + LICENSE_ACTIVE), 280m."""
    values = dict(source_kind="SEOUL_GENERAL", source_record_id=f"API-FIXTURE-{next(_place)}",
                  category_code="KOREAN", name=name,
                  road_address="서울특별시 가상구 가상로 1, 1층 (가상동)", latitude=37.48, longitude=126.88, distance_m=280, walk_minutes=5,
                  business_status="LICENSE_ACTIVE", verification_result="LICENSE_DIRECT", visibility="VISIBLE",
                  source_status_code="01", source_detail_status_code="01",
                  source_collected_at="2026-10-05 00:40:00")
    values.update(over)
    if values["business_status"] == "CLOSED":
        values.update(source_status_code="03", source_detail_status_code="02")
        values.setdefault("closed_date", "2026-01-01")
        values["visibility"] = over.get("visibility", "HIDDEN")
    elif values["business_status"] == "UNVERIFIED":
        values.update(verification_result=None, source_status_code=None, source_detail_status_code=None)
    cols = ", ".join(values)
    marks = ", ".join(["%s"] * len(values))
    return q(conn, f"INSERT INTO public.restaurants ({cols}) VALUES ({marks}) RETURNING restaurant_id",
             tuple(values.values()))[0][0]


def review(conn, restaurant_id, member_id, rating, content="가상 후기"):
    return q(conn, "INSERT INTO public.restaurant_reviews (restaurant_id, member_id, rating, content) "
                   "VALUES (%s, %s, %s, %s) RETURNING review_id", (restaurant_id, member_id, rating, content))[0][0]


def scrap(conn, restaurant_id, member_id):
    q(conn, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id) VALUES (%s, %s)",
      (restaurant_id, member_id))


def get(client, path, member=1, **params):
    client.cookies.clear()          # 앞 응답의 세션 쿠키가 다른 회원 요청에 섞이지 않게
    headers = session_headers(member, 1000 + member) if member else {}
    return client.get(path, params=params or None, headers=headers)


def ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def names(response):
    return [item["name"] for item in ok(response)["items"]]


# ---------------------------------------------------------------- A. 목록: 공개 조건 ------------------------------
def test_list_shows_only_public_restaurants(api):
    client, conn = api
    near = restaurant(conn, "공개 가까움")
    # 조회 SQL에는 거리 필터가 없다. 공개 행의 1km(표시 거리 1000m) 상한은 DB 제약(ck_restaurants_visible_distance)이 보장한다
    restaurant(conn, "공개 1km 경계", distance_m=1000, walk_minutes=15)
    restaurant(conn, "숨김 1km 밖", distance_m=1500, walk_minutes=23, visibility="HIDDEN")
    restaurant(conn, "숨김 영업", visibility="HIDDEN")
    restaurant(conn, "폐업 숨김", business_status="CLOSED", closed_date="2026-01-01")
    restaurant(conn, "공개 미확인", business_status="UNVERIFIED")
    restaurant(conn, "숨김 폐업", visibility="HIDDEN", business_status="CLOSED")
    restaurant(conn, "숨김 미확인", visibility="HIDDEN", business_status="UNVERIFIED")
    body = ok(get(client, "/api/restaurants"))
    assert [i["name"] for i in body["items"]] == ["공개 가까움", "공개 1km 경계"]
    assert (body["total"], body["page"], body["page_size"]) == (2, 1, 20)        # 기본값
    item = body["items"][0]
    assert set(item) == SUMMARY_KEYS                                             # 계약 필드만 (외부 평점·이미지 없음)
    assert item["restaurant_id"] == near and item["business_status"] == "LICENSE_ACTIVE"
    # 후기 없음·상세 정보 없음(이용 허가 전 NULL)도 그대로
    assert (item["rating_avg"], item["review_count"]) == (None, 0)
    assert (item["price_range"], item["recommended_menu"]) == (None, None)
    assert item["kakao_place_url"] is None
    assert unquote(urlsplit(item["map_search_url"]).path) == "/link/search/공개 가까움 가상동"
    assert item["scrapped_by_me"] is False
    assert (item["latitude"], item["longitude"]) == (37.48, 126.88)


def test_empty_db_returns_empty_list(api):
    client, _ = api
    assert ok(get(client, "/api/restaurants")) == {"items": [], "total": 0, "page": 1, "page_size": 20}


# ---------------------------------------------------------------- B. 검색·카테고리 -------------------------------
def test_search_partial_case_insensitive_blank_and_no_result(api):
    client, conn = api
    for name in ("Cafe Mocha", "모카 카페", "국밥집"):
        restaurant(conn, name)
    restaurant(conn, "숨김 카페", visibility="HIDDEN")
    assert names(get(client, "/api/restaurants", q="mOcHa")) == ["Cafe Mocha"]
    assert names(get(client, "/api/restaurants", q="카페")) == ["모카 카페"]          # 숨김 음식점은 검색에도 없음
    assert ok(get(client, "/api/restaurants", q="없는가게")) == {"items": [], "total": 0, "page": 1, "page_size": 20}
    for blank in ("", "   "):                                                         # 공백·빈 검색어 = 검색 안 함
        assert ok(get(client, "/api/restaurants", q=blank))["total"] == 3
    assert ok(get(client, "/api/restaurants", q="  국밥 "))["total"] == 1             # 앞뒤 공백 제거


def test_search_like_wildcards_are_literal(api):
    client, conn = api
    for name in ("100% 국밥", "100 국밥", "a_b 식당", "aXb 식당", "역\\슬래시"):
        restaurant(conn, name)
    assert names(get(client, "/api/restaurants", q="%")) == ["100% 국밥"]
    assert names(get(client, "/api/restaurants", q="_")) == ["a_b 식당"]
    assert names(get(client, "/api/restaurants", q="\\")) == ["역\\슬래시"]
    assert names(get(client, "/api/restaurants", q="100%")) == ["100% 국밥"]


@pytest.mark.parametrize("payload", ["' OR 1=1 --", "x'); DROP TABLE public.restaurants; --", "%' OR '%'='"])
def test_sql_injection_input_is_plain_text(api, payload):
    client, conn = api
    restaurant(conn, "국밥집")
    assert ok(get(client, "/api/restaurants", q=payload))["total"] == 0
    assert q(conn, "SELECT COUNT(*) FROM public.restaurants")[0][0] == 1


def test_search_length_limit_after_strip(api):
    client, conn = api
    restaurant(conn, "가" * 50)
    assert ok(get(client, "/api/restaurants", q="  " + "가" * 50 + "  "))["total"] == 1   # 공백 제거 후 50자
    response = get(client, "/api/restaurants", q="가" * 51)
    assert response.status_code == 422 and response.json()["detail"][0]["loc"] == ["query", "q"]


def test_category_filter_and_combined_search(api):
    client, conn = api
    restaurant(conn, "모카 카페", category_code="CAFE")
    restaurant(conn, "라떼 카페", category_code="CAFE", distance_m=500, walk_minutes=8)
    restaurant(conn, "모카 국밥", category_code="KOREAN")
    assert names(get(client, "/api/restaurants", category="CAFE")) == ["모카 카페", "라떼 카페"]
    assert names(get(client, "/api/restaurants", category="CAFE", q="모카")) == ["모카 카페"]
    assert ok(get(client, "/api/restaurants", category="ETC"))["total"] == 0
    for bad in ("DESSERT", "korean", "", "KOREAN' OR 1=1"):
        assert get(client, "/api/restaurants", category=bad).status_code == 422


def test_categories_in_display_order(api):
    client, _ = api
    body = ok(get(client, "/api/restaurants/categories"))
    assert body == {"items": [
        {"category_code": c, "category_name": n, "display_order": i}
        for i, (c, n) in enumerate([("KOREAN", "한식"), ("CHINESE", "중식"), ("JAPANESE", "일식"), ("WESTERN", "양식"),
                                    ("SNACK", "분식"), ("CAFE", "카페"), ("GROUP_DINING", "회식"), ("ETC", "기타")], 1)]}


# ---------------------------------------------------------------- C. 정렬·페이지 ---------------------------------
@pytest.fixture
def ranked(api):
    client, conn = api
    ids = {}
    ids["R1"] = restaurant(conn, "R1", distance_m=100, walk_minutes=2)   # 4.0 (2개)
    ids["R2"] = restaurant(conn, "R2", distance_m=200, walk_minutes=3)   # 5.0 (1개)
    ids["R3"] = restaurant(conn, "R3", distance_m=300, walk_minutes=5)   # 4.0 (3개)
    ids["R4"] = restaurant(conn, "R4", distance_m=50, walk_minutes=1)    # 후기 없음
    ids["R5"] = restaurant(conn, "R5", distance_m=300, walk_minutes=5)   # 후기 없음, R3과 거리 동점 (id 큼)
    ids["R6"] = restaurant(conn, "R6", distance_m=400, walk_minutes=6)   # 후기 없음, 완전 동점 → id
    ids["R7"] = restaurant(conn, "R7", distance_m=400, walk_minutes=6)
    for member, rating in ((1, 4), (2, 4)):
        review(conn, ids["R1"], member, rating)
    review(conn, ids["R2"], 1, 5)
    for member, rating in ((1, 3), (2, 4), (3, 5)):
        review(conn, ids["R3"], member, rating)
    return client, conn, ids


def test_sort_distance_rating_reviews_with_tie_breaks(ranked):
    client, _, _ = ranked
    assert names(get(client, "/api/restaurants")) == ["R4", "R1", "R2", "R3", "R5", "R6", "R7"]
    # 평점: 5.0 → 4.0 동점은 후기 수(R3 3개 > R1 2개) → 후기 없음은 맨 뒤(NULLS LAST)에서 거리순 → 완전 동점은 id
    assert names(get(client, "/api/restaurants", sort="rating")) == ["R2", "R3", "R1", "R4", "R5", "R6", "R7"]
    # 후기 수: 3 → 2 → 1 → 0개는 평점(NULL) 다음 거리순·id
    assert names(get(client, "/api/restaurants", sort="reviews")) == ["R3", "R1", "R2", "R4", "R5", "R6", "R7"]
    for bad in ("price", "DISTANCE", "distance_m ASC; --"):
        assert get(client, "/api/restaurants", sort=bad).status_code == 422


def test_rating_sort_uses_rounded_average_like_the_response(api):
    """화면의 별점(소수 첫째 자리)과 정렬 순서가 어긋나지 않게 반올림 값으로 정렬한다.
    A: 4,4,4,5 = 4.25 → 4.3 (4개) / B: 4,4,5 = 4.333 → 4.3 (3개). 반올림 동점이므로 후기 수가 많은 A가 먼저."""
    client, conn = api
    b = restaurant(conn, "B", distance_m=10, walk_minutes=1)
    a = restaurant(conn, "A", distance_m=20, walk_minutes=1)
    for member, rating in ((1, 4), (2, 4), (3, 4), (4, 5)):      # 4번은 탈퇴 회원 (후기는 남아 집계된다)
        review(conn, a, member, rating)
    for member, rating in ((1, 4), (2, 4), (3, 5)):
        review(conn, b, member, rating)
    items = ok(get(client, "/api/restaurants", sort="rating"))["items"]
    assert [(i["name"], i["rating_avg"], i["review_count"]) for i in items] == [("A", 4.3, 4), ("B", 4.3, 3)]


def test_pagination_total_last_page_out_of_range_and_no_duplicates(ranked):
    client, _, ids = ranked
    pages = [ok(get(client, "/api/restaurants", sort="rating", page=p, page_size=3)) for p in (1, 2, 3, 4)]
    assert [len(p["items"]) for p in pages] == [3, 3, 1, 0]
    assert all(p["total"] == 7 and p["page_size"] == 3 for p in pages)               # 범위를 벗어나도 total 유지
    seen = [i["restaurant_id"] for p in pages for i in p["items"]]
    assert len(seen) == len(set(seen)) == 7 and set(seen) == set(ids.values())
    assert pages[3] == {"items": [], "total": 7, "page": 4, "page_size": 3}
    assert ok(get(client, "/api/restaurants", page=10**12))["items"] == []           # 아주 큰 페이지도 200
    preview = ok(get(client, "/api/restaurants", sort="distance", page=1, page_size=4))   # 홈 미리보기
    assert [i["name"] for i in preview["items"]] == ["R4", "R1", "R2", "R3"] and preview["total"] == 7


@pytest.mark.parametrize("params", [dict(page=0), dict(page=-1), dict(page="abc"), dict(page_size=0),
                                    dict(page_size=51), dict(page_size="x"), dict(page=1.5)])
def test_page_parameter_validation(api, params):
    client, _ = api
    assert get(client, "/api/restaurants", **params).status_code == 422


def test_page_size_boundaries(ranked):
    client, _, _ = ranked
    assert len(ok(get(client, "/api/restaurants", page_size=1))["items"]) == 1
    assert len(ok(get(client, "/api/restaurants", page_size=50))["items"]) == 7


# ---------------------------------------------------------------- D. 후기 집계·회원별 정보 -----------------------
def test_review_aggregates_are_not_multiplied_by_scraps(api):
    client, conn = api
    many = restaurant(conn, "후기3 스크랩4")
    one = restaurant(conn, "후기1", distance_m=300, walk_minutes=5)
    none = restaurant(conn, "후기0", distance_m=400, walk_minutes=6)
    for member, rating in ((1, 5), (2, 4), (4, 2)):              # 4번 탈퇴 회원의 보존된 후기 포함
        review(conn, many, member, rating)
    for member in (1, 2, 3, 4):
        scrap(conn, many, member)
    review(conn, one, 3, 3)
    stats = {i["name"]: (i["rating_avg"], i["review_count"]) for i in ok(get(client, "/api/restaurants"))["items"]}
    assert stats == {"후기3 스크랩4": (3.7, 3), "후기1": (3.0, 1), "후기0": (None, 0)}   # 11/3 = 3.67 → 3.7
    detail = ok(get(client, f"/api/restaurants/{many}"))
    assert (detail["rating_avg"], detail["review_count"]) == (3.7, 3)
    assert none


def test_scrapped_by_me_is_per_member(api):
    client, conn = api
    mine = restaurant(conn, "내 스크랩")
    others = restaurant(conn, "남의 스크랩", distance_m=300, walk_minutes=5)
    scrap(conn, mine, 1)
    scrap(conn, others, 2)
    for member, expected in ((1, {"내 스크랩": True, "남의 스크랩": False}),
                             (2, {"내 스크랩": False, "남의 스크랩": True}),
                             (3, {"내 스크랩": False, "남의 스크랩": False})):
        items = ok(get(client, "/api/restaurants", member=member))["items"]
        assert {i["name"]: i["scrapped_by_me"] for i in items} == expected
        assert ok(get(client, f"/api/restaurants/{others}", member=member))["scrapped_by_me"] is expected["남의 스크랩"]


def test_my_review_only_returns_current_members_review(api):
    client, conn = api
    rid = restaurant(conn, "후기 있는 집")
    mine = review(conn, rid, 1, 5, "내 후기")
    review(conn, rid, 2, 3, "다른 회원 후기")
    review(conn, rid, 4, 1, "탈퇴 회원 후기")
    detail = ok(get(client, f"/api/restaurants/{rid}", member=1))
    my = detail["my_review"]
    assert set(my) == REVIEW_KEYS
    assert (my["review_id"], my["rating"], my["content"], my["author_id"], my["author_name"],
            my["author_avatar_url"], my["is_owner"]) == (mine, 5, "내 후기", 1, "민혁", "/uploads/avatars/1.png", True)
    assert my["created_at"] == my["updated_at"]
    assert ok(get(client, f"/api/restaurants/{rid}", member=3))["my_review"] is None   # 후기 없는 회원
    member2 = ok(get(client, f"/api/restaurants/{rid}", member=2))["my_review"]
    assert member2["content"] == "다른 회원 후기" and member2["author_avatar_url"] is None


# ---------------------------------------------------------------- E. 상세·인증 ------------------------------------
def test_detail_fields_and_map_search_link(api):
    client, conn = api
    rid = restaurant(conn, "상세 국밥", source_kind="SEOUL_REST", source_record_id="API-FIXTURE-DETAIL",
                     lot_address="서울특별시 가상구 가상2동 100 가상빌딩", price_range="9,000원",
                     recommended_menu="국밥 9,000원", business_hours="월 10:00 ~ 20:00 / 일 휴무")
    detail = ok(get(client, f"/api/restaurants/{rid}"))
    assert set(detail) == DETAIL_KEYS
    assert detail["kakao_place_url"] is None
    assert unquote(urlsplit(detail["map_search_url"]).path) == "/link/search/상세 국밥 가상2동"
    assert (detail["price_range"], detail["recommended_menu"], detail["business_hours"]) == (
        "9,000원", "국밥 9,000원", "월 10:00 ~ 20:00 / 일 휴무")
    assert (detail["latitude"], detail["longitude"], detail["source_collected_at"]) == (37.48, 126.88, "2026-10-05T00:40:00")
    assert (detail["category_code"], detail["category_name"], detail["distance_m"], detail["walk_minutes"]) == (
        "KOREAN", "한식", 280, 5)
    assert detail["my_review"] is None and detail["rating_avg"] is None and detail["review_count"] == 0
    null_detail = ok(get(client, f"/api/restaurants/{restaurant(conn, '정보 없음', road_address=None)}"))
    assert (null_detail["road_address"], null_detail["price_range"], null_detail["business_hours"]) == (None, None, None)
    assert unquote(urlsplit(null_detail["map_search_url"]).path) == "/link/search/정보 없음"


def test_lot_address_is_used_for_map_search_without_public_exposure(api):
    client, conn = api
    rid = restaurant(conn, "가게 /?&#%", road_address=None, lot_address="서울특별시 가상구 가상동 100 가상빌딩 1층")
    item = ok(get(client, f"/api/restaurants/{rid}"))
    assert set(item) == DETAIL_KEYS
    assert item["road_address"] is None
    assert unquote(urlsplit(item["map_search_url"]).path) == "/link/search/가게 /?&#% 가상동"


def test_detail_404_for_missing_and_non_public_with_same_message(api):
    client, conn = api
    hidden = restaurant(conn, "숨김", visibility="HIDDEN")
    closed = restaurant(conn, "폐업", business_status="CLOSED", closed_date="2026-01-01")
    unverified = restaurant(conn, "미확인", business_status="UNVERIFIED")
    review(conn, hidden, 1, 5)
    scrap(conn, closed, 1)                                     # 내 스크랩·후기가 있어도 상세는 404
    for rid in (hidden, closed, unverified, 999_999, -1, 0, 10**20):
        response = get(client, f"/api/restaurants/{rid}")
        assert response.status_code == 404 and response.json() == NOT_FOUND, rid


def test_detail_invalid_id_type_is_422(api):
    client, _ = api
    for bad in ("abc", "1.5", "1e3"):
        assert get(client, f"/api/restaurants/{bad}").status_code == 422


def test_categories_path_is_not_parsed_as_id(api):
    client, _ = api
    assert len(ok(get(client, "/api/restaurants/categories"))["items"]) == 8


@pytest.mark.parametrize("path", ["/api/restaurants", "/api/restaurants/categories", "/api/restaurants/1"])
def test_all_endpoints_require_login(api, path):
    client, conn = api
    restaurant(conn, "로그인 필요")
    response = get(client, path, member=None)
    assert response.status_code == 401 and response.json() == {"detail": "로그인이 필요합니다."}
    # 서명은 맞지만 discord_id가 다른 세션, 탈퇴 회원 세션, 세션 버전 불일치
    for headers in (session_headers(1, "9999"), session_headers(4, "1004"), session_headers(1, "1001", 7)):
        client.cookies.clear()
        assert client.get(path, headers=headers).status_code == 401
    client.cookies.clear()
    assert client.get(path, headers={"Cookie": "playmate_session=forged"}).status_code == 401
    # 미로그인이면 잘못된 입력보다 401이 먼저다
    client.cookies.clear()
    assert client.get("/api/restaurants?category=WRONG&q=" + "가" * 60).status_code == 401


# ---------------------------------------------------------------- F. OpenAPI · schema_check -----------------------
def test_openapi_registers_three_get_endpoints(api):
    client, _ = api
    paths = ok(client.get("/openapi.json"))["paths"]
    restaurant_paths = {path: set(ops) for path, ops in paths.items() if path.startswith("/api/restaurants")}
    # 조회 3개 + 4단계 후기 4개 + 5단계 스크랩 3개 = 10개
    assert restaurant_paths == {"/api/restaurants": {"get"}, "/api/restaurants/categories": {"get"},
                                "/api/restaurants/{restaurant_id}": {"get"},
                                "/api/restaurants/{restaurant_id}/reviews": {"get", "post"},
                                "/api/restaurants/{restaurant_id}/reviews/{review_id}": {"patch", "delete"},
                                "/api/restaurants/scraps": {"get"},
                                "/api/restaurants/{restaurant_id}/scrap": {"put", "delete"}}
    read_paths = ("/api/restaurants", "/api/restaurants/categories", "/api/restaurants/{restaurant_id}")
    refs = {path: paths[path]["get"]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
            for path in read_paths}
    assert refs == {"/api/restaurants": "#/components/schemas/RestaurantListResponse",
                    "/api/restaurants/categories": "#/components/schemas/RestaurantCategoryListResponse",
                    "/api/restaurants/{restaurant_id}": "#/components/schemas/RestaurantDetail"}
    params = {p["name"] for p in paths["/api/restaurants"]["get"]["parameters"]}
    assert params == {"q", "category", "sort", "page", "page_size"}


def test_schema_check_accepts_real_071_tables(api):
    _, conn = api
    from backend.app.core.schema_check import check_schema

    with conn.cursor() as cur:
        report = check_schema(cur)
    assert "071" in report.checked
    assert not [issue for issue in report.issues if issue.step == "071"]


# ---------------------------------------------------------------- G. 쿼리 횟수 · 조회 계획 ------------------------
def count_queries(monkeypatch):
    calls = []
    original = psycopg2.extras.RealDictCursor.execute

    def counting(self, query, vars=None):
        calls.append(query)
        return original(self, query, vars)

    monkeypatch.setattr(psycopg2.extras.RealDictCursor, "execute", counting)
    return calls


def test_list_query_count_does_not_grow_with_rows(api, monkeypatch):
    client, conn = api
    calls = count_queries(monkeypatch)
    counts = []
    for total in (2, 40):
        while q(conn, "SELECT COUNT(*) FROM public.restaurants")[0][0] < total:
            rid = restaurant(conn, f"가게{secrets.token_hex(3)}")
            review(conn, rid, 1, 4)
            scrap(conn, rid, 1)
        calls.clear()
        assert len(ok(get(client, "/api/restaurants", sort="rating", page_size=50))["items"]) == total
        counts.append(len(calls))
    assert counts == [2, 2]                     # 인증 1 + 목록 1 (행 수와 무관, N+1 없음)
    calls.clear()
    ok(get(client, f"/api/restaurants/{rid}"))
    assert len(calls) == 2                      # 인증 1 + 상세 1 (후기 집계·스크랩·내 후기 포함)


def test_explain_list_query_on_synthetic_volume(api, capsys):
    """참고용: 가상 음식점 2,000곳(공개 약 1/4)·후기 3,000개에서 목록 SQL의 실행 계획과 시간을 본다."""
    _, conn = api
    q(conn, """
        INSERT INTO public.restaurants (source_kind, source_record_id, category_code, name, latitude, longitude,
            distance_m, walk_minutes, business_status, verification_result, source_status_code,
            source_detail_status_code, visibility, source_collected_at)
        SELECT 'SEOUL_GENERAL', 'API-EXPLAIN-' || g,
               (ARRAY['KOREAN','CHINESE','JAPANESE','WESTERN','SNACK','CAFE','GROUP_DINING','ETC'])[1 + g % 8],
               '가상식당' || g, 37.48, 126.88, g % 1001, GREATEST(1, CEIL((g % 1001) / 67.0))::int,
               CASE WHEN g % 4 = 0 THEN 'LICENSE_ACTIVE' ELSE 'UNVERIFIED' END,
               CASE WHEN g % 4 = 0 THEN 'LICENSE_DIRECT' END,
               CASE WHEN g % 4 = 0 THEN '01' END,
               CASE WHEN g % 4 = 0 THEN '01' END,
               CASE WHEN g % 4 = 0 THEN 'VISIBLE' ELSE 'HIDDEN' END, '2026-10-05'
        FROM generate_series(1, 2000) AS g;
        INSERT INTO public.restaurant_reviews (restaurant_id, member_id, rating, content)
        SELECT r.restaurant_id, m.member_id, 1 + (r.restaurant_id + m.member_id) % 5, '가상 후기'
        FROM public.restaurants r CROSS JOIN (VALUES (1), (2), (3)) AS m(member_id)
        WHERE r.restaurant_id % 2 = 0;
        ANALYZE public.restaurants; ANALYZE public.restaurant_reviews;
    """)
    from app.repositories import restaurant_repository

    class ExplainCursor:
        def __init__(self, cur):
            self.cur, self.plan = cur, []

        def execute(self, sql, params):
            self.cur.execute("EXPLAIN (ANALYZE, BUFFERS) " + sql, params)
            self.plan = [row[0] for row in self.cur.fetchall()]

        def fetchall(self):
            return [{"total": 0, "restaurant_id": None}]

    plans = {}
    with conn.cursor() as cur:
        for sort in ("distance", "rating"):
            explain = ExplainCursor(cur)
            restaurant_repository.list_restaurants(explain, 1, "식당1", "KOREAN" if sort == "rating" else None,
                                                   sort, 1, 20)
            plans[sort] = explain.plan
    started = time.perf_counter()
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        total, rows = restaurant_repository.list_restaurants(cur, 1, None, None, "rating", 1, 20)
    elapsed_ms = (time.perf_counter() - started) * 1000
    assert total == 500 and len(rows) == 20
    with capsys.disabled():
        for sort, plan in plans.items():
            print(f"\n[EXPLAIN ANALYZE sort={sort}]\n" + "\n".join(plan))
        print(f"[참고: 노트북 로컬 Docker] 공개 500곳 rating 정렬 1페이지 {elapsed_ms:.1f}ms")
