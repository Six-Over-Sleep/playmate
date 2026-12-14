"""맛집 API 요청·응답 Schema 검증 (Issue #228). DB·Router 없이 Pydantic 모델만 검사한다."""

from datetime import datetime
from urllib.parse import quote, unquote, urlsplit

import pytest
from pydantic import ValidationError

from app.schemas import restaurant as schema
from app.schemas.restaurant import (
    MyRestaurantScrapItem,
    RestaurantDetail,
    RestaurantListQuery,
    RestaurantReview,
    RestaurantSummary,
    ReviewCreateRequest,
    ReviewDeleteResponse,
    ReviewUpdateRequest,
    map_search_region,
    map_search_url,
)


# -- 후기 작성: 별점 ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("rating", [1, 2, 3, 4, 5])
def test_rating_accepts_integers_1_to_5(rating):
    assert ReviewCreateRequest(rating=rating, content="맛있어요").rating == rating


@pytest.mark.parametrize("rating", [0, 6, -1, 4.5, 5.0, True, False, "5", None])
def test_rating_rejects_out_of_range_and_wrong_types(rating):
    with pytest.raises(ValidationError):
        ReviewCreateRequest(rating=rating, content="맛있어요")


def test_rating_rejected_from_json_float_and_bool():
    for body in ('{"rating": 4.0, "content": "a"}', '{"rating": true, "content": "a"}', '{"rating": "4", "content": "a"}'):
        with pytest.raises(ValidationError):
            ReviewCreateRequest.model_validate_json(body)


# -- 후기 작성: 본문 ------------------------------------------------------------------------------------------------
def test_content_is_trimmed():
    assert ReviewCreateRequest(rating=3, content="  \n 국밥 최고\t ").content == "국밥 최고"


@pytest.mark.parametrize("content", ["", " ", "   \n\t  ", "　"])
def test_content_rejects_empty_or_whitespace_only(content):
    with pytest.raises(ValidationError):
        ReviewCreateRequest(rating=3, content=content)


def test_content_length_is_counted_after_trimming():
    assert len(ReviewCreateRequest(rating=3, content="가" * 500).content) == 500
    assert len(ReviewCreateRequest(rating=3, content="  " + "가" * 500 + "  ").content) == 500
    with pytest.raises(ValidationError):
        ReviewCreateRequest(rating=3, content="가" * 501)


def test_content_must_be_string_and_extra_fields_rejected():
    with pytest.raises(ValidationError):
        ReviewCreateRequest(rating=3, content=123)
    with pytest.raises(ValidationError):
        ReviewCreateRequest(rating=3, content="좋아요", member_id=9)   # 작성자는 세션에서만 정한다
    with pytest.raises(ValidationError):
        ReviewCreateRequest(rating=3)


# -- 후기 수정(PATCH) -----------------------------------------------------------------------------------------------
def test_patch_accepts_partial_changes():
    assert ReviewUpdateRequest(rating=4).changes() == {"rating": 4}
    assert ReviewUpdateRequest(content=" 다시 와도 좋아요 ").changes() == {"content": "다시 와도 좋아요"}
    assert ReviewUpdateRequest(rating=2, content="별로").changes() == {"rating": 2, "content": "별로"}


def test_patch_requires_at_least_one_field():
    with pytest.raises(ValidationError):
        ReviewUpdateRequest()
    with pytest.raises(ValidationError):
        ReviewUpdateRequest.model_validate_json("{}")


@pytest.mark.parametrize("body", ['{"rating": null}', '{"content": null}', '{"rating": 3, "content": null}'])
def test_patch_rejects_explicit_null(body):
    with pytest.raises(ValidationError):
        ReviewUpdateRequest.model_validate_json(body)


@pytest.mark.parametrize("body", [
    {"rating": 0}, {"rating": 6}, {"rating": 3.5}, {"rating": True}, {"content": "   "}, {"content": "a" * 501},
    {"rating": 3, "member_id": 1},
])
def test_patch_applies_same_value_rules(body):
    with pytest.raises(ValidationError):
        ReviewUpdateRequest(**body)


