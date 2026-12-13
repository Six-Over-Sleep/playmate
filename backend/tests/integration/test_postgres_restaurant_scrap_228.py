"""맛집 스크랩 API(등록·취소·마이페이지 목록)를 실제 PostgreSQL과 HTTP 경로로 검증한다 (Issue #228, 5단계).

PLAYMATE_LOCAL_TEST_DB_URL(로컬 + DB 이름에 test)이 있을 때만 실행한다. 공용·운영 DB는 쓰지 않는다.
새 임시 데이터베이스(restaurant_scrap_test_<무작위>)에 가상 회원·071과, 기존 회원 탈퇴(member_service.withdraw_member)가
쓰는 테이블의 최소 컬럼만 만든다. 탈퇴 코드는 수정하지 않고 그대로 호출해 탈퇴와 스크랩 등록의 경합을 확인한다.
members.discord_id에는 운영(000_baseline_schema.sql)과 같은 UNIQUE 인덱스를 둔다: 탈퇴 UPDATE가 키 컬럼을 바꾸는지가
행 잠금 모드(FOR UPDATE / FOR NO KEY UPDATE)를 정하므로 잠금 검증이 운영과 같아야 한다.

동시성 검증은 4단계와 같이 Event로 한 요청을 멈추고 pg_stat_activity의 잠금 대기를 확인한 뒤 풀어 준다 (sleep 순서 가정 없음).
"""

import itertools
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlsplit, urlunsplit

import psycopg2
import pytest
from fastapi.testclient import TestClient

from backend.tests.integration.test_postgres_restaurant_api_228 import MIGRATION, NOT_FOUND, q, restaurant, review
from backend.tests.integration.test_postgres_restaurant_review_228 import (
    HUGE_PAGES,
    TIMEOUT,
    Pause,
    assert_no_open_transactions,
    call,
    closure_rows,
    fresh_call,
    import_rows,
    imported_restaurant,
    wait_for_lock_wait,
)
from backend.tests.session_auth import session_headers
from database.scripts.import_restaurants import connect_local_test_db
from tests.local_test_db import require_local_test_db_url

# withdraw_member가 읽고 쓰는 members 컬럼 + get_current_member_id가 읽는 session_version
MEMBERS = """
CREATE TABLE public.members (
    member_id BIGINT PRIMARY KEY,
    discord_id VARCHAR(30) NOT NULL,
    nickname VARCHAR(50),
    profile_image_url VARCHAR(500),
    member_status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE',
    session_version INTEGER NOT NULL DEFAULT 0,
    role_code VARCHAR(20) DEFAULT 'USER',
    course VARCHAR(100),
    cohort INTEGER,
    external_dm_opt_in BOOLEAN,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX uq_members_discord_id ON public.members (discord_id);
INSERT INTO public.members (member_id, discord_id, nickname, profile_image_url, member_status) VALUES
    (1, '1001', '민혁', '/uploads/avatars/1.png', 'ACTIVE'),
    (2, '1002', '효원', NULL, 'ACTIVE'),
    (3, '1003', '세번째', NULL, 'ACTIVE'),
    (4, '1004', '떠난회원', NULL, 'WITHDRAWN');
"""
# withdraw_member가 정리하는 테이블 (운영 스키마 중 탈퇴 SQL이 쓰는 컬럼만)
WITHDRAWAL_TABLES = """
CREATE TABLE public.posts (post_id BIGINT PRIMARY KEY, author_member_id BIGINT REFERENCES public.members,
                           post_status VARCHAR(20), updated_at TIMESTAMP);
CREATE TABLE public.recruits (recruit_id BIGINT PRIMARY KEY, post_id BIGINT REFERENCES public.posts,
                              state VARCHAR(20), updated_at TIMESTAMP);
CREATE TABLE public.recruit_members (recruit_id BIGINT, member_id BIGINT, role VARCHAR(20));
CREATE TABLE public.member_enrollments (enrollment_id BIGINT PRIMARY KEY, member_id BIGINT REFERENCES public.members);
CREATE TABLE public.enrollment_verifications (verification_id BIGINT PRIMARY KEY,
                                              enrollment_id BIGINT REFERENCES public.member_enrollments);
CREATE TABLE public.member_career_specs (member_id BIGINT PRIMARY KEY REFERENCES public.members);
CREATE TABLE public.notifications (notification_id BIGINT PRIMARY KEY, receiver_member_id BIGINT, actor_member_id BIGINT);
CREATE TABLE public.user_notifications (notification_id BIGINT PRIMARY KEY, receiver_member_id BIGINT, actor_member_id BIGINT);
CREATE TABLE public.post_reactions (post_id BIGINT, member_id BIGINT, reaction_type VARCHAR(20));
"""
SCRAP_ITEM_KEYS = {"item_type", "restaurant_id", "name", "category_code", "category_name", "walk_minutes",
                   "rating_avg", "review_count", "business_status", "is_available", "scrapped_at"}
