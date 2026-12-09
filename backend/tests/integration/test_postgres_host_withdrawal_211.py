"""Issue #211: 모임장 회원 탈퇴 시 일반 모임 모집글 정리(HOST_WITHDRAWN)를 실제 PostgreSQL에서 검증한다.

PLAYMATE_HOST_WITHDRAWAL_TEST_DB_URL에 이 테스트 전용 로컬 일회용 DB(127.0.0.1/localhost, DB 이름에 test 포함)를
줄 때만 실행한다. withdraw_member가 public 스키마를 명시하므로 그 DB의 public 스키마를 지우고 다시 만든다.
그래서 마이그레이션을 적용해 둔 공용 로컬 테스트 DB(PLAYMATE_LOCAL_TEST_DB_URL)와 같은 DB를 쓰지 않는다. (공용 DB 사용 금지)
예) docker run -d --rm -e POSTGRES_PASSWORD=test -p 55433:5432 postgres:18
    psql: CREATE DATABASE pm211_test;
    PLAYMATE_HOST_WITHDRAWAL_TEST_DB_URL=postgresql://postgres:test@127.0.0.1:55433/pm211_test
    (postgresql+psycopg:// 형식도 받는다)

검증 범위: 정리 대상(일반 모임장 모임만), 모집 화면 차단, 마이페이지 이력 보존, 롤백,
참여·직접 삭제와의 동시 실행(실제 잠금 대기를 pg_stat_activity로 확인).
"""
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import psycopg2
import pytest
from fastapi import HTTPException
from psycopg2.extras import RealDictCursor
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from backend.app.core.database import Base
# ORM 테이블 등록용 import (Base.metadata.create_all 대상)
import backend.app.models.comment  # noqa: F401
import backend.app.models.member  # noqa: F401
import backend.app.models.notification  # noqa: F401
import backend.app.models.post_reaction  # noqa: F401
import backend.app.models.recruit  # noqa: F401
import backend.app.models.recruit_program  # noqa: F401
from backend.app.models.post import POST_STATUS_HOST_WITHDRAWN, Post
from backend.app.repositories.recruit_program_repository import ProgramRepository
from backend.app.routers import mypage
from backend.app.schemas.mypage import MyMeetupPageResponse
from backend.app.schemas.recruit import RecruitUpdate
from backend.app.services import member_service
from backend.app.services import recruit as recruit_service
from backend.app.services import recruit_member as member_join_service
from backend.tests.local_test_db import require_local_test_db_url

HOST_WITHDRAWAL_DB_ENV = "PLAYMATE_HOST_WITHDRAWAL_TEST_DB_URL"

H, P, O, A, L, NEW = 1, 2, 3, 4, 5, 6          # 모임장, 참여자, 다른 모임장, 관리자, 프로그램 팀장, 새 참여자
DISCORD = {H: "1001", P: "1002", O: "1003", A: "1004", L: "1005", NEW: "1006"}
R_OPEN, R_ENDED, R_DELETED, R_OTHER, R_USER_PROGRAM, R_ADMIN_PROGRAM, R_OTHER_PROGRAM = 11, 12, 13, 14, 15, 16, 17
BOARD_POST = 90

EXTRA_DDL = """
ALTER TABLE members ADD COLUMN IF NOT EXISTS discord_id VARCHAR(30) UNIQUE;
ALTER TABLE members ADD COLUMN IF NOT EXISTS course VARCHAR(40);
ALTER TABLE members ADD COLUMN IF NOT EXISTS cohort INTEGER;
CREATE TABLE member_enrollments (enrollment_id BIGINT PRIMARY KEY, member_id BIGINT REFERENCES members);
CREATE TABLE enrollment_verifications (verification_id BIGINT PRIMARY KEY,
                                       enrollment_id BIGINT REFERENCES member_enrollments);
CREATE TABLE member_career_specs (member_id BIGINT PRIMARY KEY REFERENCES members);
CREATE TABLE member_levels (member_id BIGINT PRIMARY KEY REFERENCES members, total_xp INTEGER);
-- 마이페이지 댓글·좋아요 목록이 LEFT JOIN 하는 표시용 테이블 (운영 스키마의 필요한 컬럼만)
CREATE TABLE IF NOT EXISTS boards (board_id BIGINT PRIMARY KEY, board_name VARCHAR(50));
CREATE TABLE IF NOT EXISTS career (post_id BIGINT PRIMARY KEY REFERENCES posts, category_code VARCHAR(30));
"""

