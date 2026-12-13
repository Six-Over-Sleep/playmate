"""회원 탈퇴와 맛집 후기·스크랩 쓰기의 연동·경합을 실제 PostgreSQL에서 검증한다 (Issue #228, 5단계 보완).

- 탈퇴(member_service.withdraw_member)는 같은 트랜잭션에서 회원의 맛집 스크랩을 모두 지우고 후기는 남긴다.
- 맛집 쓰기 5개(후기 작성·수정·삭제, 스크랩 등록·취소)는 트랜잭션 첫 단계에서 회원 행을 FOR SHARE로 잠그며
  member_status='ACTIVE'를 다시 확인한다. 인증 뒤 탈퇴가 커밋됐거나 진행 중이면 401이다.

임시 DB·가상 회원·탈퇴용 최소 테이블은 스크랩 통합 테스트(test_postgres_restaurant_scrap_228)의 ctx fixture를 쓴다.
순서 제어는 Event로 멈추고 pg_stat_activity의 잠금 대기를 확인한 뒤 풀어 준다 (sleep 순서 가정 없음, 모든 대기에 시간 제한).
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import psycopg2
import pytest

from backend.tests.integration.test_postgres_restaurant_api_228 import q, restaurant, review
from backend.tests.integration.test_postgres_restaurant_review_228 import (
    TIMEOUT,
    Pause,
    assert_no_open_transactions,
    call,
    fresh_call,
    wait_for_lock_wait,
)
from backend.tests.integration.test_postgres_restaurant_scrap_228 import (  # noqa: F401 (ctx는 fixture)
    SESSION_EXPIRED,
    PauseBefore,
    ctx,
    scrap_path,
    scraps,
    withdraw,
)

WRITES = ["review_post", "review_patch", "review_delete", "scrap_put", "scrap_delete"]


def reviews_path(rid, review_id=None):
    return f"/api/restaurants/{rid}/reviews" + (f"/{review_id}" if review_id is not None else "")


def prepare(conn):
    """회원 1의 기존 후기·스크랩과 회원 2의 데이터를 만들고 요청 5종을 돌려준다."""
    rid = restaurant(conn, "탈퇴경합")
    other = restaurant(conn, "작성대상")                 # 회원 1이 아직 후기·스크랩하지 않은 음식점
    own = review(conn, rid, 1, 3, "탈퇴 전 후기")
    q(conn, "UPDATE public.restaurant_reviews SET created_at = '2026-12-01 09:00', updated_at = '2026-12-01 09:00' "
            "WHERE review_id = %s", (own,))
    review(conn, rid, 2, 5, "다른 회원 후기")
    q(conn, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id) VALUES (%s, 1), (%s, 2)", (rid, rid))
    requests = {
        "review_post": ("POST", reviews_path(other), {"rating": 5, "content": "탈퇴 후 작성"}),
        "review_patch": ("PATCH", reviews_path(rid, own), {"rating": 1, "content": "탈퇴 후 수정"}),
        "review_delete": ("DELETE", reviews_path(rid, own), None),
        "scrap_put": ("PUT", scrap_path(other), None),
        "scrap_delete": ("DELETE", scrap_path(rid), None),
    }
    return rid, other, own, requests


def review_rows(conn):
    return q(conn, "SELECT review_id, restaurant_id, member_id, rating, content, updated_at "
                   "FROM public.restaurant_reviews ORDER BY review_id")


def assert_nothing_written(conn, before_reviews, rid):
    """탈퇴 뒤 맛집 쓰기가 하나도 반영되지 않았는지: 후기는 그대로, 탈퇴 회원 스크랩 0개, 다른 회원 스크랩 유지."""
    assert review_rows(conn) == before_reviews                  # 새 후기 없음, 본문·별점·updated_at·삭제 여부 그대로
    assert scraps(conn, member=1) == []
    assert [(r, m) for r, m, _ in scraps(conn)] == [(rid, 2)]


# ---------------------------------------------------------------- A. 인증 뒤 탈퇴가 먼저 커밋 ------------------------
@pytest.mark.parametrize("write", WRITES)
def test_withdrawal_committed_after_auth_rejects_write(ctx, monkeypatch, write):
    from app.repositories import restaurant_repository as repo

    conn, app = ctx["conn"], ctx["app"]
    rid, _, _, requests = prepare(conn)
    before = review_rows(conn)
    method, path, body = requests[write]
    with ThreadPoolExecutor(max_workers=1) as pool, PauseBefore(monkeypatch, repo, "lock_active_member") as pause:
        writing = pool.submit(fresh_call, app, method, path, 1, body)
        pause.wait_reached()                                    # 인증 통과, 쓰기 트랜잭션은 회원 확인 직전
        assert withdraw(1) is True                              # 실제 탈퇴 코드가 커밋
        pause.release.set()
        response = writing.result(TIMEOUT)
    assert response.status_code == 401 and response.json() == SESSION_EXPIRED
    assert_nothing_written(conn, before, rid)


# ---------------------------------------------------------------- B. 탈퇴가 진행 중 (커밋 전) ------------------------
@pytest.mark.parametrize("write", WRITES)
def test_write_waits_for_withdrawal_in_progress_then_401(ctx, monkeypatch, write):
    from app.services import member_service

    conn, app = ctx["conn"], ctx["app"]
    rid, _, _, requests = prepare(conn)
    before = review_rows(conn)
    method, path, body = requests[write]
    pause = Pause(monkeypatch, member_service, "_close_hosted_meetups")    # 회원 UPDATE 직후, 탈퇴 트랜잭션 안
    with ThreadPoolExecutor(max_workers=2) as pool, pause:
        withdrawing = pool.submit(withdraw, 1)
        pause.wait_reached()
        writing = pool.submit(fresh_call, app, method, path, 1, body)     # 인증은 커밋 전 ACTIVE 행을 읽고 통과
        wait_for_lock_wait(conn, "FROM public.members", "FOR SHARE")     # 회원 재확인이 탈퇴 커밋을 기다림
        pause.release.set()
        assert withdrawing.result(TIMEOUT) is True
        response = writing.result(TIMEOUT)
    assert response.status_code == 401 and response.json() == SESSION_EXPIRED
    assert_nothing_written(conn, before, rid)


# ---------------------------------------------------------------- D. 후기 쓰기가 먼저 회원을 잠금 --------------------
@pytest.mark.parametrize("method, paused_fn", [("POST", "insert_review"), ("PATCH", "update_review"),
                                               ("DELETE", "delete_review")])
def test_review_write_first_then_withdrawal(ctx, monkeypatch, method, paused_fn):
    from app.repositories import restaurant_repository as repo

    client, conn, app = ctx["client"], ctx["conn"], ctx["app"]
    rid = restaurant(conn, "후기먼저")
    review(conn, rid, 2, 3, "다른 회원")
    own = None if method == "POST" else review(conn, rid, 1, 2, "수정·삭제 대상")
    path = reviews_path(rid, own) if own else reviews_path(rid)
    body = {"POST": {"rating": 5, "content": "탈퇴 직전 작성"}, "PATCH": {"rating": 5, "content": "탈퇴 직전 수정"},
            "DELETE": None}[method]
    pause = Pause(monkeypatch, repo, paused_fn)
    with ThreadPoolExecutor(max_workers=2) as pool, pause:
        writing = pool.submit(fresh_call, app, method, path, 1, body)
        pause.wait_reached()                                    # 회원·음식점 FOR SHARE + 후기 쓰기, 커밋 전
        withdrawing = pool.submit(withdraw, 1)
        wait_for_lock_wait(conn, "UPDATE public.members")      # 탈퇴의 회원 UPDATE가 후기 커밋을 기다림
        assert not withdrawing.done()
        pause.release.set()
        response = writing.result(TIMEOUT)
        assert withdrawing.result(TIMEOUT) is True
    assert response.status_code == {"POST": 201, "PATCH": 200, "DELETE": 200}[method], response.text
    listed = call(client, "GET", reviews_path(rid), member=2).json()
    if method == "DELETE":
        assert [item["author_name"] for item in listed["items"]] == ["효원"]   # 삭제된 후기는 탈퇴로 되살아나지 않음
        assert (listed["rating_avg"], listed["review_count"]) == (3.0, 1)
        return
    mine = next(item for item in listed["items"] if item["content"].startswith("탈퇴 직전"))
    assert (mine["rating"], mine["author_id"], mine["author_name"], mine["author_avatar_url"], mine["is_owner"]) == (
        5, None, "탈퇴한 사용자", None, False)
    assert (listed["rating_avg"], listed["review_count"]) == (4.0, 2)


# ---------------------------------------------------------------- E. 스크랩 취소와 탈퇴 ------------------------------
def test_scrap_delete_first_then_withdrawal_leaves_zero(ctx, monkeypatch):
    from app.repositories import restaurant_repository as repo

    conn, app = ctx["conn"], ctx["app"]
    a, b = restaurant(conn, "가"), restaurant(conn, "나")
    q(conn, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id) VALUES (%s, 1), (%s, 1), (%s, 2)",
      (a, b, a))
    pause = Pause(monkeypatch, repo, "delete_scrap")
    with ThreadPoolExecutor(max_workers=2) as pool, pause:
        deleting = pool.submit(fresh_call, app, "DELETE", scrap_path(a), 1)
        pause.wait_reached()                                    # 회원 FOR SHARE + 스크랩 행 삭제, 커밋 전
        withdrawing = pool.submit(withdraw, 1)
        wait_for_lock_wait(conn, "UPDATE public.members")
        pause.release.set()
        assert deleting.result(TIMEOUT).json() == {"restaurant_id": a, "scrapped_by_me": False}
        assert withdrawing.result(TIMEOUT) is True             # 교착·무한 대기 없음
    assert scraps(conn, member=1) == []
    assert [(r, m) for r, m, _ in scraps(conn)] == [(a, 2)]
    # 탈퇴가 먼저 진행 중인 경우의 취소(401)는 B의 scrap_delete에서 검증한다.


# ---------------------------------------------------------------- F. 다른 회원은 막히지 않음 --------------------------
def test_withdrawal_in_progress_does_not_block_other_members(ctx, monkeypatch):
    from app.services import member_service

    conn, app = ctx["conn"], ctx["app"]
    rid = restaurant(conn, "공유식당")
    review(conn, rid, 1, 4, "탈퇴 회원 후기")
    pause = Pause(monkeypatch, member_service, "_close_hosted_meetups")
    with ThreadPoolExecutor(max_workers=4) as pool, pause:
        withdrawing = pool.submit(withdraw, 1)
        pause.wait_reached()                                    # 회원 1 행 잠금 보유, 커밋 전
        assert pool.submit(fresh_call, app, "POST", reviews_path(rid), 2,
                           {"rating": 5, "content": "영향 없음"}).result(TIMEOUT).status_code == 201
        assert pool.submit(fresh_call, app, "PUT", scrap_path(rid), 3).result(TIMEOUT).status_code == 200
        assert pool.submit(fresh_call, app, "DELETE", scrap_path(rid), 3).result(TIMEOUT).status_code == 200
        pause.release.set()
        assert withdrawing.result(TIMEOUT) is True


# ---------------------------------------------------------------- 데이터 보존 ---------------------------------------
def test_withdrawal_deletes_all_restaurant_scraps_and_keeps_reviews(ctx):
    client, conn = ctx["client"], ctx["conn"]
    public_a = restaurant(conn, "공개A")
    public_b = restaurant(conn, "공개B")
    hidden = restaurant(conn, "숨김", visibility="HIDDEN")
    closed = restaurant(conn, "폐업", business_status="CLOSED", visibility="HIDDEN")
    unverified = restaurant(conn, "미확인", business_status="UNVERIFIED")
    for rid in (public_a, public_b, hidden, closed, unverified):
        q(conn, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id) VALUES (%s, 1)", (rid,))
    for rid in (public_a, hidden):
        q(conn, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id) VALUES (%s, 2)", (rid,))
    a_reviews = [review(conn, public_a, 1, 5, "A 후기1"), review(conn, public_b, 1, 2, "A 후기2"),
                 review(conn, closed, 1, 4, "A 폐업 전 후기")]
    review(conn, public_a, 2, 3, "B 후기1")
    review(conn, closed, 2, 2, "B 후기2")
    stats = "SELECT restaurant_id, ROUND(AVG(rating)::numeric, 1), COUNT(*) FROM public.restaurant_reviews " \
            "GROUP BY restaurant_id ORDER BY 1"
    before_stats, before_reviews = q(conn, stats), review_rows(conn)
    restaurants_before = q(conn, "SELECT * FROM public.restaurants ORDER BY restaurant_id")
    b_scraps_before = scraps(conn, member=2)

    assert withdraw(1) is True
    assert scraps(conn, member=1) == []                                     # 비공개·폐업·미확인 포함 전부 삭제
    assert scraps(conn, member=2) == b_scraps_before
    assert review_rows(conn) == before_reviews                              # A·B 후기 모두 유지 (내용·시각 그대로)
    assert q(conn, stats) == before_stats
    assert q(conn, "SELECT * FROM public.restaurants ORDER BY restaurant_id") == restaurants_before

    listed = call(client, "GET", reviews_path(public_a), member=2).json()
    a_item = next(item for item in listed["items"] if item["review_id"] == a_reviews[0])
    assert (a_item["author_id"], a_item["author_name"], a_item["author_avatar_url"], a_item["is_owner"]) == (
        None, "탈퇴한 사용자", None, False)
    assert (listed["rating_avg"], listed["review_count"]) == (4.0, 2)
    assert call(client, "GET", "/api/restaurants/scraps", member=2).json()["total"] == 2      # B 정상
    assert call(client, "GET", "/api/restaurants/scraps", member=1).status_code == 401        # A 이전 세션
    assert call(client, "GET", f"/api/restaurants/{public_a}", member=1).status_code == 401


# ---------------------------------------------------------------- 탈퇴 롤백 -----------------------------------------
def seed_withdrawal_data(conn):
    """탈퇴가 지우는 다른 데이터도 함께 복구되는지 보기 위한 회원 1·2의 가상 데이터."""
    q(conn, "INSERT INTO public.notifications VALUES (1, 1, 2), (2, 2, 3)")
    q(conn, "INSERT INTO public.post_reactions VALUES (10, 1, 'LIKE'), (10, 2, 'SCRAP')")
    q(conn, "INSERT INTO public.member_career_specs VALUES (1)")


def member_snapshot(conn):
    return q(conn, "SELECT member_id, discord_id, nickname, profile_image_url, member_status, role_code "
                   "FROM public.members WHERE member_id IN (1, 2) ORDER BY 1")


def related_snapshot(conn):
    return (q(conn, "SELECT * FROM public.notifications ORDER BY 1"),
            q(conn, "SELECT * FROM public.post_reactions ORDER BY 1, 2"),
            q(conn, "SELECT * FROM public.member_career_specs ORDER BY 1"),
            scraps(conn))


def test_withdrawal_rolls_back_when_scrap_delete_fails(ctx):
    """A: 맛집 스크랩 DELETE 자체가 실패하면 탈퇴 전체가 롤백된다 (테스트 DB에만 만든 트리거로 오류 주입)."""
    client, conn = ctx["client"], ctx["conn"]
    rid = restaurant(conn, "롤백A")
    hidden = restaurant(conn, "롤백A숨김", visibility="HIDDEN")
    q(conn, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id) VALUES (%s, 1), (%s, 1), (%s, 2)",
      (rid, hidden, rid))
    seed_withdrawal_data(conn)
    members, related = member_snapshot(conn), related_snapshot(conn)
    q(conn, """
        CREATE FUNCTION test_fail_scrap_delete() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'test: restaurant_scraps delete failed'; END $$;
        CREATE TRIGGER test_fail_scrap_delete BEFORE DELETE ON public.restaurant_scraps
            FOR EACH ROW EXECUTE FUNCTION test_fail_scrap_delete();
    """)
    with pytest.raises(psycopg2.Error):
        withdraw(1)
    assert member_snapshot(conn) == members                                 # ACTIVE·discord_id·닉네임 등 그대로
    assert related_snapshot(conn) == related                               # 알림·좋아요·스펙·스크랩 모두 복구
    assert_no_open_transactions(conn)
    assert call(client, "GET", "/api/restaurants/scraps", member=1).json()["total"] == 2   # 기존 세션 유효

    q(conn, "DROP TRIGGER test_fail_scrap_delete ON public.restaurant_scraps; DROP FUNCTION test_fail_scrap_delete()")
    assert withdraw(1) is True                                              # C: 재시도 성공
    assert scraps(conn, member=1) == [] and [(r, m) for r, m, _ in scraps(conn)] == [(rid, 2)]


class FailAfterScrapDelete:
    """실제 커서를 감싸 맛집 스크랩 DELETE를 실행한 뒤(같은 트랜잭션에서 삭제를 확인하고) 예외를 낸다. COMMIT 전 실패."""

    def __init__(self, cursor, seen):
        self._cursor, self._seen = cursor, seen

    def execute(self, sql, params=None):
        result = self._cursor.execute(sql, params)
        if "DELETE FROM public.restaurant_scraps" in sql:
            self._seen["deleted"] = self._cursor.rowcount
            self._cursor.execute("SELECT COUNT(*) AS n FROM public.restaurant_scraps WHERE member_id = %s", params)
            self._seen["remaining_in_tx"] = self._cursor.fetchone()["n"]
            raise RuntimeError("test: failure after restaurant_scraps delete, before commit")
        return result

    def __getattr__(self, name):
        return getattr(self._cursor, name)


def test_withdrawal_rolls_back_scrap_delete_on_later_failure(ctx, monkeypatch):
    """B: 스크랩 DELETE가 실제로 실행된 뒤 COMMIT 전에 실패하면 스크랩·회원 상태 등 전체가 복구된다. 운영 코드 변경 없음."""
    from app.services import member_service

    client, conn, app = ctx["client"], ctx["conn"], ctx["app"]
    rid = restaurant(conn, "롤백B")
    other = restaurant(conn, "롤백B2")
    q(conn, "INSERT INTO public.restaurant_scraps (restaurant_id, member_id) VALUES (%s, 1), (%s, 1), (%s, 2)",
      (rid, other, rid))
    seed_withdrawal_data(conn)
    members, related = member_snapshot(conn), related_snapshot(conn)
    seen = {}
    real_db_cursor = member_service.db_cursor

    @contextmanager
    def failing_db_cursor(**kwargs):
        with real_db_cursor(**kwargs) as cursor:            # 실제 db_cursor(commit=True)의 트랜잭션·롤백 경로 그대로
            yield FailAfterScrapDelete(cursor, seen)

    monkeypatch.setattr(member_service, "db_cursor", failing_db_cursor)
    with pytest.raises(RuntimeError):
        withdraw(1)
    assert seen == {"deleted": 2, "remaining_in_tx": 0}                    # 롤백 전에는 실제로 지워졌었다
    assert member_snapshot(conn) == members
    assert related_snapshot(conn) == related                               # 스크랩 2건 포함 전부 복구
    assert_no_open_transactions(conn)

    monkeypatch.setattr(member_service, "db_cursor", real_db_cursor)
    for _ in range(5):                                                      # 풀 크기(4)보다 많이: 연결 재사용 가능
        assert fresh_call(app, "GET", "/api/restaurants/scraps", 1).json()["total"] == 2
    assert withdraw(1) is True                                              # C: 재시도 성공
    assert scraps(conn, member=1) == [] and [(r, m) for r, m, _ in scraps(conn)] == [(rid, 2)]
    assert call(client, "GET", "/api/restaurants/scraps", member=1).status_code == 401


# ---------------------------------------------------------------- 세션 버전 (현재 정책 기록) -----------------------------
@pytest.mark.parametrize("write", ["review_post", "scrap_put"])
def test_logout_after_auth_does_not_cancel_in_flight_write(ctx, monkeypatch, write):
    """현재 동작 기록: 인증 통과 뒤 로그아웃(session_version + 1)이 커밋돼도 이미 진행 중인 쓰기는 반영된다.

    회원 재확인은 member_status만 본다 (Service는 세션의 discord_id·session_version을 받지 않는다).
    로그아웃은 회원을 비활성화하지 않으므로 이 요청은 '로그아웃 직전에 보낸 요청'으로 처리된다. 이후 요청은 401이다.
    """
    from app.repositories import restaurant_repository as repo
    from app.services import member_service

    client, conn, app = ctx["client"], ctx["conn"], ctx["app"]
    _, other, _, requests = prepare(conn)
    method, path, body = requests[write]
    with ThreadPoolExecutor(max_workers=1) as pool, PauseBefore(monkeypatch, repo, "lock_active_member") as pause:
        writing = pool.submit(fresh_call, app, method, path, 1, body)
        pause.wait_reached()
        assert member_service.revoke_member_session(1, "1001", 0) is True    # 실제 로그아웃 무효화 코드
        pause.release.set()
        response = writing.result(TIMEOUT)
    assert response.status_code in (200, 201)
    assert call(client, "GET", "/api/restaurants/scraps", member=1).status_code == 401       # 이전 세션은 이후 401