SESSION_EXPIRED = {"detail": "로그인 세션이 만료되었습니다."}


@pytest.fixture
def ctx(monkeypatch, tmp_path):
    base = require_local_test_db_url()
    name = f"restaurant_073_test_{secrets.token_hex(4)}"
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
            cur.execute(WITHDRAWAL_TABLES)
            cur.execute(MIGRATION)
        db_connect.close_pool()
        for key, value in {
            "DB_HOST": target.hostname, "DB_PORT": str(target.port or 5432),
            "DB_USER": unquote(target.username or "postgres"), "DB_PASSWORD": unquote(target.password or "unused"),
            "DB_NAME": name, "DB_SSLMODE": "disable", "APP_ENV": "test",
            "DB_POOL_MAX_CONNECTIONS": "4", "DB_POOL_WAIT_SECONDS": "5",
        }.items():
            monkeypatch.setenv(key, value)

        from app.main import app

        with TestClient(app) as client:
            yield {"client": client, "conn": conn, "url": url, "app": app, "tmp_path": tmp_path}
    finally:
        db_connect.close_pool()
        conn.close()
        with admin.cursor() as cur:
            cur.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            cur.execute("SELECT COUNT(*) FROM pg_database WHERE datname = %s", (name,))
            assert cur.fetchone()[0] == 0
        admin.close()


# ---------------------------------------------------------------- 도우미 ---------------------------------------
def scrap_path(rid):
    return f"/api/restaurants/{rid}/scrap"


def ok(response, expected=200):
    assert response.status_code == expected, response.text
    return response.json()


def scraps(conn, member=None, rid=None):
    """(restaurant_id, member_id, created_at) 목록."""
    sql = "SELECT restaurant_id, member_id, created_at FROM public.restaurant_scraps WHERE TRUE"
    params = []
    if member is not None:
        sql += " AND member_id = %s"
        params.append(member)
    if rid is not None:
        sql += " AND restaurant_id = %s"
        params.append(rid)
    return q(conn, sql + " ORDER BY 1, 2", tuple(params))


def my_scraps(client, member=1, **params):
    return ok(call(client, "GET", "/api/restaurants/scraps", member, **params))


def set_scrapped_at(conn, rid, member, at):
    q(conn, "UPDATE public.restaurant_scraps SET created_at = %s WHERE restaurant_id = %s AND member_id = %s",
      (at, rid, member))


class PauseBefore:
    """Repository 함수를 실행하기 직전에 첫 호출만 멈춘다 (인증은 통과했고 쓰기 트랜잭션은 아직 잠금 전)."""

    def __init__(self, monkeypatch, module, name):
        self.reached = threading.Event()
        self.release = threading.Event()
        original = getattr(module, name)
        calls = itertools.count()

        def paused(*args, **kwargs):
            if next(calls) == 0:
                self.reached.set()
                assert self.release.wait(TIMEOUT), "멈춘 요청을 풀어 주지 않았음"
            return original(*args, **kwargs)

        monkeypatch.setattr(module, name, paused)

    def wait_reached(self):
        assert self.reached.wait(TIMEOUT), "멈출 지점에 도달하지 못함"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release.set()


def withdraw(member):
    from app.services import member_service

    return member_service.withdraw_member(member, str(1000 + member))


# ---------------------------------------------------------------- A. 등록 ----------------------------------------
def test_put_registers_once_and_repeats_are_idempotent(ctx):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "스크랩식당")
    assert ok(call(client, "PUT", scrap_path(rid))) == {"restaurant_id": rid, "scrapped_by_me": True}
    assert [(r, m) for r, m, _ in scraps(conn)] == [(rid, 1)]                  # 세션 회원으로 저장
    set_scrapped_at(conn, rid, 1, "2026-12-01 09:00:00")
    for _ in range(3):                                                          # 토글이 아니다
        assert ok(call(client, "PUT", scrap_path(rid))) == {"restaurant_id": rid, "scrapped_by_me": True}
    assert [(r, m, str(at)) for r, m, at in scraps(conn)] == [(rid, 1, "2026-12-01 09:00:00")]   # created_at 유지
    ok(call(client, "PUT", scrap_path(rid), member=2))                          # 다른 회원은 별도 행
    assert [(r, m) for r, m, _ in scraps(conn)] == [(rid, 1), (rid, 2)]


@pytest.mark.parametrize("over", [
    dict(visibility="HIDDEN"),
    dict(business_status="CLOSED", visibility="HIDDEN"),
    dict(business_status="UNVERIFIED", visibility="HIDDEN"),
    dict(business_status="UNVERIFIED", visibility="VISIBLE"),
])
def test_put_on_non_public_restaurant_is_404(ctx, over):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "비공개", **over)
    response = call(client, "PUT", scrap_path(rid))
    assert response.status_code == 404 and response.json() == NOT_FOUND
    assert scraps(conn) == []