SEED = """
INSERT INTO members (member_id, discord_id, nickname, member_status, role_code, course, cohort) VALUES
  (1, '1001', 'host', 'ACTIVE', 'USER', 'c', 1), (2, '1002', 'guest', 'ACTIVE', 'USER', 'c', 1),
  (3, '1003', 'other', 'ACTIVE', 'USER', 'c', 1), (4, '1004', 'admin', 'ACTIVE', 'ADMIN', 'c', 1),
  (5, '1005', 'leader', 'ACTIVE', 'USER', 'c', 1), (6, '1006', 'new', 'ACTIVE', 'USER', 'c', 1);
INSERT INTO posts (post_id, author_member_id, post_type, title, post_status, deleted_at) VALUES
  (11, 1, 'RECRUIT', '모집 중 일반 모임', NULL, NULL),
  (12, 1, 'RECRUIT', '끝난 일반 모임', NULL, NULL),
  (13, 1, 'RECRUIT', '직접 삭제한 모임', 'DELETED', TIMESTAMP '2026-12-01 10:00'),
  (14, 3, 'RECRUIT', '다른 회원의 모임', NULL, NULL),
  (15, 1, 'RECRUIT', '회원 개설 프로젝트', 'ACTIVE', NULL),
  (16, 4, 'RECRUIT', '관리자 개설 스터디', 'ACTIVE', NULL),
  (17, 3, 'RECRUIT', '다른 회원 프로젝트(팀장 H)', 'ACTIVE', NULL),
  (90, 1, 'BOARD', '자유게시판 글', 'PUBLISHED', NULL);
INSERT INTO recruits (recruit_id, post_id, recruit_mode, category, capacity, state, deadline_at) VALUES
  (11, 11, 'regular', 'sports', 10, 'OPEN', now() + interval '3 days'),
  (12, 12, 'short', 'game', 10, 'CLOSED', now() - interval '30 days'),
  (13, 13, 'regular', 'sports', 10, 'CLOSED', now() - interval '1 day'),
  (14, 14, 'regular', 'sports', 10, 'OPEN', now() + interval '3 days'),
  (15, 15, 'regular', 'project', 10, 'OPEN', now() + interval '3 days'),
  (16, 16, 'regular', 'study', 10, 'OPEN', now() + interval '3 days'),
  (17, 17, 'regular', 'project', 10, 'OPEN', now() + interval '3 days');
-- 수정 검증(정기 모임 요일·시간, 마감 < 첫 모임)을 통과하는 일정
UPDATE recruits SET regular_days = ARRAY['월','화','수','목','금','토','일'],
                    regular_time = '19:00',
                    regular_start_date = (now() + interval '10 days')::date WHERE recruit_id = 11;
INSERT INTO recruit_members (recruit_id, member_id, role, status, joined_at) VALUES
  (11, 1, 'HOST', 'JOINED', now()), (11, 2, 'MEMBER', 'JOINED', now()),
  (12, 1, 'HOST', 'JOINED', now()), (12, 2, 'MEMBER', 'JOINED', now()),
  (13, 1, 'HOST', 'JOINED', now()),
  (14, 3, 'HOST', 'JOINED', now()), (14, 1, 'MEMBER', 'JOINED', now()),
  (15, 1, 'HOST', 'JOINED', now()),
  (16, 5, 'MEMBER', 'JOINED', now()), (16, 1, 'MEMBER', 'JOINED', now()),
  (17, 3, 'HOST', 'JOINED', now()), (17, 1, 'MEMBER', 'JOINED', now());
INSERT INTO recruit_programs (recruit_id, starts_at, ends_at, schedule_version, lifecycle_status, payload, details) VALUES
  (15, now() + interval '7 days', now() + interval '60 days', 1, 'RECRUITING', '{}', '{}'),
  (16, now() + interval '7 days', now() + interval '60 days', 1, 'RECRUITING', '{}', '{}'),
  (17, now() + interval '7 days', now() + interval '60 days', 1, 'RECRUITING', '{}', '{}');
INSERT INTO comments (comment_id, post_id, author_member_id, body, created_at, updated_at) VALUES
  (500, 14, 1, '다른 모임에 남긴 댓글', now(), now()), (501, 90, 1, '게시판 댓글', now(), now());
"""