@pytest.mark.parametrize("content", ["맛있\x00어요", "\x00", " \x00 ", "\x00끝", "가" * 499 + "\x00"])
def test_nul_content_is_rejected_not_removed_on_create_and_patch(content):
    # NUL(U+0000)은 지우고 저장하지 않고 명시적으로 거부한다 (PostgreSQL 문자열에 저장할 수 없다)
    for build in (lambda: ReviewCreateRequest(rating=3, content=content),
                  lambda: ReviewUpdateRequest(content=content),
                  lambda: ReviewUpdateRequest(rating=3, content=content)):
        with pytest.raises(ValidationError) as error:
            build()
        assert [item["loc"] for item in error.value.errors()] == [("content",)]
    with pytest.raises(ValidationError):                  # JSON 이스케이프(\u0000)로 보내도 같다
        ReviewCreateRequest.model_validate_json('{"rating": 3, "content": "a\\u0000b"}')


def test_unicode_content_and_patch_rules_are_unchanged_by_nul_check():
    assert ReviewCreateRequest(rating=3, content="  국밥 🍲 é\n둘째 줄 ").content == "국밥 🍲 é\n둘째 줄"
    assert ReviewUpdateRequest(rating=4).changes() == {"rating": 4}          # 보내지 않은 본문은 검사하지 않는다
    with pytest.raises(ValidationError):
        ReviewUpdateRequest.model_validate_json('{"content": null}')


# -- 목록 조회 조건 -------------------------------------------------------------------------------------------------
def test_list_query_defaults():
    query = RestaurantListQuery()
    assert (query.q, query.category, query.sort, query.page, query.page_size) == (None, None, "distance", 1, 20)


@pytest.mark.parametrize("sort", ["distance", "rating", "reviews"])
def test_list_query_allowed_sorts(sort):
    assert RestaurantListQuery(sort=sort).sort == sort


@pytest.mark.parametrize("sort", ["name", "DISTANCE", "rating_avg", "", "latest"])
def test_list_query_rejects_unknown_sort(sort):
    with pytest.raises(ValidationError):
        RestaurantListQuery(sort=sort)


def test_list_query_categories_are_the_eight_codes():
    assert set(schema.RestaurantCategoryCode.__args__) == {
        "KOREAN", "CHINESE", "JAPANESE", "WESTERN", "SNACK", "CAFE", "GROUP_DINING", "ETC"}
    assert RestaurantListQuery(category="CAFE").category == "CAFE"
    for bad in ("cafe", "DESSERT", "", "한식"):
        with pytest.raises(ValidationError):
            RestaurantListQuery(category=bad)


@pytest.mark.parametrize("page,page_size", [(0, 20), (-1, 20), (1, 0), (1, 51), (1.5, 20), (1, True)])
def test_list_query_rejects_bad_paging(page, page_size):
    with pytest.raises(ValidationError):
        RestaurantListQuery(page=page, page_size=page_size)


def test_list_query_paging_bounds():
    assert RestaurantListQuery(page=3, page_size=50).page_size == 50
    assert RestaurantListQuery(page_size=1).page_size == 1


def test_list_query_search_is_trimmed_and_limited():
    assert RestaurantListQuery(q="  국밥 ").q == "국밥"
    assert RestaurantListQuery(q="   ").q is None
    assert RestaurantListQuery(q="가" * 50).q == "가" * 50
    with pytest.raises(ValidationError):
        RestaurantListQuery(q="가" * 51)


def test_review_and_scrap_page_size_defaults():
    assert schema.PageQuery().page_size == schema.REVIEW_PAGE_SIZE_DEFAULT == 10
    assert schema.SCRAP_PAGE_SIZE_DEFAULT == 10


# -- 응답 계약 ------------------------------------------------------------------------------------------------------
EXTERNAL_FIELDS = {"kakao_rating", "kakao_review_count", "source_rating", "source_review_count", "image_url",
                   "images", "photos", "external_review_id", "review_source", "main_image_url",
                   "source_kind", "source_record_id", "lot_address", "kakao_place_id"}


