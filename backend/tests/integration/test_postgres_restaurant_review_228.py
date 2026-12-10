"""맛집 후기 API(목록·작성·수정·삭제)를 실제 PostgreSQL과 HTTP 경로로 검증한다 (Issue #228, 4단계).

PLAYMATE_LOCAL_TEST_DB_URL(로컬 + DB 이름에 test)이 있을 때만 실행한다. 공용·운영 DB는 쓰지 않는다.
조회 API 통합 테스트와 같은 방식으로 새 임시 데이터베이스(restaurant_review_test_<무작위>)에 가상 회원과 071을 적용하고
서명 세션 쿠키 → get_current_member_id → Router → Service → Repository → PostgreSQL 실제 경로로 호출한다.

동시성 검증은 sleep으로 순서를 가정하지 않는다.
- 한 요청을 Repository 함수 뒤에서 Event로 멈춰 잠금을 쥔 채로 두고,
- 다른 요청이 pg_stat_activity에서 실제로 잠금 대기(wait_event_type='Lock')에 들어간 것을 확인한 뒤 풀어 준다.
- 모든 대기에는 시간 제한을 둔다.
폐업 경합은 실제 적재 스크립트(import_rows)를 별도 연결에서 실행한다. 데이터는 모두 가상이다.
"""

import itertools
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from urllib.parse import unquote, urlsplit, urlunsplit

import psycopg2
import psycopg2.extras
import pytest
from fastapi.testclient import TestClient

from backend.tests.integration.test_postgres_restaurant_api_228 import (
    MEMBERS,
    MIGRATION,
    NOT_FOUND,
    REVIEW_KEYS,
    q,
    restaurant,
    review,
    scrap,
)
from backend.tests.session_auth import session_headers
from backend.tests.integration.test_postgres_restaurant_import_228 import (
    F1, F2, F3, GENERAL, T1, T2, T3, FixtureTransformer, fixture_row, key, source_file,
)
from database.scripts import import_seoul_restaurant_fixtures as importer
from database.scripts.import_restaurants import connect_local_test_db
from tests.local_test_db import require_local_test_db_url