@pytest.fixture(scope="module")
def db_url():
    raw = require_local_test_db_url(HOST_WITHDRAWAL_DB_ENV)
    # 다른 로컬 DB 테스트처럼 postgresql:// 주소를 받고, SQLAlchemy 엔진은 psycopg(3) 드라이버로 연다.
    url = make_url(raw).set(drivername="postgresql+psycopg")
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text(EXTRA_DDL))
    engine.dispose()
    # withdraw_member가 맛집 스크랩도 지우므로(Issue #228) 운영과 같은 071 마이그레이션을 그대로 적용한다.
    # 071은 자체 BEGIN/COMMIT과 :: 캐스트를 포함하므로 SQLAlchemy text()가 아닌 autocommit 연결로 원문을 실행한다.
    migration = (Path(__file__).resolve().parents[3] / "database" / "sql" / "071_restaurants.sql").read_text(
        encoding="utf-8")
    connection = psycopg2.connect(raw)
    try:
        connection.autocommit = True
        with connection.cursor() as cur:
            cur.execute(migration)
    finally:
        connection.close()
    return url


@pytest.fixture
def env(db_url):
    engine = create_engine(db_url, connect_args={"application_name": "orm211"})
    with engine.begin() as conn:
        # 실패한 테스트가 남긴 연결이 있어도 무한정 기다리지 않는다
        conn.execute(text("SET LOCAL lock_timeout = '10s'"))
        tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
        conn.execute(text(f"TRUNCATE {tables}, member_enrollments, enrollment_verifications, "
                          "member_career_specs, member_levels CASCADE"))
        conn.execute(text(SEED))
    url = make_url(db_url)
    dsn = dict(host=url.host, port=url.port, user=url.username, password=url.password, dbname=url.database)
    environment = Env(engine, sessionmaker(bind=engine, expire_on_commit=False), dsn)
    yield environment
    environment.release()
    engine.dispose()


class Env:
    def __init__(self, engine, Session, dsn):
        self.engine, self._Session, self.dsn = engine, Session, dsn
        self._sessions, self._events = [], []

    def Session(self):
        session = self._Session()
        self._sessions.append(session)
        return session

    def event(self):
        event = threading.Event()
        self._events.append(event)
        return event

    def release(self):
        """실패한 테스트도 멈춘 트랜잭션을 풀고 세션을 닫는다 (다음 테스트가 잠금을 기다리지 않게)."""
        for event in self._events:
            event.set()
        time.sleep(0.2)
        for session in self._sessions:
            try:
                session.rollback()
            finally:
                session.close()

    def sql(self, query, **params):
        with self.engine.connect() as conn:
            return conn.execute(text(query), params).mappings().all()

    def post(self, post_id):
        return self.sql("SELECT post_status, deleted_at FROM posts WHERE post_id = :p", p=post_id)[0]

    def recruit_state(self, recruit_id):
        return self.sql("SELECT state FROM recruits WHERE recruit_id = :r", r=recruit_id)[0]["state"]

    def cursor_factory(self, app="withdraw211", pause=None, paused=None, fail_on=None, pause_before=None):
        """member_service.db_cursor 대역: 테스트 DB에 psycopg2 RealDictCursor로 연결한다 (운영 코드와 같은 커서 형식).

        pause가 있으면 본문이 끝난 뒤 commit 직전에 기다린다 (잠금을 잡은 채 멈춘 트랜잭션).
        fail_on 문자열이 포함된 SQL을 실행하면 오류를 낸다 (탈퇴 중 DB 오류 재현).
        pause_before 문자열이 포함된 SQL을 실행하기 직전에 멈춘다 (앞 문장의 잠금만 잡은 상태 재현).
        """
        dsn = self.dsn

        @contextmanager
        def factory(commit=False, **_):
            conn = psycopg2.connect(**dsn, application_name=app)
            try:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    if fail_on:
                        yield FailingCursor(cur, fail_on)
                    elif pause_before:
                        yield PausingCursor(cur, pause_before, pause, paused)
                    else:
                        yield cur
                if pause is not None and not pause_before:
                    paused.set()
                    assert pause.wait(15), "테스트가 트랜잭션을 풀지 않았습니다"
                if commit:
                    conn.commit()
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.close()
        return factory

    def withdraw(self, member_id, **kwargs):
        original = member_service.db_cursor
        member_service.db_cursor = self.cursor_factory(**kwargs)
        try:
            return member_service.withdraw_member(member_id, DISCORD[member_id])
        finally:
            member_service.db_cursor = original

    def waiting(self, app):
        for _ in range(200):
            rows = self.sql("SELECT count(*) AS n FROM pg_stat_activity "
                            "WHERE application_name = :a AND wait_event_type = 'Lock'", a=app)
            if rows[0]["n"]:
                return True
            time.sleep(0.05)
        return False