def test_responses_have_no_external_rating_review_or_image_fields():
    for model in (RestaurantSummary, RestaurantDetail, RestaurantReview, MyRestaurantScrapItem):
        assert not set(model.model_fields) & EXTERNAL_FIELDS, model.__name__


def test_summary_and_detail_field_contract():
    assert list(RestaurantSummary.model_fields) == [
        "restaurant_id", "name", "category_code", "category_name", "road_address", "latitude", "longitude", "distance_m", "walk_minutes",
        "price_range", "recommended_menu", "rating_avg", "review_count", "business_status", "kakao_place_url",
        "map_search_url", "scrapped_by_me"]
    assert set(RestaurantDetail.model_fields) - set(RestaurantSummary.model_fields) == {
        "business_hours", "source_collected_at", "my_review"}


def summary(**over):
    base = dict(restaurant_id=1, name="국밥집", category_code="KOREAN", category_name="한식", road_address=None,
                latitude=37.48, longitude=126.88, distance_m=280, walk_minutes=5, price_range=None, recommended_menu=None, rating_avg=None,
                review_count=0, business_status="LICENSE_ACTIVE", kakao_place_url=None,
                map_search_url=map_search_url("국밥집", None, None),
                scrapped_by_me=False)
    base.update(over)
    return base


def test_no_reviews_means_null_average_and_zero_count():
    item = RestaurantSummary(**summary())
    assert (item.rating_avg, item.review_count) == (None, 0)
    assert item.model_dump()["rating_avg"] is None
    with pytest.raises(ValidationError):
        RestaurantSummary(**summary(review_count=-1))
    with pytest.raises(ValidationError):
        RestaurantSummary(**summary(rating_avg=5.5))


def test_nullable_detail_strings_and_my_review():
    detail = RestaurantDetail(**summary(), business_hours=None,
                              source_collected_at=datetime(2026, 10, 5, 12), my_review=None)
    dumped = detail.model_dump()
    assert dumped["price_range"] is None and dumped["recommended_menu"] is None and dumped["business_hours"] is None
    assert dumped["my_review"] is None


def test_withdrawn_author_shape():
    review = RestaurantReview(review_id=1, rating=4, content="좋아요", author_id=None, author_name="탈퇴한 사용자",
                              author_avatar_url=None, is_owner=False, created_at=datetime(2026, 12, 1),
                              updated_at=datetime(2026, 12, 1))
    assert (review.author_id, review.author_avatar_url, review.author_name) == (None, None, "탈퇴한 사용자")


def test_delete_response_after_last_review():
    response = ReviewDeleteResponse(review_id=7, rating_avg=None, review_count=0)
    assert response.model_dump() == {"review_id": 7, "rating_avg": None, "review_count": 0}


def test_my_scrap_item_type_and_availability():
    item = MyRestaurantScrapItem(restaurant_id=1, name="카페", category_code="CAFE", category_name="카페",
                                 walk_minutes=3, rating_avg=None, review_count=0, business_status="CLOSED",
                                 is_available=False, scrapped_at=datetime(2026, 12, 1))
    assert item.item_type == "RESTAURANT" and item.is_available is False


@pytest.mark.parametrize(("road", "lot", "expected"), [
    # 형식을 알 수 없는 주소에서는 지역명을 짐작하지 않고 상호명만 쓴다
    (" 도로명 1 ", "지번 2", "국밥집"),
    (None, " 지번 2 ", "국밥집"),
    (" \t", "지번 2", "국밥집"),
    (None, None, "국밥집"),
])
def test_map_search_address_priority(road, lot, expected):
    segment = urlsplit(map_search_url("국밥집", road, lot)).path.split("/")[-1]
    assert unquote(segment) == expected


GASAN_ROAD = "서울특별시 금천구 가산디지털1로 88, IT프리미어타워 지상1층 104호 (가산동)"
GASAN_LOT = "서울특별시 금천구 가산동 345-50 IT프리미어타워 104호"