TIMEOUT = 15
DUPLICATE = {"detail": "이미 이 음식점에 후기를 작성했습니다."}
FORBIDDEN_UPDATE = {"detail": "본인 후기만 수정할 수 있습니다."}
FORBIDDEN_DELETE = {"detail": "본인 후기만 삭제할 수 있습니다."}
REVIEW_NOT_FOUND = {"detail": "후기를 찾을 수 없습니다."}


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
            cur.execute(MIGRATION)
        db_connect.close_pool()
        for key, value in {
            "DB_HOST": target.hostname, "DB_PORT": str(target.port or 5432),
            "DB_USER": unquote(target.username or "postgres"), "DB_PASSWORD": unquote(target.password or "unused"),
            "DB_NAME": name, "DB_SSLMODE": "disable", "APP_ENV": "test",
            # 동시 요청 검증을 위해 허용 최대치(4)로 둔다. 연결을 기다리는 시간도 제한한다.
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
def call(client, method, path, member=1, body=None, **params):
    client.cookies.clear()          # 앞 응답의 세션 쿠키가 다른 회원 요청에 섞이지 않게
    headers = session_headers(member, 1000 + member) if member else {}
    return client.request(method, path, json=body, params=params or None, headers=headers)


def fresh_call(app, method, path, member=1, body=None):
    """다른 스레드에서 쓰는 독립 클라이언트 (TestClient를 스레드끼리 공유하지 않는다). 서버 오류는 500 응답으로 받는다."""
    client = TestClient(app, raise_server_exceptions=False)
    try:
        return call(client, method, path, member, body)
    finally:
        client.close()


def reviews_path(rid, review_id=None):
    return f"/api/restaurants/{rid}/reviews" + (f"/{review_id}" if review_id is not None else "")


def post(client, rid, member=1, rating=5, content="맛있어요"):
    return call(client, "POST", reviews_path(rid), member, {"rating": rating, "content": content})


def created(response):
    assert response.status_code == 201, response.text
    return response.json()


def ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def count(conn, rid=None):
    if rid is None:
        return q(conn, "SELECT COUNT(*) FROM public.restaurant_reviews")[0][0]
    return q(conn, "SELECT COUNT(*) FROM public.restaurant_reviews WHERE restaurant_id = %s", (rid,))[0][0]


def row(conn, review_id):
    found = q(conn, "SELECT rating, content, created_at, updated_at FROM public.restaurant_reviews "
                    "WHERE review_id = %s", (review_id,))
    return found[0] if found else None


def wait_for_lock_wait(conn, *fragments, timeout=TIMEOUT, minimum=1):
    """다른 연결이 fragments를 모두 포함한 SQL을 실행하며 잠금을 기다리는 상태가 될 때까지 확인한다 (시간 제한)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        waiting = q(conn, "SELECT query FROM pg_stat_activity WHERE datname = current_database() "
                          "AND wait_event_type = 'Lock' AND pid <> pg_backend_pid()")
        if sum(all(fragment in query for fragment in fragments) for (query,) in waiting) >= minimum:
            return
        time.sleep(0.02)        # 순서 제어가 아니라 상태 확인 간격이다
    pytest.fail(f"잠금 대기를 확인하지 못함: {fragments}")


def assert_no_open_transactions(conn):
    rows = q(conn, "SELECT state FROM pg_stat_activity WHERE datname = current_database() "
                   "AND pid <> pg_backend_pid() AND state LIKE 'idle in transaction%'")
    assert rows == []


class Pause:
    """Repository 함수가 끝난 직후(잠금을 쥔 채로) 첫 호출만 멈춘다."""

    def __init__(self, monkeypatch, module, name):
        self.reached = threading.Event()
        self.release = threading.Event()
        original = getattr(module, name)
        calls = itertools.count()

        def paused(*args, **kwargs):
            result = original(*args, **kwargs)
            if next(calls) == 0:
                self.reached.set()
                assert self.release.wait(TIMEOUT), "멈춘 요청을 풀어 주지 않았음"
            return result

        monkeypatch.setattr(module, name, paused)

    def wait_reached(self):
        assert self.reached.wait(TIMEOUT), "멈출 지점에 도달하지 못함"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release.set()          # 검증이 실패해도 멈춘 요청을 풀어 스레드 종료를 기다리다 멈추지 않게 한다


def import_rows(ctx, rows, commit=True, *, snapshot=F2):
    """가상 fixture 적재. 잠금 관찰이 필요할 때 같은 트랜잭션의 커밋을 테스트가 제어한다."""
    source = source_file(ctx["tmp_path"], rows)
    transformer = FixtureTransformer()
    options = dict(collected_at=snapshot, snapshot_at=snapshot, publish_fixture=True,
                   batch_size=importer.BATCH_SIZE)
    if commit:
        return importer.apply_fixture(source, **options, transformer=transformer,
                                      environ={"PLAYMATE_LOCAL_TEST_DB_URL": ctx["url"]})
    importer.validate_fixture(source, snapshot, snapshot, importer.BATCH_SIZE)
    assert importer.FIXTURE_DATABASE.fullmatch(urlsplit(ctx["url"]).path.removeprefix("/"))
    prepared = [importer.prepare_row(source.rows[k], transformer) for k in sorted(source.rows)]
    connection = connect_local_test_db(ctx["url"])
    try:
        with connection.cursor() as cursor:
            return connection, importer._apply_transaction(cursor, source, prepared, **options)
    except BaseException:
        connection.close()
        raise


def imported_restaurant(ctx, n):
    """공공 fixture를 적용해 공개 음식점의 내부 ID를 반환한다."""
    import_rows(ctx, [fixture_row(n)], snapshot=F1)
    return q(ctx["conn"], "SELECT restaurant_id FROM public.restaurants WHERE source_kind = %s AND source_record_id = %s",
             (GENERAL, key(n)))[0][0]


def closure_rows(n):
    return [fixture_row(n, modified=T2, status=("03", "02"), closed="2026-10-02", x="")]


@pytest.mark.parametrize("scenario", ["older_file", "older_row", "unknown_row", "equal_conflict", "manual_hidden"])
def test_quarantine_snapshot_and_row_policy_reaches_api(ctx, scenario):
    n = 500010
    conn, client = ctx["conn"], ctx["client"]
    import_rows(ctx, [fixture_row(n, modified=T3)], snapshot=F2)
    rid = q(conn, "SELECT restaurant_id FROM public.restaurants WHERE source_record_id = %s", (key(n),))[0][0]
    if scenario == "manual_hidden":
        q(conn, "UPDATE public.restaurants SET visibility = 'HIDDEN' WHERE restaurant_id = %s", (rid,))
    row_query = ("SELECT business_status, name, source_modified_at, source_content_sha256, visibility, updated_at "
                 "FROM public.restaurants WHERE restaurant_id = %s")
    before = q(conn, row_query, (rid,))[0]
    bad = fixture_row(n, modified=T1, name="잘못된 원본 값", closed="invalid")
    rows = [bad]
    if scenario == "unknown_row":
        bad[8] = "invalid"
    if scenario == "equal_conflict":
        rows = [fixture_row(n, modified=T3), fixture_row(n, modified=T3, name="같은 시각 충돌")]
    if scenario == "older_file":
        with pytest.raises(importer.ImportAborted, match="snapshot"):
            import_rows(ctx, rows, snapshot=F1)
    else:
        report = import_rows(ctx, rows, snapshot=F3)
        assert report["quarantined_keys"] == 1
        # 기존 T3보다 오래되거나(T1), 같거나, 버전을 알 수 없고 폐업 근거도 없는 격리 행은 공개 상태를 바꾸지 않는다
        assert "hidden_by_quarantine" not in report
        expected_reason = {"older_row": "stale_quarantine", "unknown_row": "unknown_version_quarantine",
                           "equal_conflict": "same_version_quarantine", "manual_hidden": "stale_quarantine"}
        assert [(item["restaurant_id"], item["reason"]) for item in report["review"]] == [
            (rid, expected_reason[scenario])]
    after = q(conn, row_query, (rid,))[0]
    assert after == before
    public = scenario != "manual_hidden"
    assert after[4] == ("VISIBLE" if public else "HIDDEN")
    assert call(client, "GET", f"/api/restaurants/{rid}").status_code == (200 if public else 404)


# ---------------------------------------------------------------- 작성 -----------------------------------------
def test_create_returns_201_with_review_and_refreshed_stats(ctx):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "작성식당")
    review(conn, rid, 2, 4)
    body = created(post(client, rid, 1, 5, "  국물이 진하고 양이 많아요.\n "))
    assert set(body) == {"review", "rating_avg", "review_count"}
    assert set(body["review"]) == REVIEW_KEYS
    assert body["review"] | {"review_id": None, "created_at": None, "updated_at": None} == {
        "review_id": None, "rating": 5, "content": "국물이 진하고 양이 많아요.", "author_id": 1,
        "author_name": "민혁", "author_avatar_url": "/uploads/avatars/1.png", "is_owner": True,
        "created_at": None, "updated_at": None,
    }
    assert body["review"]["created_at"] == body["review"]["updated_at"]
    assert (body["rating_avg"], body["review_count"]) == (4.5, 2)
    stored = q(conn, "SELECT member_id, rating, content FROM public.restaurant_reviews WHERE review_id = %s",
               (body["review"]["review_id"],))
    assert stored == [(1, 5, "국물이 진하고 양이 많아요.")]

    # 닉네임·프로필이 비어 있는 회원은 기존 커뮤니티처럼 '익명'·null로 표시한다
    q(conn, "UPDATE public.members SET nickname = '' WHERE member_id = 3")
    third = created(post(client, rid, 3, 3, "보통"))["review"]
    assert (third["author_id"], third["author_name"], third["author_avatar_url"]) == (3, "익명", None)


def test_duplicate_post_is_409_and_keeps_one_row(ctx):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "중복식당")
    first = created(post(client, rid, 1, 5, "처음"))
    response = post(client, rid, 1, 1, "두 번째")
    assert response.status_code == 409 and response.json() == DUPLICATE
    assert count(conn, rid) == 1
    assert row(conn, first["review"]["review_id"])[:2] == (5, "처음")
    # 다른 회원·다른 음식점은 영향 없음
    created(post(client, rid, 2))
    created(post(client, restaurant(conn, "다른식당"), 1))


@pytest.mark.parametrize("over", [
    dict(visibility="HIDDEN"),
    dict(business_status="CLOSED", visibility="HIDDEN"),
    dict(business_status="UNVERIFIED", visibility="HIDDEN"),
    dict(business_status="UNVERIFIED", visibility="VISIBLE"),
])
def test_every_review_api_is_404_on_non_public_restaurant(ctx, over):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "비공개식당", **over)
    own = review(conn, rid, 1, 4, "예전에 쓴 후기")       # 공개였을 때 쓴 본인 후기라도 예외 없음
    assert post(client, rid).json() == NOT_FOUND
    for method, path, body in [
        ("POST", reviews_path(rid), {"rating": 5, "content": "새 후기"}),
        ("GET", reviews_path(rid), None),
        ("PATCH", reviews_path(rid, own), {"rating": 1}),
        ("DELETE", reviews_path(rid, own), None),
    ]:
        response = call(client, method, path, 1, body)
        assert response.status_code == 404 and response.json() == NOT_FOUND, (method, response.text)
    assert row(conn, own)[:2] == (4, "예전에 쓴 후기")
    assert count(conn, rid) == 1


def test_missing_restaurant_is_404(ctx):
    client = ctx["client"]
    assert post(client, 987654).json() == NOT_FOUND
    assert call(client, "GET", reviews_path(987654)).status_code == 404
    assert call(client, "PATCH", reviews_path(987654, 1), body={"rating": 1}).json() == NOT_FOUND
    assert call(client, "DELETE", reviews_path(987654, 1)).json() == NOT_FOUND


def test_withdrawn_member_session_is_401(ctx):
    rid = restaurant(ctx["conn"], "탈퇴세션")
    response = post(ctx["client"], rid, member=4)
    assert response.status_code == 401 and count(ctx["conn"], rid) == 0


def test_other_integrity_errors_are_not_mapped_to_409(ctx, monkeypatch):
    """UNIQUE가 아닌 무결성 오류(CHECK)는 409가 아니라 서버 오류로 끝나고 전체 롤백된다. 풀은 다시 쓸 수 있다."""
    from app.repositories import restaurant_repository as repo

    conn = ctx["conn"]
    rid = restaurant(conn, "무결성식당")
    original = repo.insert_review
    # Schema 검증을 우회해 DB CHECK(앞뒤 공백 금지)를 위반하는 값을 직접 넣는다
    monkeypatch.setattr(repo, "insert_review",
                        lambda cursor, r, m, rating, content: original(cursor, r, m, rating, " 공백 "))
    for _ in range(5):              # 풀 크기(4)보다 많이 반복해도 연결이 새지 않는다
        response = fresh_call(ctx["app"], "POST", reviews_path(rid), 1, {"rating": 5, "content": "본문"})
        assert response.status_code == 500
    assert count(conn, rid) == 0
    monkeypatch.setattr(repo, "insert_review", original)
    created(post(ctx["client"], rid))
    assert_no_open_transactions(conn)

    # FK 위반도 None(=409)이 아니라 예외다
    with psycopg2.connect(ctx["url"]) as direct:
        with direct.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cursor:
            with pytest.raises(psycopg2.errors.ForeignKeyViolation):
                repo.insert_review(cursor, rid, 999, 5, "본문")
        direct.rollback()
    direct.close()


# ---------------------------------------------------------------- 목록 -----------------------------------------
def test_list_is_latest_first_with_masking_and_stats(ctx):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "목록식당")
    old = review(conn, rid, 2, 4, "오래된 후기")
    gone = review(conn, rid, 4, 2, "탈퇴 회원 후기")
    mine = review(conn, rid, 1, 5, "내 후기")
    same_a = review(conn, rid, 3, 3, "동시각 A")
    q(conn, "UPDATE public.restaurant_reviews SET created_at = %s, updated_at = %s WHERE review_id = %s",
      ("2026-12-01 10:00:00", "2026-12-01 10:00:00", old))
    q(conn, "UPDATE public.restaurant_reviews SET created_at = '2026-12-05 10:00:00' WHERE review_id IN %s",
      ((gone, mine, same_a),))                           # 같은 시각이면 review_id DESC
    body = ok(call(client, "GET", reviews_path(rid)))
    assert set(body) == {"items", "total", "page", "page_size", "rating_avg", "review_count"}
    assert (body["total"], body["review_count"], body["rating_avg"], body["page"], body["page_size"]) == (
        4, 4, 3.5, 1, 10)
    assert [item["review_id"] for item in body["items"]] == [same_a, mine, gone, old]
    by_id = {item["review_id"]: item for item in body["items"]}
    assert all(set(item) == REVIEW_KEYS for item in body["items"])
    assert (by_id[gone]["author_id"], by_id[gone]["author_name"], by_id[gone]["author_avatar_url"],
            by_id[gone]["is_owner"]) == (None, "탈퇴한 사용자", None, False)
    assert (by_id[mine]["author_id"], by_id[mine]["author_name"], by_id[mine]["is_owner"]) == (1, "민혁", True)
    assert [item["is_owner"] for item in body["items"]] == [False, True, False, False]
    assert by_id[old]["created_at"] == "2026-12-01T10:00:00"
    # 다른 회원이 보면 is_owner가 그 회원 기준이다
    other = ok(call(client, "GET", reviews_path(rid), member=2))
    assert [item["is_owner"] for item in other["items"]] == [False, False, False, True]


def test_list_pagination_and_empty(ctx):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "페이지식당")
    empty = ok(call(client, "GET", reviews_path(rid)))
    assert empty == {"items": [], "total": 0, "page": 1, "page_size": 10, "rating_avg": None, "review_count": 0}
    q(conn, "INSERT INTO public.members (member_id, discord_id, nickname) "
            "SELECT g, (1000 + g)::text, '회원' || g FROM generate_series(10, 21) AS g")
    ids = [review(conn, rid, member, 1 + member % 5, f"후기{member}") for member in range(10, 22)]   # 12건
    first = ok(call(client, "GET", reviews_path(rid)))
    assert len(first["items"]) == 10 and first["total"] == 12
    second = ok(call(client, "GET", reviews_path(rid), page=2))
    assert [item["review_id"] for item in first["items"] + second["items"]] == ids[::-1]
    small = ok(call(client, "GET", reviews_path(rid), page=3, page_size=5))
    assert [item["review_id"] for item in small["items"]] == ids[1::-1]
    beyond = ok(call(client, "GET", reviews_path(rid), page=9))
    assert beyond["items"] == [] and beyond["total"] == 12 and beyond["review_count"] == 12
    expected = Decimal(sum(1 + m % 5 for m in range(10, 22))) / 12
    assert beyond["rating_avg"] == float(round(expected, 1))


BIGINT_MAX = 9_223_372_036_854_775_807
# (page, page_size): 10**18, OFFSET이 bigint 최댓값과 정확히 같은 값(7로 나누어떨어진다), 최댓값을 1 넘는 값,
# 아주 큰 값. 모두 OFFSET을 bigint 최댓값 이하로 줄여 실행하므로 SQL 오류 없이 빈 페이지다.
HUGE_PAGES = [(10**18, 10), (BIGINT_MAX // 7 + 1, 7), (BIGINT_MAX // 2 + 2, 2), (10**30, 50)]


@pytest.mark.parametrize("page, page_size", HUGE_PAGES)
def test_list_huge_page_is_empty_with_real_total_and_stats(ctx, page, page_size):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "큰페이지식당")
    # 후기가 없는 상태의 큰 페이지
    empty = ok(call(client, "GET", reviews_path(rid), page=page, page_size=page_size))
    assert empty == {"items": [], "total": 0, "page": page, "page_size": page_size,
                     "rating_avg": None, "review_count": 0}
    ids = [review(conn, rid, member, rating) for member, rating in ((1, 5), (2, 4), (3, 4))]
    # 일반 페이지·마지막 페이지·범위 밖 페이지는 그대로
    assert [item["review_id"] for item in ok(call(client, "GET", reviews_path(rid), page_size=2))["items"]] == \
        ids[:0:-1]
    last = ok(call(client, "GET", reviews_path(rid), page=2, page_size=2))
    assert [item["review_id"] for item in last["items"]] == ids[:1] and last["total"] == 3
    assert ok(call(client, "GET", reviews_path(rid), page=3, page_size=2))["items"] == []
    huge = ok(call(client, "GET", reviews_path(rid), page=page, page_size=page_size))
    assert huge == {"items": [], "total": 3, "page": page, "page_size": page_size,
                    "rating_avg": 4.3, "review_count": 3}
    # 미인증은 큰 페이지여도 401, 비공개 음식점은 404 (기존 판단 순서 유지)
    assert call(client, "GET", reviews_path(rid), member=None, page=page).status_code == 401
    hidden = restaurant(conn, "숨김", visibility="HIDDEN")
    assert call(client, "GET", reviews_path(hidden), page=page).json() == NOT_FOUND


@pytest.mark.parametrize("content", ["맛있\x00어요", "\x00", "  \x00  ", "끝에\x00"])
def test_nul_content_is_422_on_post_and_patch(ctx, content):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "널문자식당")
    response = post(client, rid, content=content)
    assert response.status_code == 422 and response.json()["detail"][0]["loc"] == ["body", "content"]
    assert count(conn) == 0
    review_id = created(post(client, rid, content="정상 후기 😀 é"))["review"]["review_id"]
    before = row(conn, review_id)
    patched = call(client, "PATCH", reviews_path(rid, review_id), body={"content": content})
    assert patched.status_code == 422 and patched.json()["detail"][0]["loc"] == ["body", "content"]
    assert row(conn, review_id) == before                                      # 아무것도 바뀌지 않았다
    assert ok(call(client, "GET", reviews_path(rid)))["items"][0]["content"] == "정상 후기 😀 é"


# ---------------------------------------------------------------- 수정 -----------------------------------------
def test_patch_changes_only_sent_fields(ctx):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "수정식당")
    review(conn, rid, 2, 1, "남의 후기")
    rv = review(conn, rid, 1, 3, "원래 본문")
    q(conn, "UPDATE public.restaurant_reviews SET created_at = '2026-12-01 09:00:00', "
            "updated_at = '2026-12-01 09:00:00' WHERE review_id = %s", (rv,))

    body = ok(call(client, "PATCH", reviews_path(rid, rv), body={"rating": 5}))
    assert set(body) == {"review", "rating_avg", "review_count"}
    assert (body["review"]["rating"], body["review"]["content"]) == (5, "원래 본문")
    assert (body["rating_avg"], body["review_count"]) == (3.0, 2)
    assert body["review"]["created_at"] == "2026-12-01T09:00:00"
    assert body["review"]["updated_at"] > "2026-12-01T09:00:00" and body["review"]["is_owner"] is True

    body = ok(call(client, "PATCH", reviews_path(rid, rv), body={"content": "  바뀐 본문 "}))
    assert (body["review"]["rating"], body["review"]["content"]) == (5, "바뀐 본문")
    body = ok(call(client, "PATCH", reviews_path(rid, rv), body={"rating": 2, "content": "둘 다"}))
    assert (body["review"]["rating"], body["review"]["content"], body["rating_avg"]) == (2, "둘 다", 1.5)
    assert row(conn, rv)[:2] == (2, "둘 다")

    # 같은 값으로 수정해도 200이고 updated_at은 갱신된다 (기존 게시글·댓글 수정과 같은 방식)
    q(conn, "UPDATE public.restaurant_reviews SET updated_at = '2026-12-02 09:00:00' WHERE review_id = %s", (rv,))
    same = ok(call(client, "PATCH", reviews_path(rid, rv), body={"rating": 2}))
    assert same["review"]["updated_at"] > "2026-12-02T09:00:00"


def test_patch_permission_and_not_found(ctx):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "권한식당")
    other_rid = restaurant(conn, "다른식당")
    theirs = review(conn, rid, 2, 4, "효원 후기")
    withdrawn = review(conn, rid, 4, 2, "탈퇴 회원 후기")
    mine = review(conn, rid, 1, 3, "내 후기")

    for target in (theirs, withdrawn):
        response = call(client, "PATCH", reviews_path(rid, target), body={"rating": 1})
        assert response.status_code == 403 and response.json() == FORBIDDEN_UPDATE
    for path in (reviews_path(other_rid, mine), reviews_path(rid, 987654)):       # 다른 음식점 경로·없는 후기
        response = call(client, "PATCH", path, body={"rating": 1})
        assert response.status_code == 404 and response.json() == REVIEW_NOT_FOUND
    assert [row(conn, r)[:2] for r in (theirs, withdrawn, mine)] == [(4, "효원 후기"), (2, "탈퇴 회원 후기"),
                                                                      (3, "내 후기")]


# ---------------------------------------------------------------- 삭제 -----------------------------------------
def test_delete_refreshes_stats_and_allows_rewrite(ctx):
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "삭제식당")
    theirs = review(conn, rid, 2, 4)
    mine = created(post(client, rid, 1, 2, "곧 지울 후기"))["review"]["review_id"]

    response = call(client, "DELETE", reviews_path(rid, theirs))
    assert response.status_code == 403 and response.json() == FORBIDDEN_DELETE
    assert call(client, "DELETE", reviews_path(restaurant(conn, "다른"), mine)).json() == REVIEW_NOT_FOUND

    assert ok(call(client, "DELETE", reviews_path(rid, mine))) == {"review_id": mine, "rating_avg": 4.0,
                                                                     "review_count": 1}
    assert row(conn, mine) is None                                        # 물리 삭제
    again = call(client, "DELETE", reviews_path(rid, mine))
    assert again.status_code == 404 and again.json() == REVIEW_NOT_FOUND
    assert ok(call(client, "GET", f"/api/restaurants/{rid}"))["my_review"] is None

    rewritten = created(post(client, rid, 1, 5, "다시 작성"))                 # 삭제 후 재작성 가능
    assert rewritten["review"]["review_id"] != mine and rewritten["review_count"] == 2
    ok(call(client, "DELETE", reviews_path(rid, rewritten["review"]["review_id"])))
    last = ok(call(client, "DELETE", reviews_path(rid, theirs), member=2))
    assert last == {"review_id": theirs, "rating_avg": None, "review_count": 0}


# ---------------------------------------------------------------- 기존 조회 API 연동 ------------------------------
def test_read_apis_reflect_review_writes(ctx):
    client, conn = ctx["client"], ctx["conn"]
    a = restaurant(conn, "가식당", distance_m=100, walk_minutes=2)
    b = restaurant(conn, "나식당", distance_m=200, walk_minutes=3)
    scrap(conn, b, 1)
    created(post(client, a, 2, 3, "보통"))
    created(post(client, b, 2, 5, "최고"))
    created(post(client, b, 3, 4, "좋아요"))
    mine = created(post(client, a, 1, 4, "괜찮아요"))["review"]

    def cards(sort):
        return {item["name"]: item for item in ok(call(client, "GET", "/api/restaurants", sort=sort))["items"]}

    listed = cards("distance")
    assert (listed["가식당"]["rating_avg"], listed["가식당"]["review_count"]) == (3.5, 2)
    assert (listed["나식당"]["rating_avg"], listed["나식당"]["review_count"]) == (4.5, 2)
    assert (listed["가식당"]["scrapped_by_me"], listed["나식당"]["scrapped_by_me"]) == (False, True)
    assert list(cards("rating")) == ["나식당", "가식당"]

    detail = ok(call(client, "GET", f"/api/restaurants/{a}"))
    assert detail["my_review"] == mine and (detail["rating_avg"], detail["review_count"]) == (3.5, 2)
    assert detail["scrapped_by_me"] is False

    edited = ok(call(client, "PATCH", reviews_path(a, mine["review_id"]), body={"rating": 5, "content": "최고"}))
    detail = ok(call(client, "GET", f"/api/restaurants/{a}"))
    assert detail["my_review"] == edited["review"] and detail["rating_avg"] == 4.0
    created(post(client, a, 3, 5, "추가"))
    assert list(cards("reviews")) == ["가식당", "나식당"]                # 후기 수 3 > 2
    ok(call(client, "DELETE", reviews_path(a, mine["review_id"])))
    detail = ok(call(client, "GET", f"/api/restaurants/{a}"))
    assert detail["my_review"] is None and (detail["rating_avg"], detail["review_count"]) == (4.0, 2)
    assert ok(call(client, "GET", f"/api/restaurants/{b}"))["scrapped_by_me"] is True


# ---------------------------------------------------------------- 동시성: 중복 작성 ---------------------------------
def test_concurrent_duplicate_post_one_201_one_409(ctx, monkeypatch):
    """첫 요청이 INSERT 후 커밋 전에 멈춘 사이 두 번째 요청이 UNIQUE 잠금을 기다리다가 409가 된다."""
    from app.repositories import restaurant_repository as repo

    conn, app = ctx["conn"], ctx["app"]
    rid = restaurant(conn, "동시작성")
    pause = Pause(monkeypatch, repo, "insert_review")
    body = {"rating": 5, "content": "동시에 누름"}
    with ThreadPoolExecutor(max_workers=2) as pool, pause:
        first = pool.submit(fresh_call, app, "POST", reviews_path(rid), 1, body)
        pause.wait_reached()
        second = pool.submit(fresh_call, app, "POST", reviews_path(rid), 1, body)
        wait_for_lock_wait(conn, "INSERT INTO public.restaurant_reviews")
        pause.release.set()
        responses = [first.result(TIMEOUT), second.result(TIMEOUT)]
    assert sorted(r.status_code for r in responses) == [201, 409]
    assert next(r for r in responses if r.status_code == 409).json() == DUPLICATE
    assert count(conn, rid) == 1
    assert_no_open_transactions(conn)


def test_concurrent_duplicate_post_burst(ctx, monkeypatch):
    """4개 요청을 Barrier로 INSERT 직전에 모아 동시에 보낸다. 정확히 1건만 저장된다."""
    from app.repositories import restaurant_repository as repo

    conn, app = ctx["conn"], ctx["app"]
    rid = restaurant(conn, "동시폭주")
    barrier = threading.Barrier(4, timeout=TIMEOUT)
    original = repo.insert_review

    def gathered(*args):
        barrier.wait()
        return original(*args)

    monkeypatch.setattr(repo, "insert_review", gathered)
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(fresh_call, app, "POST", reviews_path(rid), 1, {"rating": 4, "content": f"{i}"})
                   for i in range(4)]
        codes = sorted(future.result(TIMEOUT).status_code for future in futures)
    assert codes == [201, 409, 409, 409]
    assert count(conn, rid) == 1


# ---------------------------------------------------------------- 동시성: 수정·삭제 ---------------------------------
def test_concurrent_partial_patches_do_not_lose_updates(ctx, monkeypatch):
    from app.repositories import restaurant_repository as repo

    conn, app = ctx["conn"], ctx["app"]
    rid = restaurant(conn, "동시수정")
    rv = review(conn, rid, 1, 3, "원래 본문")
    pause = Pause(monkeypatch, repo, "update_review")
    with ThreadPoolExecutor(max_workers=2) as pool, pause:
        rating_only = pool.submit(fresh_call, app, "PATCH", reviews_path(rid, rv), 1, {"rating": 5})
        pause.wait_reached()                                  # 별점 수정이 행 잠금을 쥔 채 커밋 전
        content_only = pool.submit(fresh_call, app, "PATCH", reviews_path(rid, rv), 1, {"content": "바뀐 본문"})
        wait_for_lock_wait(conn, "FROM public.restaurant_reviews", "FOR UPDATE")
        pause.release.set()
        first, second = rating_only.result(TIMEOUT), content_only.result(TIMEOUT)
    assert (first.status_code, second.status_code) == (200, 200)
    assert row(conn, rv)[:2] == (5, "바뀐 본문")                      # 두 부분 수정이 모두 남는다
    assert (second.json()["review"]["rating"], second.json()["review"]["content"]) == (5, "바뀐 본문")


def test_patch_waiting_on_delete_gets_404(ctx, monkeypatch):
    from app.repositories import restaurant_repository as repo

    conn, app = ctx["conn"], ctx["app"]
    rid = restaurant(conn, "삭제경합")
    rv = review(conn, rid, 1, 3, "본문")
    pause = Pause(monkeypatch, repo, "delete_review")
    with ThreadPoolExecutor(max_workers=2) as pool, pause:
        deleting = pool.submit(fresh_call, app, "DELETE", reviews_path(rid, rv), 1)
        pause.wait_reached()
        patching = pool.submit(fresh_call, app, "PATCH", reviews_path(rid, rv), 1, {"rating": 1})
        wait_for_lock_wait(conn, "FROM public.restaurant_reviews", "FOR UPDATE")
        pause.release.set()
        deleted, patched = deleting.result(TIMEOUT), patching.result(TIMEOUT)
    assert deleted.status_code == 200 and deleted.json()["review_count"] == 0
    assert patched.status_code == 404 and patched.json() == REVIEW_NOT_FOUND
    assert count(conn, rid) == 0


# ---------------------------------------------------------------- 동시성: 폐업 처리 경합 ------------------------------
@pytest.mark.parametrize("method", ["POST", "PATCH", "DELETE"])
def test_closure_a_review_locks_first_then_closure_waits(ctx, monkeypatch, method):
    """A: 후기 쓰기가 음식점을 먼저 잠그면 적재 스크립트의 폐업 처리는 후기 커밋 뒤에 진행된다.

    작성(POST)은 FK 검사 잠금(KEY SHARE)도 폐업 처리와 충돌하지만, 수정(PATCH)은 FK 잠금이 없으므로
    음식점 FOR SHARE 잠금이 없으면 폐업 처리가 기다리지 않는다 (이 경우를 함께 검증한다).
    """
    from app.repositories import restaurant_repository as repo

    conn, app = ctx["conn"], ctx["app"]
    n = {"POST": 500001, "PATCH": 500004, "DELETE": 500005}[method]
    rid = imported_restaurant(ctx, n)
    if method == "POST":
        pause = Pause(monkeypatch, repo, "insert_review")
        path, body, member = reviews_path(rid), {"rating": 4, "content": "폐업 직전"}, 1
    else:
        existing = review(conn, rid, 1, 3, "수정 전")
        pause = Pause(monkeypatch, repo, "update_review" if method == "PATCH" else "delete_review")
        path, body, member = reviews_path(rid, existing), {"rating": 5} if method == "PATCH" else None, 1
    with ThreadPoolExecutor(max_workers=2) as pool, pause:
        writing = pool.submit(fresh_call, app, method, path, member, body)
        pause.wait_reached()                                  # 음식점 FOR SHARE + 후기 쓰기, 커밋 전
        closing = pool.submit(import_rows, ctx, closure_rows(n))
        wait_for_lock_wait(conn, "source_record_id = ANY", "FOR UPDATE")
        assert not closing.done()
        pause.release.set()
        response, report = writing.result(TIMEOUT), closing.result(TIMEOUT)
    assert response.status_code == (201 if method == "POST" else 200), response.text
    assert report["hidden_by_closure"] == 1
    assert q(conn, "SELECT business_status, visibility FROM public.restaurants WHERE restaurant_id = %s",
             (rid,)) == [("CLOSED", "HIDDEN")]
    if method == "DELETE":
        review_id = response.json()["review_id"]
        assert review_id == existing and count(conn, rid) == 0
    else:
        assert count(conn, rid) == 1                                     # 폐업 적재는 후기를 지우지 않는다
        review_id = response.json()["review"]["review_id"]
        assert row(conn, review_id)[0] == (4 if method == "POST" else 5)
    assert call(ctx["client"], "GET", reviews_path(rid)).json() == NOT_FOUND
    assert call(ctx["client"], "DELETE", reviews_path(rid, review_id)).json() == NOT_FOUND


def test_closure_b_closure_commits_first_then_review_is_404(ctx):
    """B: 폐업 처리가 먼저 잠그고 커밋하면 기다리던 후기 작성은 최신 상태를 다시 확인해 404가 된다."""
    conn, app = ctx["conn"], ctx["app"]
    rid = imported_restaurant(ctx, 500002)
    mine = review(conn, rid, 1, 3, "공개일 때 쓴 후기")
    closure_conn, report = import_rows(ctx, closure_rows(500002), commit=False)    # 잠금 보유, 미커밋
    try:
        assert report["hidden_by_closure"] == 1
        with ThreadPoolExecutor(max_workers=3) as pool:
            writing = pool.submit(fresh_call, app, "POST", reviews_path(rid), 2, {"rating": 5, "content": "늦은 후기"})
            editing = pool.submit(fresh_call, app, "PATCH", reviews_path(rid, mine), 1, {"rating": 5})
            deleting = pool.submit(fresh_call, app, "DELETE", reviews_path(rid, mine), 1)
            try:
                wait_for_lock_wait(conn, "FROM public.restaurants", "FOR SHARE", minimum=3)
                closure_conn.commit()
            finally:
                closure_conn.rollback()     # 커밋 뒤에는 효과 없음. 검증 실패 시 잠금을 풀어 스레드가 끝나게 한다
            responses = [writing.result(TIMEOUT), editing.result(TIMEOUT), deleting.result(TIMEOUT)]
    finally:
        closure_conn.close()
    assert [(r.status_code, r.json()) for r in responses] == [(404, NOT_FOUND)] * 3
    assert count(conn, rid) == 1 and row(conn, mine)[:2] == (3, "공개일 때 쓴 후기")


def test_closure_c_other_restaurants_and_reviewers_do_not_block(ctx, monkeypatch):
    """C: 다른 음식점의 폐업 처리나 같은 음식점의 다른 회원 후기 작성은 서로 기다리지 않는다 (전역 잠금 없음)."""
    from app.repositories import restaurant_repository as repo

    conn, app = ctx["conn"], ctx["app"]
    closing_rid = imported_restaurant(ctx, 500003)
    other = restaurant(conn, "영업중식당")
    closure_conn, _ = import_rows(ctx, closure_rows(500003), commit=False)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            response = pool.submit(fresh_call, app, "POST", reviews_path(other), 1, {"rating": 5, "content": "영향 없음"})
            try:
                assert response.result(TIMEOUT).status_code == 201
            finally:
                closure_conn.rollback()     # 검증 실패 시에도 스레드 종료 대기 전에 잠금을 푼다
    finally:
        closure_conn.rollback()
        closure_conn.close()
    assert q(conn, "SELECT visibility FROM public.restaurants WHERE restaurant_id = %s", (closing_rid,)) == [
        ("VISIBLE",)]                                                    # 롤백했으므로 그대로

    pause = Pause(monkeypatch, repo, "insert_review")
    with ThreadPoolExecutor(max_workers=2) as pool, pause:
        holding = pool.submit(fresh_call, app, "POST", reviews_path(other), 2, {"rating": 3, "content": "잠금 보유"})
        pause.wait_reached()                                  # 회원 2가 음식점 FOR SHARE를 쥔 채 커밋 전
        another = pool.submit(fresh_call, app, "POST", reviews_path(other), 3, {"rating": 4, "content": "동시 작성"})
        assert another.result(TIMEOUT).status_code == 201       # 회원 2의 커밋을 기다리지 않고 끝난다
        pause.release.set()
        assert holding.result(TIMEOUT).status_code == 201
    assert count(conn, other) == 3


# ---------------------------------------------------------------- 트랜잭션: 강제 오류 -------------------------------
@pytest.mark.parametrize("method, failing", [
    ("POST", "review_stats"),
    ("PATCH", "get_review"),
    ("DELETE", "review_stats"),
])
def test_forced_error_rolls_back_everything_and_pool_is_reusable(ctx, monkeypatch, method, failing):
    from app.repositories import restaurant_repository as repo

    conn, app = ctx["conn"], ctx["app"]
    rid = restaurant(conn, "오류식당")
    existing = review(conn, rid, 1, 3, "기존 후기") if method != "POST" else None
    before = q(conn, "SELECT review_id, rating, content, updated_at FROM public.restaurant_reviews ORDER BY 1")

    def boom(*args, **kwargs):
        raise RuntimeError("강제 오류")

    original = getattr(repo, failing)
    monkeypatch.setattr(repo, failing, boom)
    path = reviews_path(rid, existing) if existing else reviews_path(rid)
    body = {"POST": {"rating": 5, "content": "저장되면 안 됨"}, "PATCH": {"rating": 1, "content": "바뀌면 안 됨"},
            "DELETE": None}[method]
    for _ in range(6):                                       # 풀 크기(4)보다 많이 실패시켜도 연결이 반환된다
        # main.py의 전역 RuntimeError 처리기가 내부 내용을 숨기고 503 + 일반 안내 문구로 응답한다
        response = fresh_call(app, method, path, 1, body)
        assert response.status_code == 503 and "강제 오류" not in response.text
    assert q(conn, "SELECT review_id, rating, content, updated_at FROM public.restaurant_reviews ORDER BY 1") == before
    assert_no_open_transactions(conn)

    monkeypatch.setattr(repo, failing, original)      # fixture의 DB 환경변수는 그대로 두고 함수만 복원
    response = fresh_call(app, method, path, 1, body)
    assert response.status_code == (201 if method == "POST" else 200), response.text