@pytest.mark.parametrize("rid", [987654, 0, -1, 10 ** 20])
def test_missing_or_out_of_range_restaurant_is_404(ctx, rid):
    client = ctx["client"]
    for method in ("PUT", "DELETE"):
        response = call(client, method, scrap_path(rid))
        assert response.status_code == 404 and response.json() == NOT_FOUND, (method, response.text)


def test_unauthenticated_forged_and_withdrawn_sessions_are_401(ctx):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "인증")
    for method, path in (("PUT", scrap_path(rid)), ("DELETE", scrap_path(rid)), ("GET", "/api/restaurants/scraps")):
        assert call(client, method, path, member=None).status_code == 401
        for headers in (session_headers(1, "9999"), session_headers(4, "1004"), {"Cookie": "playmate_session=x"}):
            client.cookies.clear()
            assert client.request(method, path, headers=headers).status_code == 401
    assert scraps(conn) == []


# ---------------------------------------------------------------- B. 취소 ----------------------------------------
def test_delete_removes_only_own_row_and_is_idempotent(ctx):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "취소식당")
    review(conn, rid, 1, 4, "내 후기")
    ok(call(client, "PUT", scrap_path(rid)))
    ok(call(client, "PUT", scrap_path(rid), member=2))
    for _ in range(2):                                                          # 반복 취소도 200
        assert ok(call(client, "DELETE", scrap_path(rid))) == {"restaurant_id": rid, "scrapped_by_me": False}
    assert [(r, m) for r, m, _ in scraps(conn)] == [(rid, 2)]                  # 다른 회원 스크랩 보존
    assert q(conn, "SELECT COUNT(*) FROM public.restaurants WHERE restaurant_id = %s", (rid,)) == [(1,)]
    assert q(conn, "SELECT rating, content FROM public.restaurant_reviews") == [(4, "내 후기")]
    ok(call(client, "PUT", scrap_path(rid)))                                    # 취소 후 다시 등록
    assert [(r, m) for r, m, _ in scraps(conn)] == [(rid, 1), (rid, 2)]


@pytest.mark.parametrize("over", [
    dict(visibility="HIDDEN"),
    dict(business_status="CLOSED", visibility="HIDDEN"),
    dict(business_status="UNVERIFIED", visibility="VISIBLE"),
])
def test_existing_scrap_on_non_public_restaurant_can_be_removed(ctx, over):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "숨김식당", **over)
    q(conn, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id) VALUES (%s, 1), (%s, 2)", (rid, rid))
    assert ok(call(client, "DELETE", scrap_path(rid))) == {"restaurant_id": rid, "scrapped_by_me": False}
    assert ok(call(client, "DELETE", scrap_path(rid)))["scrapped_by_me"] is False      # 없는 스크랩도 200
    assert [(r, m) for r, m, _ in scraps(conn)] == [(rid, 2)]
    assert call(client, "PUT", scrap_path(rid)).status_code == 404               # 다시 새로 등록은 불가


# ---------------------------------------------------------------- C. 마이페이지 목록 -------------------------------
def test_my_scraps_lists_only_own_rows_latest_first_with_availability(ctx):
    client, conn = ctx["client"], ctx["conn"]
    assert my_scraps(client) == {"items": [], "total": 0, "page": 1, "page_size": 10}
    public = restaurant(conn, "공개", walk_minutes=4)
    hidden = restaurant(conn, "숨김", visibility="HIDDEN")
    closed = restaurant(conn, "폐업", business_status="CLOSED", visibility="HIDDEN")
    unverified = restaurant(conn, "미확인", business_status="UNVERIFIED")
    others_only = restaurant(conn, "남의것")
    review(conn, public, 2, 5)
    review(conn, public, 3, 4)
    review(conn, closed, 2, 3)
    q(conn, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id, created_at) VALUES "
            "(%s, 1, '2026-12-05 10:00'), (%s, 1, '2026-12-03 10:00'), (%s, 1, '2026-12-03 10:00'), "
            "(%s, 1, '2026-12-01 10:00'), (%s, 2, '2026-12-09 10:00'), (%s, 2, '2026-12-09 10:00')",
      (public, hidden, closed, unverified, others_only, public))
    body = my_scraps(client)
    assert (body["total"], body["page"], body["page_size"]) == (4, 1, 10)
    # 최신순, 같은 시각(hidden·closed)은 restaurant_id DESC
    assert [item["restaurant_id"] for item in body["items"]] == [public, closed, hidden, unverified]
    assert all(set(item) == SCRAP_ITEM_KEYS for item in body["items"])
    by_id = {item["restaurant_id"]: item for item in body["items"]}
    assert by_id[public] == {"item_type": "RESTAURANT", "restaurant_id": public, "name": "공개",
                             "category_code": "KOREAN", "category_name": "한식", "walk_minutes": 4,
                             "rating_avg": 4.5, "review_count": 2, "business_status": "LICENSE_ACTIVE",
                             "is_available": True, "scrapped_at": "2026-12-05T10:00:00"}
    assert [(by_id[r]["is_available"], by_id[r]["business_status"]) for r in (hidden, closed, unverified)] == [
        (False, "LICENSE_ACTIVE"), (False, "CLOSED"), (False, "UNVERIFIED")]
    assert (by_id[closed]["rating_avg"], by_id[closed]["review_count"]) == (3.0, 1)
    assert others_only not in by_id
    assert [item["restaurant_id"] for item in my_scraps(client, member=2)["items"]] == [others_only, public]   # 같은 시각
    assert my_scraps(client, member=3)["total"] == 0

    page2 = my_scraps(client, page=2, page_size=3)
    assert [item["restaurant_id"] for item in page2["items"]] == [unverified] and page2["total"] == 4
    assert my_scraps(client, page=5)["items"] == []

    ok(call(client, "DELETE", scrap_path(hidden)))                              # 비공개 스크랩 취소 → 목록에서 제거
    assert [item["restaurant_id"] for item in my_scraps(client)["items"]] == [public, closed, unverified]