@pytest.mark.parametrize(("road", "lot", "expected"), [
    # 1) 지번주소의 법정동이 우선이다
    (GASAN_ROAD, GASAN_LOT, "가산동"),
    ("서울특별시 금천구 범안로17길 15 (독산동)", "서울특별시 금천구 독산동 331-30", "독산동"),
    # 지번과 도로명 참고항목이 다르면 지번을 쓴다(실제 원본 21건)
    ("서울특별시 구로구 오류로 20, 114호 (오류동)", "서울특별시 구로구 천왕동 14-78", "천왕동"),
    (None, "서울특별시 금천구 가산동 산 12-3", "가산동"),
    (None, "서울특별시 종로구 종로1가 12 지하1층", "종로1가"),
    (None, "서울특별시 종로구 세종로 81-3 세종문화회관 2층", "세종로"),
    (None, "서울특별시 중구 충무로3가", "충무로3가"),
    (None, "서울특별시  금천구\t가산동   345-50", "가산동"),
    # 2) 지번이 없거나 형식 밖이면 도로명 맨 끝 괄호(참고항목)의 첫 값
    (GASAN_ROAD, None, "가산동"),
    ("서울특별시 금천구 두산로 35 (독산동,(두산길54))", None, "독산동"),
    ("서울특별시 금천구 가산디지털2로 14, 101,102호 (가산동, 대륭테크노타운12차)", None, "가산동"),
    ("서울특별시 금천구 가산디지털1로 25 (가산동)", "서울특별시 노원구 상계동 . 6구역44블럭1롯트", "가산동"),
    ("가산디지털1로 25 (가산동)", None, "가산동"),
    # 건물명·층·호수 안의 "…동"·괄호는 법정동으로 쓰지 않는다
    (None, "서울특별시 금천구 가산디지털1로 88", "금천구"),
    (None, "서울특별시 금천구 101동 1층", "금천구"),
    ("서울특별시 용산구 한강대로38길 35, 태승빌딩(의류상가) 2층 202호", None, "용산구"),
    ("서울특별시 구로구 디지털로26길 38, G-Tower 지하1층 B241호 (1층 116호)호", None, "구로구"),
    ("서울특별시 강동구 고덕로 353, 고덕그라시움(상가1동) 2층 (101동)", None, "강동구"),
    ("서울특별시 금천구 독산로 14, 지상1층 (104)호", None, "금천구"),
    ("서울특별시 강동구 고덕로 353, 2층 243호 고덕그라시움(상가1동)", None, "강동구"),
    ("서울특별시 금천구 가산디지털1로 25 (가산동) 1층", None, "금천구"),
    ("서울특별시 동작구 현충로 52 ((7-2)지상1층 나동)", None, "동작구"),
    # 3) 자치구도 확인할 수 없으면 빈 지역명(상호명만)
    (None, "서울특별시 구로구 5-0", "구로구"),
    ("가산디지털1로 25, 1층", "금천구 가산동 1", ""),
    (None, "경기도 부천시 원미구 역곡동 122-1", ""),
    ("(가산동)", None, ""),
    (None, None, ""),
])
def test_map_search_region_prefers_legal_dong_then_gu(road, lot, expected):
    assert map_search_region(road, lot) == expected
    segment = urlsplit(map_search_url("가게", road, lot)).path.split("/")[-1]
    assert unquote(segment) == (f"가게 {expected}" if expected else "가게")