class FailingCursor:
    def __init__(self, cursor, needle):
        self._cursor, self._needle = cursor, needle

    def execute(self, query, params=None):
        if self._needle in query:
            raise psycopg2.OperationalError("테스트: 탈퇴 중 DB 오류")
        return self._cursor.execute(query, params)

    def __getattr__(self, name):
        return getattr(self._cursor, name)


class PausingCursor:
    def __init__(self, cursor, needle, pause, paused):
        self._cursor, self._needle, self._pause, self._paused = cursor, needle, pause, paused

    def execute(self, query, params=None):
        if self._needle in query:
            self._paused.set()
            assert self._pause.wait(15), "테스트가 트랜잭션을 풀지 않았습니다"
        return self._cursor.execute(query, params)

    def __getattr__(self, name):
        return getattr(self._cursor, name)


def run_in_thread(target):
    box = {}

    def runner():
        try:
            box["result"] = target()
        except BaseException as error:  # noqa: BLE001 - 결과를 메인 스레드에서 검사한다
            box["error"] = error
    thread = threading.Thread(target=runner)
    thread.start()
    return thread, box


# ---------------------------------------------------------------- 정리 범위
def test_host_withdrawal_closes_only_own_general_meetups(env):
    assert env.withdraw(H) is True

    for recruit_id in (R_OPEN, R_ENDED):  # 모집 중·종료된 일반 모임 모두, 여러 개 한 번에
        row = env.post(recruit_id)
        assert row["post_status"] == POST_STATUS_HOST_WITHDRAWN
        assert row["deleted_at"] is None, "마이페이지 이력 보존: deleted_at은 직접 삭제만 기록"
        assert env.recruit_state(recruit_id) == "CLOSED"
    deleted = env.post(R_DELETED)
    assert deleted["post_status"] == "DELETED" and deleted["deleted_at"] is not None, "직접 삭제 상태 유지"
    assert env.post(R_OTHER)["post_status"] is None, "다른 회원의 모임 유지"
    assert env.recruit_state(R_OTHER) == "OPEN"
    for program in (R_USER_PROGRAM, R_ADMIN_PROGRAM, R_OTHER_PROGRAM):
        assert env.post(program)["post_status"] == "ACTIVE", "프로그램형은 이번 범위에서 제외"
        assert env.recruit_state(program) == "OPEN"
    assert env.post(BOARD_POST) == {"post_status": "PUBLISHED", "deleted_at": None}, "일반 게시글 유지"
    comments = env.sql("SELECT comment_id, deleted_at FROM comments ORDER BY comment_id")
    assert [dict(c) for c in comments] == [{"comment_id": 500, "deleted_at": None},
                                          {"comment_id": 501, "deleted_at": None}], "댓글 유지"
    members = env.sql("SELECT recruit_id, role, status FROM recruit_members WHERE recruit_id IN (11, 12) "
                      "ORDER BY recruit_id, member_id")
    assert [m["status"] for m in members] == ["JOINED"] * 4, "참여 상태는 바꾸지 않는다 (Discord 권한 유지)"
    host = env.sql("SELECT discord_id, member_status FROM members WHERE member_id = :m", m=H)[0]
    assert host == {"discord_id": "w1", "member_status": "WITHDRAWN"}, "기존 비식별화 유지"