@pytest.mark.parametrize("page, page_size", HUGE_PAGES)
def test_my_scraps_huge_page_is_empty_with_real_total(ctx, page, page_size):
    client, conn = ctx["client"], ctx["conn"]
    assert my_scraps(client, page=page, page_size=page_size) == {
        "items": [], "total": 0, "page": page, "page_size": page_size}                # 스크랩이 없는 상태
    ids = [restaurant(conn, f"스크랩{n}") for n in range(3)]
    review(conn, ids[0], 2, 5)
    for n, rid in enumerate(ids):
        q(conn, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id, created_at) VALUES (%s, 1, %s)",
          (rid, f"2026-12-0{n + 1} 10:00"))
    assert [item["restaurant_id"] for item in my_scraps(client, page_size=2)["items"]] == ids[:0:-1]
    last = my_scraps(client, page=2, page_size=2)
    assert [item["restaurant_id"] for item in last["items"]] == ids[:1] and last["total"] == 3
    assert (last["items"][0]["rating_avg"], last["items"][0]["review_count"]) == (5.0, 1)
    assert my_scraps(client, page=3, page_size=2)["items"] == []
    assert my_scraps(client, page=page, page_size=page_size) == {
        "items": [], "total": 3, "page": page, "page_size": page_size}
    assert call(client, "GET", "/api/restaurants/scraps", member=None, page=page).status_code == 401


@pytest.mark.parametrize("page, page_size", HUGE_PAGES)
def test_restaurant_list_huge_page_keeps_existing_behavior(ctx, page, page_size):
    # 목록은 OFFSET 대신 위치 비교라 원래 오류가 없었다. 같은 극단값에서 기존 동작(빈 목록 + 실제 total)을 확인한다.
    client, conn = ctx["client"], ctx["conn"]
    restaurant(conn, "목록1")
    restaurant(conn, "목록2")
    for sort in ("distance", "rating", "reviews"):
        body = ok(call(client, "GET", "/api/restaurants", page=page, page_size=page_size, sort=sort))
        assert body == {"items": [], "total": 2, "page": page, "page_size": page_size}
    assert call(client, "GET", "/api/restaurants", member=None, page=page).status_code == 401


def test_static_scraps_path_is_not_parsed_as_restaurant_id(ctx):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "경로확인")
    assert call(client, "GET", "/api/restaurants/scraps").status_code == 200
    assert call(client, "GET", "/api/restaurants/categories").status_code == 200
    assert call(client, "GET", f"/api/restaurants/{rid}").status_code == 200
    assert call(client, "PUT", "/api/restaurants/scraps").status_code == 405      # 정적 경로에는 PUT이 없다
    assert call(client, "PUT", "/api/restaurants/scraps/scrap").status_code == 422


def test_my_scraps_query_count(ctx, monkeypatch):
    """스크랩이 여러 개여도 인증 1회 + 목록 1회 SQL (음식점마다 추가 SQL 없음)."""
    import psycopg2.extras

    client, conn = ctx["client"], ctx["conn"]
    for i in range(6):
        rid = restaurant(conn, f"집계{i}")
        review(conn, rid, 2, 1 + i % 5)
        q(conn, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id) VALUES (%s, 1)", (rid,))
    executed = []
    original = psycopg2.extras.RealDictCursor.execute

    def counting(self, sql, params=None):
        executed.append(sql)
        return original(self, sql, params)

    monkeypatch.setattr(psycopg2.extras.RealDictCursor, "execute", counting)
    assert len(my_scraps(client)["items"]) == 6
    assert len(executed) == 2


