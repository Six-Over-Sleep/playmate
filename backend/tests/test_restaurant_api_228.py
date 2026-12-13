"""맛집 조회 API의 DB 없는 검증 (Issue #228).

검색 패턴 이스케이프, 고정 정렬 매핑, 공개 조건 SQL, 인증·입력 검증(DB 접속 전 단계)을 본다.
실제 SQL·집계·공개 조건 동작은 tests/integration/test_postgres_restaurant_api_228.py에서 PostgreSQL로 확인한다.
"""

import typing

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.repositories import restaurant_repository as repo
from app.schemas.restaurant import RestaurantSort


@pytest.mark.parametrize("keyword, pattern", [
    ("국밥", "%국밥%"),
    ("100%", "%100\\%%"),
    ("a_b", "%a\\_b%"),
    ("역\\슬래시", "%역\\\\슬래시%"),
    ("' OR 1=1 --", "%' OR 1=1 --%"),          # 따옴표는 파라미터 바인딩이 처리하므로 그대로
])
def test_like_pattern_escapes_wildcards(keyword, pattern):
    assert repo.like_pattern(keyword) == pattern


def test_order_by_is_fixed_mapping_for_contract_sorts():
    assert set(repo.ORDER_BY) == set(typing.get_args(RestaurantSort))
    assert repo.ORDER_BY["distance"] == "f.distance_m ASC, f.restaurant_id ASC"
    assert repo.ORDER_BY["rating"] == ("f.rating_avg DESC NULLS LAST, f.review_count DESC, "
                                       "f.distance_m ASC, f.restaurant_id ASC")
    assert repo.ORDER_BY["reviews"] == ("f.review_count DESC, f.rating_avg DESC NULLS LAST, "
                                        "f.distance_m ASC, f.restaurant_id ASC")
    for order_by in repo.ORDER_BY.values():
        assert order_by.endswith("f.restaurant_id ASC")      # 모든 정렬의 최종 동점 처리
    with pytest.raises(KeyError):
        repo.list_restaurants(None, 1, None, None, "price", 1, 20)


def test_public_condition_requires_visible_and_license_active():
    assert repo.PUBLIC_CONDITION == "r.visibility = 'VISIBLE' AND r.business_status = 'LICENSE_ACTIVE'"


@pytest.mark.parametrize("path", ["/api/restaurants", "/api/restaurants/categories", "/api/restaurants/1"])
def test_endpoints_return_401_without_session(path):
    with TestClient(app) as client:
        response = client.get(path)
    assert response.status_code == 401 and response.json() == {"detail": "로그인이 필요합니다."}


@pytest.mark.parametrize("query", ["category=DESSERT", "sort=price", "page=0", "page_size=51", "q=" + "가" * 51])
def test_invalid_list_query_is_422_before_db(client, query):
    # conftest의 client는 인증만 대체한다. DB(가짜 주소)에 닿기 전에 422로 끝나야 한다.
    response = client.get(f"/api/restaurants?{query}")
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)


def test_search_too_long_after_strip_uses_fastapi_422_format(client):
    detail = client.get("/api/restaurants?q=" + "가" * 51).json()["detail"]
    assert detail[0]["loc"] == ["query", "q"] and "50자" in detail[0]["msg"]
