"""맛집 스크랩 API의 DB 없는 검증 (Issue #228, 5단계).

인증(401)·입력 검증(422)이 DB 접속 전에 끝나는지, Repository SQL이 복합 PK를 최종 방어선으로 쓰고(ON CONFLICT DO NOTHING)
회원 재확인이 FOR SHARE인지, Service의 잠금 순서(회원 → 음식점 → 스크랩)와 응답 형식을 본다.
실제 저장·멱등성·동시성·탈퇴 경합은 tests/integration/test_postgres_restaurant_scrap_228.py에서 PostgreSQL로 확인한다.
"""

from contextlib import contextmanager

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.main import app
from app.repositories import restaurant_repository as repo
from app.schemas.restaurant import PageQuery
from app.services import restaurant_service as service

SCRAP = "/api/restaurants/1/scrap"
SCRAPS = "/api/restaurants/scraps"


class FakeCursor:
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
@pytest.mark.parametrize("method, path", [("PUT", SCRAP), ("DELETE", SCRAP), ("GET", SCRAPS),
                                          ("GET", SCRAPS + "?page=0")])
def test_scrap_endpoints_return_401_without_session(method, path):
    with TestClient(app) as client:
        response = client.request(method, path)
    assert response.status_code == 401 and response.json() == {"detail": "로그인이 필요합니다."}


# ---------------------------------------------------------------- 입력 검증 (DB 접속 전 422) ----------------------
@pytest.mark.parametrize("query", ["page=0", "page_size=0", "page_size=51", "page=x"])
def test_invalid_scrap_page_query_is_422_before_db(client, query):
    response = client.get(f"{SCRAPS}?{query}")
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][0] == "query"


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
@pytest.mark.parametrize("bad_id", ["abc", "1.5", "scraps"])
def test_non_integer_restaurant_id_is_422(client, method, bad_id):
    response = client.request(method, f"/api/restaurants/{bad_id}/scrap")
    assert response.status_code == 422


# ---------------------------------------------------------------- Repository SQL --------------------------------
def test_insert_scrap_uses_primary_key_and_keeps_existing_row():
    cursor = FakeCursor(rows=[])
    assert repo.insert_scrap(cursor, 3, 7) is False                    # 충돌 → 아무것도 바꾸지 않음
    sql, params = cursor.calls[0]
    assert "ON CONFLICT ON CONSTRAINT pk_restaurant_scraps DO NOTHING" in sql
    assert "DO UPDATE" not in sql and "created_at" not in sql           # 기존 created_at을 건드리지 않는다
    assert params == (3, 7)
    assert repo.insert_scrap(FakeCursor(rows=[{"restaurant_id": 3}]), 3, 7) is True


def test_delete_scrap_is_scoped_to_member_and_restaurant():
    cursor = FakeCursor(rowcount=0)
    assert repo.delete_scrap(cursor, 3, 7) is False
    sql, params = cursor.calls[0]
    assert "WHERE restaurant_id = %s\n            AND member_id = %s" in sql and params == (3, 7)


def test_member_recheck_uses_for_share_not_key_share():
    cursor = FakeCursor(rows=[{"member_id": 7}])
    assert repo.lock_active_member(cursor, 7) is True
    sql = cursor.calls[0][0]
    # FOR KEY SHARE는 member_status만 바꾸는 UPDATE(FOR NO KEY UPDATE)와 충돌하지 않는다
    assert "member_status = 'ACTIVE'" in sql and sql.rstrip().endswith("FOR SHARE") and "KEY SHARE" not in sql
    assert repo.lock_active_member(FakeCursor(rows=[]), 7) is False


def test_restaurant_exists_ignores_public_condition():
    cursor = FakeCursor(rows=[{"?column?": 1}])
    assert repo.restaurant_exists(cursor, 3) is True
    assert "visibility" not in cursor.calls[0][0] and "FOR " not in cursor.calls[0][0]


def test_my_scraps_sql_reads_only_contract_fields():
    cursor = FakeCursor(rows=[{"total": 0, "restaurant_id": None}])
    assert repo.list_member_scraps(cursor, 7, 2, 10) == (0, [])
    sql, params = cursor.calls[0]
    assert params == {"member_id": 7, "limit": 10, "offset": 10}
    assert f"({repo.PUBLIC_CONDITION}) AS is_available" in sql
    assert "ORDER BY m.created_at DESC, m.restaurant_id DESC" in sql
    for hidden in ("road_address", "latitude", "longitude", "price_range", "recommended_menu", "business_hours",
                   "kakao_place_id", "source_kind", "source_record_id", "lot_address"):
        assert hidden not in sql                                         # 비공개 음식점 상세 정보를 읽지 않는다


# ---------------------------------------------------------------- Service 순서 ----------------------------------
def fake_db(monkeypatch, cursor):
    @contextmanager
    def db_cursor(**kwargs):
        cursor.mode = kwargs
        yield cursor

    monkeypatch.setattr(service, "db_cursor", db_cursor)