# ---------------------------------------------------------------- D. 동시성 ---------------------------------------
def test_concurrent_put_two_and_four_keep_one_row(ctx, monkeypatch):
    from app.repositories import restaurant_repository as repo

    conn, app = ctx["conn"], ctx["app"]
    rid = restaurant(conn, "동시등록")
    pause = Pause(monkeypatch, repo, "insert_scrap")
    with ThreadPoolExecutor(max_workers=2) as pool, pause:
        first = pool.submit(fresh_call, app, "PUT", scrap_path(rid), 1)
        pause.wait_reached()                                    # 첫 INSERT 완료, 커밋 전
        second = pool.submit(fresh_call, app, "PUT", scrap_path(rid), 1)
        wait_for_lock_wait(conn, "INSERT INTO public.restaurant_scraps")      # PK 충돌 대상의 커밋을 기다림
        pause.release.set()
        responses = [first.result(TIMEOUT), second.result(TIMEOUT)]
    assert [r.status_code for r in responses] == [200, 200]
    assert all(r.json() == {"restaurant_id": rid, "scrapped_by_me": True} for r in responses)
    rows = scraps(conn)
    assert len(rows) == 1

    # 이미 있는 스크랩에 4개를 동시에: 모두 200, 행 1개, created_at 그대로
    other = restaurant(conn, "동시등록4")
    barrier = threading.Barrier(4, timeout=TIMEOUT)
    original = repo.insert_scrap
    monkeypatch.setattr(repo, "insert_scrap", lambda *args: (barrier.wait(), original(*args))[1])
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(fresh_call, app, "PUT", scrap_path(other), 2) for _ in range(4)]
        codes = [f.result(TIMEOUT).status_code for f in futures]
    assert codes == [200] * 4 and len(scraps(conn, rid=other)) == 1
    created_at = scraps(conn, rid=other)[0][2]
    barrier.reset()
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(fresh_call, app, "PUT", scrap_path(other), 2) for _ in range(4)]
        assert [f.result(TIMEOUT).status_code for f in futures] == [200] * 4
    assert scraps(conn, rid=other) == [(other, 2, created_at)]
    assert scraps(conn, rid=rid) == rows


def test_concurrent_deletes_are_idempotent(ctx, monkeypatch):
    from app.repositories import restaurant_repository as repo

    conn, app = ctx["conn"], ctx["app"]
    rid = restaurant(conn, "동시취소")
    q(conn, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id) VALUES (%s, 1), (%s, 2)", (rid, rid))
    pause = Pause(monkeypatch, repo, "delete_scrap")
    with ThreadPoolExecutor(max_workers=2) as pool, pause:
        first = pool.submit(fresh_call, app, "DELETE", scrap_path(rid), 1)
        pause.wait_reached()
        second = pool.submit(fresh_call, app, "DELETE", scrap_path(rid), 1)
        wait_for_lock_wait(conn, "DELETE FROM public.restaurant_scraps")      # 같은 행 삭제를 기다림
        pause.release.set()
        responses = [first.result(TIMEOUT), second.result(TIMEOUT)]
    assert [(r.status_code, r.json()["scrapped_by_me"]) for r in responses] == [(200, False), (200, False)]
    assert [(r, m) for r, m, _ in scraps(conn)] == [(rid, 2)]


def test_put_waiting_on_uncommitted_delete_recreates_row(ctx, monkeypatch):
    """취소가 먼저 행을 지우고 커밋 전이면 등록은 그 커밋을 기다린 뒤 새 행을 만든다 (커밋 순서: 취소 → 등록)."""
    from app.repositories import restaurant_repository as repo

    conn, app = ctx["conn"], ctx["app"]
    rid = restaurant(conn, "교차1")
    q(conn, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id, created_at) "
            "VALUES (%s, 1, '2026-12-01 09:00')", (rid,))
    pause = Pause(monkeypatch, repo, "delete_scrap")
    with ThreadPoolExecutor(max_workers=2) as pool, pause:
        deleting = pool.submit(fresh_call, app, "DELETE", scrap_path(rid), 1)
        pause.wait_reached()
        putting = pool.submit(fresh_call, app, "PUT", scrap_path(rid), 1)
        wait_for_lock_wait(conn, "INSERT INTO public.restaurant_scraps")
        pause.release.set()
        deleted, put = deleting.result(TIMEOUT), putting.result(TIMEOUT)
    assert (deleted.json()["scrapped_by_me"], put.json()["scrapped_by_me"]) == (False, True)
    rows = scraps(conn)
    assert len(rows) == 1 and str(rows[0][2]) != "2026-12-01 09:00:00"         # 새로 만든 행