def test_second_withdrawal_attempt_changes_nothing(env):
    assert env.withdraw(H) is True
    before = env.sql("SELECT post_id, post_status, updated_at FROM posts ORDER BY post_id")
    assert env.withdraw(H) is False, "이미 탈퇴한 회원(discord_id 불일치)은 다시 처리하지 않는다"
    assert env.sql("SELECT post_id, post_status, updated_at FROM posts ORDER BY post_id") == before


@pytest.mark.parametrize("member_id", [P, A, L, O])
def test_non_host_withdrawals_keep_meetups(env, member_id):
    """참여자, 관리자(관리자 개설 프로그램), 프로그램 팀장 탈퇴는 남의 모임을 정리하지 않는다.
    O는 일반 모임(14)과 프로그램(17)의 개설자다: 일반 모임만 정리되고 프로그램은 유지된다."""
    assert env.withdraw(member_id) is True
    expected_withdrawn = {R_OTHER} if member_id == O else set()
    statuses = {r["post_id"]: r["post_status"] for r in env.sql("SELECT post_id, post_status FROM posts")}
    assert {pid for pid, s in statuses.items() if s == POST_STATUS_HOST_WITHDRAWN} == expected_withdrawn
    assert statuses[R_ADMIN_PROGRAM] == "ACTIVE" and statuses[R_OTHER_PROGRAM] == "ACTIVE"


def test_withdrawal_failure_rolls_back_meetup_cleanup(env):
    with pytest.raises(psycopg2.OperationalError):
        env.withdraw(H, fail_on="member_career_specs")
    assert env.post(R_OPEN)["post_status"] is None
    assert env.recruit_state(R_OPEN) == "OPEN"
    assert env.sql("SELECT member_status FROM members WHERE member_id = :m", m=H)[0]["member_status"] == "ACTIVE"


# ---------------------------------------------------------------- 모집 화면 차단과 이력 보존
def test_host_withdrawn_meetup_is_hidden_from_meetup_apis(env):
    env.withdraw(H)
    db = env.Session()
    try:
        listed = {item["recruit_id"] for item in recruit_service.get_recruits(db)}
        assert R_OPEN not in listed and R_ENDED not in listed and R_OTHER in listed
        for call in (lambda: recruit_service.get_recruit(db, R_OPEN),
                     lambda: recruit_service.get_recruit_post(db, R_OPEN),      # 좋아요·스크랩·댓글 공통 진입점
                     lambda: recruit_service.update_recruit(db, R_OPEN, RecruitUpdate(title="수정")),
                     lambda: recruit_service.delete_recruit(db, R_OPEN)):
            with pytest.raises(HTTPException) as error:
                call()
            assert error.value.status_code == 404
            db.rollback()
        with pytest.raises(HTTPException) as error:
            member_join_service.join_recruit(db, R_OPEN, NEW)
        assert error.value.status_code == 400, "모집이 닫혀 신규 참여 불가"
        db.rollback()
        visible = set(db.scalars(select(Post.post_id).where(ProgramRepository.visible_post())).all())
        assert R_OPEN not in visible and R_OTHER in visible, "프로젝트·스터디 통합 목록 필터도 제외"
    finally:
        db.close()
    assert env.post(R_OPEN)["post_status"] == POST_STATUS_HOST_WITHDRAWN, "삭제 API가 DELETED로 덮어쓰지 않음"
    assert env.sql("SELECT count(*) AS n FROM recruit_members WHERE member_id = :m", m=NEW)[0]["n"] == 0