@pytest.mark.parametrize(("name", "road", "lot", "keyword"), [
    # 7-6 대표 음식점 5곳(실제 원본 주소)
    ("카페 여유, 로그", "서울특별시 금천구 가산디지털2로 14, 101,102호 (가산동, 대륭테크노타운12차)",
     "서울특별시 금천구 가산동 327-32 대륭테크노타운12차 101,102호", "카페 여유, 로그 가산동"),
    ("우림정", "서울특별시 금천구 두산로 35 (독산동,(두산길54))", "서울특별시 금천구 독산동 302-16 (두산길54)",
     "우림정 독산동"),
    ("스시 긴가", "서울특별시 금천구 가산디지털1로 100, 골드타워 2층 206호 (가산동)",
     "서울특별시 금천구 가산동 345-2 206호", "스시 긴가 가산동"),
    ("최고당돈가스 가산디지털점", GASAN_ROAD, GASAN_LOT, "최고당돈가스 가산디지털점 가산동"),
    ("정수장", "서울특별시 금천구 범안로17길 15 (독산동)", "서울특별시 금천구 독산동 331-30", "정수장 독산동"),
    # 상호명의 쉼표·공백·예약문자는 지우지 않고 한 번만 인코딩한다
    (" A&B/카페 #1, 2호점? ", None, "서울특별시 금천구 독산동 1", "A&B/카페 #1, 2호점? 독산동"),
])
def test_map_search_keyword_keeps_name_and_adds_region(name, road, lot, keyword):
    parts = urlsplit(map_search_url(name, road, lot))
    assert (parts.scheme, parts.netloc, parts.query, parts.fragment) == ("https", "map.kakao.com", "", "")
    prefix, segment = parts.path.rsplit("/", 1)
    assert prefix == "/link/search"
    assert segment == quote(keyword, safe="", encoding="utf-8")
    assert unquote(segment) == keyword and "%25" not in segment


def test_map_search_region_keeps_display_address():
    from app.services.restaurant_service import _to_summary

    road = "서울특별시 금천구 가산디지털1로 25, 1층 (가산동)"
    lot = "서울특별시 금천구 가산동 345-19 가산 하우스디 와이즈타워"
    row = {"restaurant_id": 1, "name": "가게", "category_code": "KOREAN", "category_name": "한식",
           "road_address": road, "lot_address": lot, "distance_m": 10, "walk_minutes": 1, "price_range": None,
           "recommended_menu": None, "rating_avg": None, "review_count": 0, "business_status": "LICENSE_ACTIVE",
           "latitude": 37.48, "longitude": 126.88, "scrapped_by_me": False}
    summary = _to_summary(row)
    assert (summary["latitude"], summary["longitude"]) == (37.48, 126.88)
    assert summary["road_address"] == road
    assert summary["kakao_place_url"] is None
    assert unquote(urlsplit(summary["map_search_url"]).path) == "/link/search/가게 가산동"


def test_map_search_encodes_one_segment_and_keeps_fixed_origin():
    name = "//other.example/../가게 #?%&+=%2F"
    parts = urlsplit(map_search_url(name, None, None))
    assert (parts.scheme, parts.netloc, parts.query, parts.fragment) == ("https", "map.kakao.com", "", "")
    prefix, segment = parts.path.rsplit("/", 1)
    assert prefix == "/link/search"
    assert unquote(segment) == name
    assert "%2F" in segment and "%20" in segment and "%252F" in segment
    assert "%23%3F%25%26%2B%3D" in segment
    assert urlsplit(map_search_url("..", None, None)).path == "/link/search/..%20"


def test_openapi_restaurant_routes_and_map_contract():
    from app.main import app

    document = app.openapi()
    methods = {path: set(operations) for path, operations in document["paths"].items()
               if path.startswith("/api/restaurants")}
    root = "/api/restaurants"
    detail = root + "/{restaurant_id}"
    assert methods == {
        root: {"get"}, root + "/categories": {"get"}, root + "/scraps": {"get"}, detail: {"get"},
        detail + "/reviews": {"get", "post"}, detail + "/reviews/{review_id}": {"patch", "delete"},
        detail + "/scrap": {"put", "delete"},
    }
    schemas = document["components"]["schemas"]
    for name in ("RestaurantSummary", "RestaurantDetail"):
        fields = schemas[name]["properties"]
        assert fields["map_search_url"]["type"] == "string"
        assert {option["type"] for option in fields["kakao_place_url"]["anyOf"]} == {"string", "null"}
        assert {"kakao_place_url", "map_search_url"} <= set(schemas[name]["required"])
        assert not EXTERNAL_FIELDS.intersection(fields)
    for name in ("MyRestaurantScrapItem", "RestaurantReview"):
        assert "map_search_url" not in schemas[name]["properties"]