def test_delete_does_not_wait_for_uncommitted_put(ctx, monkeypatch):
    """등록이 커밋 전이면 취소는 그 행을 보지 못해 기다리지 않고 200으로 끝난다. 이후 등록이 커밋되어 최종 상태는 스크랩됨.

    두 요청의 응답(취소 false, 등록 true)은 각자 커밋한 시점의 상태이고, 최종 상태는 마지막 커밋(등록)을 따른다.
    """
    from app.repositories import restaurant_repository as repo

    conn, app = ctx["conn"], ctx["app"]
    rid = restaurant(conn, "교차2")
    pause = Pause(monkeypatch, repo, "insert_scrap")
    with ThreadPoolExecutor(max_workers=2) as pool, pause:
        putting = pool.submit(fresh_call, app, "PUT", scrap_path(rid), 1)
        pause.wait_reached()
        deleted = pool.submit(fresh_call, app, "DELETE", scrap_path(rid), 1).result(TIMEOUT)   # 기다리지 않음
        assert deleted.status_code == 200 and deleted.json()["scrapped_by_me"] is False
        pause.release.set()
        assert putting.result(TIMEOUT).json()["scrapped_by_me"] is True
    assert len(scraps(conn)) == 1


def test_other_members_and_restaurants_do_not_block(ctx, monkeypatch):
    from app.repositories import restaurant_repository as repo

    conn, app = ctx["conn"], ctx["app"]
    a, b = restaurant(conn, "가"), restaurant(conn, "나")
    pause = Pause(monkeypatch, repo, "insert_scrap")
    with ThreadPoolExecutor(max_workers=3) as pool, pause:
        holding = pool.submit(fresh_call, app, "PUT", scrap_path(a), 1)
        pause.wait_reached()                                    # 회원 1: 회원·음식점 a FOR SHARE + 행 INSERT, 커밋 전
        assert pool.submit(fresh_call, app, "PUT", scrap_path(a), 2).result(TIMEOUT).status_code == 200
        assert pool.submit(fresh_call, app, "PUT", scrap_path(b), 1).result(TIMEOUT).status_code == 200
        pause.release.set()
        assert holding.result(TIMEOUT).status_code == 200
    assert [(r, m) for r, m, _ in scraps(conn)] == [(a, 1), (a, 2), (b, 1)]


# ---------------------------------------------------------------- D. 음식점 폐업 경합 -------------------------------
def test_closure_a_scrap_first_then_closure_keeps_scrap_unavailable(ctx, monkeypatch):
    """A: 스크랩이 음식점을 먼저 잠그면 폐업 처리는 커밋 뒤에 진행된다. C: 스크랩은 남고 is_available=false. D: 취소 가능."""
    from app.repositories import restaurant_repository as repo

    client, conn, app = ctx["client"], ctx["conn"], ctx["app"]
    rid = imported_restaurant(ctx, 600001)
    pause = Pause(monkeypatch, repo, "insert_scrap")
    with ThreadPoolExecutor(max_workers=2) as pool, pause:
        putting = pool.submit(fresh_call, app, "PUT", scrap_path(rid), 1)
        pause.wait_reached()
        closing = pool.submit(import_rows, ctx, closure_rows(600001))
        wait_for_lock_wait(conn, "source_record_id = ANY", "FOR UPDATE")
        assert not closing.done()
        pause.release.set()
        put, report = putting.result(TIMEOUT), closing.result(TIMEOUT)
    assert put.status_code == 200 and report["hidden_by_closure"] == 1
    assert [(r, m) for r, m, _ in scraps(conn)] == [(rid, 1)]
    item = my_scraps(client)["items"][0]
    assert (item["restaurant_id"], item["is_available"], item["business_status"]) == (rid, False, "CLOSED")
    assert call(client, "GET", f"/api/restaurants/{rid}").status_code == 404
    assert ok(call(client, "DELETE", scrap_path(rid)))["scrapped_by_me"] is False
    assert scraps(conn) == [] and my_scraps(client)["total"] == 0


def test_closure_b_committed_closure_rejects_waiting_put(ctx):
    conn, app = ctx["conn"], ctx["app"]
    rid = imported_restaurant(ctx, 600002)
    closure_conn, report = import_rows(ctx, closure_rows(600002), commit=False)
    try:
        assert report["hidden_by_closure"] == 1
        with ThreadPoolExecutor(max_workers=1) as pool:
            putting = pool.submit(fresh_call, app, "PUT", scrap_path(rid), 1)
            try:
                wait_for_lock_wait(conn, "FROM public.restaurants", "FOR SHARE")
                closure_conn.commit()
            finally:
                closure_conn.rollback()
            response = putting.result(TIMEOUT)
    finally:
        closure_conn.close()
    assert response.status_code == 404 and response.json() == NOT_FOUND
    assert scraps(conn) == []


def test_closure_e_other_restaurant_is_not_blocked(ctx):
    conn, app = ctx["conn"], ctx["app"]
    imported_restaurant(ctx, 600003)
    other = restaurant(conn, "영업중")
    closure_conn, _ = import_rows(ctx, closure_rows(600003), commit=False)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            putting = pool.submit(fresh_call, app, "PUT", scrap_path(other), 1)
            try:
                assert putting.result(TIMEOUT).status_code == 200
            finally:
                closure_conn.rollback()
    finally:
        closure_conn.close()
    assert [(r, m) for r, m, _ in scraps(conn)] == [(other, 1)]