def test_participant_mypage_history_is_preserved(env):
    env.withdraw(H)
    original = mypage.db_cursor
    mypage.db_cursor = env.cursor_factory(app="mypage211")
    # 참여자 P가 탈퇴 정리된 모임 글과 다른 사람의 모임 글에 남긴 댓글·좋아요
    with env.engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO comments (comment_id, post_id, author_member_id, body, created_at, updated_at)
            VALUES (510, :mine, :p, '탈퇴 정리된 모임 댓글', now(), now()),
                   (511, :other, :p, '다른 모임 댓글', now(), now())
        """), {"mine": R_OPEN, "other": R_OTHER, "p": P})
        conn.execute(text("""
            INSERT INTO post_reactions (post_id, member_id, reaction_type, created_at)
            VALUES (:mine, :p, 'LIKE', now()), (:other, :p, 'LIKE', now())
        """), {"mine": R_OPEN, "other": R_OTHER, "p": P})
    try:
        meetups = mypage.get_my_meetups(page=1, page_size=10, member_id=P)
        comments = mypage.get_my_comments(page=1, page_size=10, member_id=P)
        likes = mypage.get_my_liked_posts_dashboard_v1(page=1, page_size=10, member_id=P)
        summary = mypage.get_my_activity_summary(member_id=P)
    finally:
        mypage.db_cursor = original
    # 참여 기록은 유지하고, 모임장 탈퇴로 종료된 모임만 표시 필드로 구분한다
    assert {item["recruit_id"] for item in meetups["items"]} == {R_OPEN, R_ENDED}
    assert {item["state"] for item in meetups["items"]} == {"CLOSED"}
    assert {item["recruit_id"]: item["host_withdrawn"] for item in meetups["items"]} == {
        R_OPEN: True, R_ENDED: True}
    MyMeetupPageResponse.model_validate(meetups)
    # 댓글·좋아요 기록도 남기되, 볼 수 없는 모임 상세로 가는 recruit_id는 비운다
    assert {c["post_id"]: c["recruit_id"] for c in comments["items"]} == {R_OPEN: None, R_OTHER: R_OTHER}
    assert {item["post_id"]: item["recruit_id"] for item in likes["items"]} == {R_OPEN: None, R_OTHER: R_OTHER}
    assert summary["meetups_count"] == 2


def test_mypage_meetups_unflagged_for_normal_close(env):
    original = mypage.db_cursor
    mypage.db_cursor = env.cursor_factory(app="mypage211")
    try:
        meetups = mypage.get_my_meetups(page=1, page_size=10, member_id=P)
    finally:
        mypage.db_cursor = original
    # 탈퇴 전: 일반 마감(R_ENDED)·모집 중(R_OPEN) 모두 기존처럼 상세 이동 대상
    assert {item["recruit_id"]: item["host_withdrawn"] for item in meetups["items"]} == {
        R_OPEN: False, R_ENDED: False}


# ---------------------------------------------------------------- 동시 실행
def test_withdraw_first_then_waiting_join_is_rejected(env):
    pause, paused = env.event(), env.event()
    tw, wbox = run_in_thread(lambda: env.withdraw(H, pause=pause, paused=paused))
    assert paused.wait(10), "탈퇴가 정리 후 commit 직전에 멈추지 않았습니다"
    db = env.Session()
    tj, jbox = run_in_thread(lambda: member_join_service.join_recruit(db, R_OPEN, NEW))
    assert env.waiting("orm211"), "참여가 탈퇴의 recruits 행 잠금을 기다리지 않았습니다"
    pause.set()
    tw.join(15), tj.join(15)
    db.close()
    assert wbox.get("result") is True
    assert isinstance(jbox.get("error"), HTTPException) and jbox["error"].status_code == 400
    assert env.sql("SELECT count(*) AS n FROM recruit_members WHERE member_id = :m", m=NEW)[0]["n"] == 0


def test_join_first_then_waiting_withdraw_keeps_new_participant(env):
    pause, paused = env.event(), env.event()
    db = env.Session()
    real_commit = db.commit

    def paused_commit():
        paused.set()
        assert pause.wait(15)
        real_commit()
    db.commit = paused_commit
    tj, jbox = run_in_thread(lambda: member_join_service.join_recruit(db, R_OPEN, NEW))
    assert paused.wait(10)
    tw, wbox = run_in_thread(lambda: env.withdraw(H))
    assert env.waiting("withdraw211"), "탈퇴가 참여의 recruits 행 잠금을 기다리지 않았습니다"
    pause.set()
    tj.join(15), tw.join(15)
    db.close()
    assert "error" not in jbox and wbox.get("result") is True
    assert env.post(R_OPEN)["post_status"] == POST_STATUS_HOST_WITHDRAWN
    joined = env.sql("SELECT status FROM recruit_members WHERE recruit_id = :r AND member_id = :m", r=R_OPEN, m=NEW)
    assert joined[0]["status"] == "JOINED", "탈퇴 전에 확정된 참여는 유지"


def test_withdraw_first_then_waiting_direct_delete_keeps_host_withdrawn(env):
    pause, paused = env.event(), env.event()
    tw, wbox = run_in_thread(lambda: env.withdraw(H, pause=pause, paused=paused))
    assert paused.wait(10)
    db = env.Session()
    td, dbox = run_in_thread(lambda: recruit_service.delete_recruit(db, R_OPEN))
    assert env.waiting("orm211"), "직접 삭제가 탈퇴의 recruits 행 잠금을 기다리지 않았습니다"
    pause.set()
    tw.join(15), td.join(15)
    db.close()
    assert wbox.get("result") is True
    assert isinstance(dbox.get("error"), HTTPException) and dbox["error"].status_code == 404
    assert env.post(R_OPEN) == {"post_status": POST_STATUS_HOST_WITHDRAWN, "deleted_at": None}, \
        "탈퇴 정리 상태를 DELETED로 덮어쓰지 않는다 (Discord 채널 유지)"


def test_direct_delete_first_then_waiting_withdraw_keeps_deleted(env):
    pause, paused = env.event(), env.event()
    db = env.Session()
    real_commit = db.commit

    def paused_commit():
        paused.set()
        assert pause.wait(15)
        real_commit()
    db.commit = paused_commit
    td, dbox = run_in_thread(lambda: recruit_service.delete_recruit(db, R_OPEN))
    assert paused.wait(10)
    tw, wbox = run_in_thread(lambda: env.withdraw(H))
    assert env.waiting("withdraw211"), "탈퇴가 직접 삭제의 recruits 행 잠금을 기다리지 않았습니다"
    pause.set()
    td.join(15), tw.join(15)
    db.close()
    assert "error" not in dbox and wbox.get("result") is True, (dbox, wbox)
    row = env.post(R_OPEN)
    assert row["post_status"] == "DELETED" and row["deleted_at"] is not None, "직접 삭제 정책(채널 삭제) 유지"
    assert env.post(R_ENDED)["post_status"] == POST_STATUS_HOST_WITHDRAWN, "다른 모임은 정상 정리"


def test_direct_delete_then_withdrawal_keeps_deleted(env):
    db = env.Session()
    try:
        recruit_service.delete_recruit(db, R_OPEN)
    finally:
        db.close()
    assert env.withdraw(H) is True
    assert env.post(R_OPEN)["post_status"] == "DELETED"


# ---------------------------------------------------------------- 모임 수정과의 경합 (잠금 순서 recruits → posts)
def paused_commit_session(env, pause, paused):
    """commit 직전(변경을 flush해 행 잠금을 잡은 뒤) 멈추는 세션."""
    db = env.Session()
    real_commit = db.commit

    def paused_commit():
        db.flush()
        paused.set()
        assert pause.wait(15)
        real_commit()
    db.commit = paused_commit
    return db


def deadlocks(env):
    return env.sql("SELECT deadlocks FROM pg_stat_database WHERE datname = current_database()")[0]["deadlocks"]


@pytest.mark.parametrize("changes", [{"title": "수정", "place": "새 장소"}, {"title": "수정", "capacity": 20}],
                         ids=["no-capacity", "capacity"])
def test_withdraw_holding_recruit_lock_then_update_has_no_deadlock(env, changes):
    """탈퇴가 recruits 행만 잠근 순간(posts 변경 전)에 수정이 들어와도 교착 없이 직렬화된다.
    수정이 posts를 먼저 쓰면(잠금 순서 posts → recruits) 이 시점에서 교착이 난다."""
    before = deadlocks(env)
    pause, paused = env.event(), env.event()
    tw, wbox = run_in_thread(lambda: env.withdraw(H, pause=pause, paused=paused, pause_before="UPDATE public.posts"))
    assert paused.wait(10), "탈퇴가 recruits 행을 잠근 뒤 멈추지 않았습니다"
    db = env.Session()
    tu, ubox = run_in_thread(lambda: recruit_service.update_recruit(db, R_OPEN, RecruitUpdate(**changes)))
    assert env.waiting("orm211"), "수정이 탈퇴의 recruits 행 잠금을 기다리지 않았습니다"
    pause.set()
    tw.join(15), tu.join(15)
    assert not tw.is_alive() and not tu.is_alive()
    assert wbox.get("result") is True, wbox
    assert isinstance(ubox.get("error"), HTTPException) and ubox["error"].status_code == 404, ubox
    assert deadlocks(env) == before, "교착이 발생하면 안 된다"
    row = env.sql("SELECT p.title, p.post_status, r.place, r.capacity, r.state FROM posts p "
                  "JOIN recruits r ON r.post_id = p.post_id WHERE r.recruit_id = :r", r=R_OPEN)[0]
    assert row["post_status"] == POST_STATUS_HOST_WITHDRAWN and row["state"] == "CLOSED"
    assert row["title"] == "모집 중 일반 모임" and row["capacity"] == 10, "숨김 모임은 수정되지 않는다"


def test_withdraw_first_then_waiting_update_is_rejected(env):
    pause, paused = env.event(), env.event()
    tw, wbox = run_in_thread(lambda: env.withdraw(H, pause=pause, paused=paused))
    assert paused.wait(10)
    db = env.Session()
    recruit_service.get_recruit_post(db, R_OPEN)  # 수정 API처럼 소유자 확인으로 글을 먼저 읽어 둔다 (세션 캐시)
    tu, ubox = run_in_thread(lambda: recruit_service.update_recruit(db, R_OPEN, RecruitUpdate(title="수정")))
    assert env.waiting("orm211"), "정원 변경 없는 수정도 recruits 행 잠금을 기다려야 한다"
    pause.set()
    tw.join(15), tu.join(15)
    assert wbox.get("result") is True
    assert isinstance(ubox.get("error"), HTTPException) and ubox["error"].status_code == 404, \
        "잠금 뒤 최신 글 상태(HOST_WITHDRAWN)를 다시 읽어 거부한다 (세션 캐시의 예전 상태로 판단하지 않음)"
    assert env.post(R_OPEN)["post_status"] == POST_STATUS_HOST_WITHDRAWN
    assert env.sql("SELECT title FROM posts WHERE post_id = :p", p=R_OPEN)[0]["title"] == "모집 중 일반 모임"


def test_update_first_then_waiting_withdraw_cleans_up(env):
    before = deadlocks(env)
    pause, paused = env.event(), env.event()
    db = paused_commit_session(env, pause, paused)
    tu, ubox = run_in_thread(
        lambda: recruit_service.update_recruit(db, R_OPEN, RecruitUpdate(title="수정됨", place="새 장소")))
    assert paused.wait(10)
    tw, wbox = run_in_thread(lambda: env.withdraw(H))
    assert env.waiting("withdraw211"), "탈퇴가 수정의 recruits 행 잠금을 기다리지 않았습니다"
    pause.set()
    tu.join(15), tw.join(15)
    assert "error" not in ubox and wbox.get("result") is True, (ubox, wbox)
    assert deadlocks(env) == before
    row = env.sql("SELECT p.title, p.post_status, r.state FROM posts p JOIN recruits r ON r.post_id = p.post_id "
                  "WHERE r.recruit_id = :r", r=R_OPEN)[0]
    assert row == {"title": "수정됨", "post_status": POST_STATUS_HOST_WITHDRAWN, "state": "CLOSED"}, \
        "먼저 확정된 수정은 남고, 이후 탈퇴 정리가 적용된다"


def test_update_policy_unchanged_for_visible_meetup(env):
    """기존 수정·정원 검증 정책 회귀: 참여자 수보다 작은 정원은 거부, 정상 수정은 저장."""
    db = env.Session()
    with pytest.raises(HTTPException) as error:
        recruit_service.update_recruit(db, R_OPEN, RecruitUpdate(capacity=1))  # JOINED 2명
    assert error.value.status_code == 400
    db.rollback()
    assert recruit_service.update_recruit(db, R_OPEN, RecruitUpdate(title="정상 수정", capacity=5))
    row = env.sql("SELECT p.title, r.capacity FROM posts p JOIN recruits r ON r.post_id = p.post_id "
                  "WHERE r.recruit_id = :r", r=R_OPEN)[0]
    assert row == {"title": "정상 수정", "capacity": 5}