def record(monkeypatch, calls, results):
    for name, value in results.items():
        monkeypatch.setattr(repo, name, lambda *args, _n=name, _v=value: calls.append(_n) or _v)


def test_scrap_locks_member_then_restaurant_then_inserts(monkeypatch):
    cursor, calls = FakeCursor(), []
    fake_db(monkeypatch, cursor)
    record(monkeypatch, calls, {"lock_active_member": True, "lock_public_restaurant": True, "insert_scrap": False})
    assert service.scrap_restaurant(3, 7) == {"restaurant_id": 3, "scrapped_by_me": True}   # 이미 있어도 true
    assert calls == ["lock_active_member", "lock_public_restaurant", "insert_scrap"]
    assert cursor.mode == {"commit": True}


@pytest.mark.parametrize("member_ok, restaurant_ok, status, detail, expected_calls", [
    (False, True, 401, "로그인 세션이 만료되었습니다.", ["lock_active_member"]),
    (True, False, 404, "음식점을 찾을 수 없습니다.", ["lock_active_member", "lock_public_restaurant"]),
])
def test_scrap_rejections_stop_before_insert(monkeypatch, member_ok, restaurant_ok, status, detail, expected_calls):
    calls = []
    fake_db(monkeypatch, FakeCursor())
    record(monkeypatch, calls, {"lock_active_member": member_ok, "lock_public_restaurant": restaurant_ok,
                                "insert_scrap": True})
    with pytest.raises(HTTPException) as error:
        service.scrap_restaurant(3, 7)
    assert (error.value.status_code, error.value.detail) == (status, detail)
    assert calls == expected_calls


def test_unscrap_rechecks_member_then_existence_and_is_idempotent(monkeypatch):
    calls = []
    fake_db(monkeypatch, FakeCursor())
    record(monkeypatch, calls, {"lock_active_member": True, "restaurant_exists": True, "delete_scrap": False})
    assert service.unscrap_restaurant(3, 7) == {"restaurant_id": 3, "scrapped_by_me": False}   # 없어도 200
    assert calls == ["lock_active_member", "restaurant_exists", "delete_scrap"]   # 공개 조건 없음

    calls.clear()
    record(monkeypatch, calls, {"lock_active_member": True, "restaurant_exists": False, "delete_scrap": False})
    with pytest.raises(HTTPException) as error:
        service.unscrap_restaurant(3, 7)
    assert error.value.status_code == 404 and calls == ["lock_active_member", "restaurant_exists"]

    calls.clear()
    record(monkeypatch, calls, {"lock_active_member": False, "restaurant_exists": True, "delete_scrap": True})
    with pytest.raises(HTTPException) as error:
        service.unscrap_restaurant(3, 7)
    assert (error.value.status_code, error.value.detail) == (401, "로그인 세션이 만료되었습니다.")
    assert calls == ["lock_active_member"]                               # 탈퇴 회원은 아무것도 지우지 않는다


@pytest.mark.parametrize("name, args, first_write", [
    ("create_review", (3, 7, None), "insert_review"),
    ("update_review", (3, 9, 7, None), "lock_review"),
    ("delete_review", (3, 9, 7), "lock_review"),
])
def test_review_writes_recheck_member_before_restaurant(monkeypatch, name, args, first_write):
    """후기 쓰기도 회원 → 음식점 → 후기 순서다. 회원이 활동 중이 아니면 음식점·후기에 닿기 전에 401."""
    calls = []
    fake_db(monkeypatch, FakeCursor())
    record(monkeypatch, calls, {"lock_active_member": False, "lock_public_restaurant": True,
                                "insert_review": 1, "lock_review": {"member_id": 7}})
    with pytest.raises(HTTPException) as error:
        getattr(service, name)(*args)
    assert (error.value.status_code, error.value.detail) == (401, "로그인 세션이 만료되었습니다.")
    assert calls == ["lock_active_member"]

    calls.clear()
    record(monkeypatch, calls, {"lock_active_member": True, "lock_public_restaurant": False})
    with pytest.raises(HTTPException) as error:
        getattr(service, name)(*args)
    assert error.value.status_code == 404 and calls == ["lock_active_member", "lock_public_restaurant"]
    assert first_write not in calls


def test_my_scraps_response_shape(monkeypatch):
    cursor = FakeCursor()
    fake_db(monkeypatch, cursor)
    row = {"restaurant_id": 3, "name": "가", "category_code": "KOREAN", "category_name": "한식", "walk_minutes": 5,
           "rating_avg": None, "review_count": 0, "business_status": "CLOSED", "is_available": False,
           "scrapped_at": "2026-12-09T12:00:00"}
    monkeypatch.setattr(repo, "list_member_scraps", lambda *args: (11, [row]))
    body = service.list_my_scraps(7, PageQuery(page=2, page_size=10))
    assert body == {"items": [{"item_type": "RESTAURANT", **row}], "total": 11, "page": 2, "page_size": 10}
    assert cursor.mode == {"read_only": True}