# ---------------------------------------------------------------- D. 강제 오류 --------------------------------------
@pytest.mark.parametrize("method, failing", [("PUT", "insert_scrap"), ("DELETE", "delete_scrap")])
def test_forced_error_rolls_back_and_pool_is_reusable(ctx, monkeypatch, method, failing):
    from app.repositories import restaurant_repository as repo

    conn, app = ctx["conn"], ctx["app"]
    rid = restaurant(conn, "오류")
    if method == "DELETE":
        q(conn, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id) VALUES (%s, 1)", (rid,))
    before = scraps(conn)
    original = getattr(repo, failing)

    def write_then_fail(*args):
        original(*args)                                         # 실제로 쓴 뒤 실패 → 커밋 전 롤백되어야 한다
        raise RuntimeError("강제 오류")

    monkeypatch.setattr(repo, failing, write_then_fail)
    for _ in range(6):                                          # 풀 크기(4)보다 많이
        response = fresh_call(app, method, scrap_path(rid), 1)
        assert response.status_code == 503 and "강제 오류" not in response.text
    assert scraps(conn) == before
    assert_no_open_transactions(conn)
    monkeypatch.setattr(repo, failing, original)
    assert fresh_call(app, method, scrap_path(rid), 1).status_code == 200
    assert len(scraps(conn)) == (1 if method == "PUT" else 0)


# ---------------------------------------------------------------- E. 기존 API 연동 ------------------------------------
def test_read_apis_reflect_scrap_changes_without_touching_reviews(ctx):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "연동식당")
    review(conn, rid, 1, 5, "내 후기")
    review(conn, rid, 2, 3)

    def card(member):
        items = ok(call(client, "GET", "/api/restaurants", member))["items"]
        return next(item for item in items if item["restaurant_id"] == rid)

    def detail(member):
        return ok(call(client, "GET", f"/api/restaurants/{rid}", member))

    before = detail(1)
    ok(call(client, "PUT", scrap_path(rid)))
    assert (card(1)["scrapped_by_me"], detail(1)["scrapped_by_me"]) == (True, True)
    assert (card(2)["scrapped_by_me"], detail(2)["scrapped_by_me"]) == (False, False)     # 다른 회원 영향 없음
    assert [item["restaurant_id"] for item in my_scraps(client)["items"]] == [rid]
    assert my_scraps(client, member=2)["total"] == 0
    after = detail(1)
    assert {k: after[k] for k in ("rating_avg", "review_count", "my_review")} == {
        k: before[k] for k in ("rating_avg", "review_count", "my_review")} and after["review_count"] == 2

    ok(call(client, "DELETE", scrap_path(rid)))
    assert (card(1)["scrapped_by_me"], detail(1)["scrapped_by_me"]) == (False, False)
    assert my_scraps(client)["items"] == []
    assert {k: detail(1)[k] for k in ("rating_avg", "review_count", "my_review")} == {
        k: before[k] for k in ("rating_avg", "review_count", "my_review")}


# ---------------------------------------------------------------- F. 회원 탈퇴 (탈퇴 코드는 수정하지 않음) ------------
def test_withdrawal_committed_after_auth_blocks_new_scrap(ctx, monkeypatch):
    """인증 통과 → (탈퇴 커밋) → 쓰기 트랜잭션: 회원 재확인으로 401, 스크랩을 만들지 않는다."""
    from app.repositories import restaurant_repository as repo

    conn, app = ctx["conn"], ctx["app"]
    rid = restaurant(conn, "탈퇴경합1")
    with ThreadPoolExecutor(max_workers=1) as pool, PauseBefore(monkeypatch, repo, "lock_active_member") as pause:
        putting = pool.submit(fresh_call, app, "PUT", scrap_path(rid), 1)
        pause.wait_reached()                                    # 인증은 이미 통과했다
        assert withdraw(1) is True                              # 실제 탈퇴 코드, 커밋 완료
        pause.release.set()
        response = putting.result(TIMEOUT)
    assert response.status_code == 401 and response.json() == SESSION_EXPIRED
    assert scraps(conn, member=1) == []


def test_withdrawal_in_progress_makes_waiting_scrap_fail(ctx, monkeypatch):
    """탈퇴가 회원 행을 바꾸고 커밋 전 → 스크랩은 회원 FOR SHARE에서 기다리다가 탈퇴 커밋 후 다시 확인해 401."""
    from app.services import member_service

    conn, app = ctx["conn"], ctx["app"]
    rid = restaurant(conn, "탈퇴경합2")
    pause = Pause(monkeypatch, member_service, "_close_hosted_meetups")   # 회원 UPDATE 직후(탈퇴 트랜잭션 안)
    with ThreadPoolExecutor(max_workers=2) as pool, pause:
        withdrawing = pool.submit(withdraw, 1)
        pause.wait_reached()
        putting = pool.submit(fresh_call, app, "PUT", scrap_path(rid), 1)   # 인증은 커밋 전 ACTIVE 행을 읽고 통과
        wait_for_lock_wait(conn, "FROM public.members", "FOR SHARE")
        pause.release.set()
        assert withdrawing.result(TIMEOUT) is True
        response = putting.result(TIMEOUT)
    assert response.status_code == 401 and response.json() == SESSION_EXPIRED
    assert scraps(conn, member=1) == []


def test_scrap_holding_member_lock_makes_withdrawal_wait(ctx, monkeypatch):
    """스크랩이 회원 행을 먼저 잠그면 탈퇴의 회원 UPDATE는 스크랩 커밋을 기다린다.

    스크랩 등록은 정상 완료되고, 그 뒤 진행된 탈퇴가 같은 트랜잭션에서 맛집 스크랩을 지우므로 최종 0개다.
    """
    from app.repositories import restaurant_repository as repo

    conn, app = ctx["conn"], ctx["app"]
    rid = restaurant(conn, "탈퇴경합3")
    q(conn, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id) VALUES (%s, 2)", (rid,))
    pause = Pause(monkeypatch, repo, "insert_scrap")
    with ThreadPoolExecutor(max_workers=2) as pool, pause:
        putting = pool.submit(fresh_call, app, "PUT", scrap_path(rid), 1)
        pause.wait_reached()
        withdrawing = pool.submit(withdraw, 1)
        wait_for_lock_wait(conn, "UPDATE public.members")
        assert not withdrawing.done()
        pause.release.set()
        assert putting.result(TIMEOUT).status_code == 200
        assert withdrawing.result(TIMEOUT) is True
    assert q(conn, "SELECT member_status FROM public.members WHERE member_id = 1") == [("WITHDRAWN",)]
    assert scraps(conn, member=1) == []                                        # 탈퇴가 맛집 스크랩을 지운다
    assert [(r, m) for r, m, _ in scraps(conn)] == [(rid, 2)]                  # 다른 회원 스크랩 유지


def test_after_withdrawal_reviews_are_kept_masked_and_requests_are_401(ctx):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "탈퇴후")
    own = review(conn, rid, 1, 5, "탈퇴 전 후기")
    review(conn, rid, 2, 3)
    ok(call(client, "PUT", scrap_path(rid), member=2))
    before = ok(call(client, "GET", f"/api/restaurants/{rid}/reviews", member=2))
    assert withdraw(1) is True
    for method, path in (("PUT", scrap_path(rid)), ("DELETE", scrap_path(rid)), ("GET", "/api/restaurants/scraps"),
                         ("GET", f"/api/restaurants/{rid}")):
        assert call(client, method, path, member=1).status_code == 401            # 기존 세션은 무효
    after = ok(call(client, "GET", f"/api/restaurants/{rid}/reviews", member=2))
    assert (after["rating_avg"], after["review_count"]) == (before["rating_avg"], before["review_count"]) == (4.0, 2)
    masked = next(item for item in after["items"] if item["review_id"] == own)
    assert (masked["author_id"], masked["author_name"], masked["author_avatar_url"], masked["is_owner"]) == (
        None, "탈퇴한 사용자", None, False)
    assert [(r, m) for r, m, _ in scraps(conn)] == [(rid, 2)]                  # 다른 회원 스크랩 보존


def test_status_only_update_in_progress_also_blocks_scrap(ctx):
    """member_status만 바꾸는 UPDATE(키 컬럼 변경 없음 → FOR NO KEY UPDATE 잠금)도 회원 재확인이 기다린 뒤 거부한다.

    FOR KEY SHARE였다면 이 UPDATE와 충돌하지 않아 커밋 전 ACTIVE 행을 읽고 스크랩을 만들었을 것이다.
    (실제 탈퇴는 UNIQUE인 discord_id를 바꾸므로 FOR UPDATE 잠금이라 KEY SHARE와도 충돌한다.)
    """
    conn, app = ctx["conn"], ctx["app"]
    rid = restaurant(conn, "상태만변경")
    changing = psycopg2.connect(ctx["url"])
    try:
        with changing.cursor() as cur:
            cur.execute("UPDATE public.members SET member_status = 'WITHDRAWN' WHERE member_id = 1")
        with ThreadPoolExecutor(max_workers=1) as pool:
            putting = pool.submit(fresh_call, app, "PUT", scrap_path(rid), 1)   # 인증은 커밋 전 ACTIVE를 읽고 통과
            try:
                wait_for_lock_wait(conn, "FROM public.members", "FOR SHARE")
                changing.commit()
            finally:
                changing.rollback()
            response = putting.result(TIMEOUT)
    finally:
        changing.close()
    assert response.status_code == 401 and scraps(conn) == []
