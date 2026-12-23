"""Code Shuffle(python-block) 4단계 독립 검수 지적(B-1~B-6) 실제 PostgreSQL 회귀 테스트.

실제 잠금 경쟁은 별도 연결이 잠금을 잡고, 서비스 스레드가 pg_locks에서 대기 중인 것을 확인한 뒤 진행한다.
환경 변수·복제 DB 규칙은 test_postgres_python_block_api.py와 같다.
"""
from __future__ import annotations

import dataclasses
import secrets
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import timedelta
from urllib.parse import urlsplit

import psycopg2
import psycopg2.errors
import psycopg2.sql
import pytest

from app.core.db_connect import db_cursor
from app.python_block import bank as bank_module
from app.python_block.bank import load_bank
from app.repositories import python_block_repository as repo
from app.services import python_block_readiness as readiness
from app.services import python_block_service as service

from backend.tests.integration.test_postgres_python_block_api import (  # noqa: F401  (픽스처 재사용)
    FORWARD,
    PUBLISH,
    Api,
    _service_env,
    _with_db,
    answer_order,
    assert_consistent,
    clone_db,
    connect,
    full_template,
    insert_started_run,
    member,
    new_member,
    pb,
    query,
    run_row,
    run_script,
    scalar,
    started,
    wrong_order,
    xp_rows,
)


@contextmanager
def held(url):
    """잠금을 쥐는 별도 트랜잭션. 끝날 때 커밋하지 않았으면 롤백한다."""
    connection = connect(url)
    connection.autocommit = False
    try:
        with connection.cursor() as cursor:
            yield connection, cursor
    finally:
        connection.rollback()
        connection.close()


class Call(threading.Thread):
    """서비스 호출을 스레드에서 실행하고 결과·예외를 보관한다."""

    def __init__(self, fn, *args):
        super().__init__(daemon=True)
        self.fn, self.args, self.value, self.error = fn, args, None, None
        self.start()

    def run(self):
        try:
            self.value = self.fn(*self.args)
        except Exception as exc:  # noqa: BLE001
            self.error = exc

    def finish(self):
        self.join(20)
        assert not self.is_alive()
        return self


def wait_blocked(url, count=1):
    limit = time.monotonic() + 10
    while time.monotonic() < limit:
        if scalar(url, """SELECT count(DISTINCT l.pid) FROM pg_locks l JOIN pg_stat_activity a USING (pid)
                          WHERE NOT l.granted AND a.datname = current_database()""") >= count:
            return
        time.sleep(0.02)
    raise AssertionError("잠금 대기가 발생하지 않았습니다")


def wait_deadline(url, run_id):
    while not scalar(url, "SELECT clock_timestamp() > deadline_at FROM python_block_runs WHERE match_id = %s",
                     (run_id,)):
        time.sleep(0.05)


def match_count(url, member_id):
    return scalar(url, "SELECT count(*) FROM game_matches WHERE host_member_id = %s", (member_id,))


# ================================================================ B-1

def test_start_reads_time_after_waiting_for_run_lock(pb, member):
    """B-1: 경기 행 잠금을 기다리는 동안 마감이 지나면 기존 경기를 돌려주지 않고 EXPIRED 확정 후 새 경기를 만든다."""
    old = insert_started_run(pb, member, seconds_ago=58)
    with held(pb) as (connection, cursor):
        cursor.execute("SELECT 1 FROM python_block_runs WHERE match_id = %s FOR UPDATE", (old,))
        call = Call(service.start_run, member, "EASY")
        wait_blocked(pb)
        assert run_row(pb, old)["deadline_at"] > scalar(pb, "SELECT clock_timestamp()")  # 대기 시작은 마감 전
        wait_deadline(pb, old)
        connection.commit()
    call.finish()
    assert call.error is None
    created, run = call.value
    assert created is True and run["run_id"] != old
    row = assert_consistent(pb, old)
    assert row["run_status"] == "EXPIRED" and row["finished_at"] == row["deadline_at"]
    assert_consistent(pb, run["run_id"])


# ================================================================ B-2

def test_replay_after_deadline_expires_run_and_keeps_first_result(pb, member):
    """B-2: 오답 제출 → 마감 경과 → 같은 요청 재전송: 최초 결과 재생 + EXPIRED 확정, 기록·점수·XP 추가 없음."""
    api = Api(member)
    run_id = insert_started_run(pb, member, seconds_ago=58)
    order, request_id = wrong_order(pb, run_id), uuid.uuid4()
    first = api.submit(run_id, order, request_id).json()
    assert first["replayed"] is False and first["run"]["run_status"] == "RUNNING"
    wait_deadline(pb, run_id)
    for _ in range(2):  # 확정 뒤 다시 보내도 같다
        response = api.submit(run_id, order, request_id)
        body = response.json()
        assert response.status_code == 200 and body["replayed"] is True
        assert (body["correct"], body["attempt_no"]) == (False, 1)
        assert body["run"]["run_status"] == "EXPIRED" and body["run"]["score"] == 0
        row = assert_consistent(pb, run_id)
        assert row["run_status"] == "EXPIRED" and row["attempts_used"] == row["attempt_rows"] == 1
        assert row["xp_status"] == "INELIGIBLE" and xp_rows(pb, member) == []


def test_reused_request_id_after_deadline_also_expires(pb, member):
    """B-2: 같은 request_id에 다른 배열이면 409를 유지하되, 마감 지난 경기의 EXPIRED 확정은 커밋된다."""
    api = Api(member)
    run_id = insert_started_run(pb, member, seconds_ago=58.5)
    request_id = uuid.uuid4()
    api.submit(run_id, wrong_order(pb, run_id), request_id)
    wait_deadline(pb, run_id)
    response = api.submit(run_id, answer_order(pb, run_id), request_id)
    assert response.status_code == 409 and response.json()["code"] == "REQUEST_ID_REUSED"
    row = assert_consistent(pb, run_id)
    assert row["run_status"] == "EXPIRED" and row["attempts_used"] == 1


@pytest.mark.parametrize("status", ["CLEARED", "FAILED"])
def test_replay_after_deadline_keeps_finished_result(pb, member, monkeypatch, status):
    """B-2: 이미 CLEARED·FAILED인 경기는 마감 뒤 재전송해도 종료 결과·XP가 바뀌지 않는다."""
    api = Api(member)
    run_id = started(api)
    order = answer_order(pb, run_id) if status == "CLEARED" else wrong_order(pb, run_id)
    for _ in range(1 if status == "CLEARED" else 3):
        request_id = uuid.uuid4()
        first = api.submit(run_id, order, request_id).json()
    assert first["run"]["run_status"] == status
    before = run_row(pb, run_id)
    monkeypatch.setattr(repo, "db_now", lambda cursor: before["deadline_at"] + timedelta(seconds=5))
    again = api.submit(run_id, order, request_id).json()
    assert again["replayed"] is True and again["attempt_no"] == first["attempt_no"]
    assert again["correct"] is first["correct"] and again["run"]["run_status"] == status
    assert run_row(pb, run_id) == before
    assert len(xp_rows(pb, member)) == (1 if status == "CLEARED" else 0)


# ================================================================ B-3

@pytest.mark.parametrize("status", ["DRAFT", "ARCHIVED"])
def test_game_closed_while_start_waits_blocks_new_run(pb, member, status):
    """B-3: 공개 상태 확인 뒤 advisory lock 대기 중 게임이 내려가면 새 경기를 만들지 않는다."""
    with held(pb) as (connection, cursor):
        repo.lock_member_start(cursor, member)
        call = Call(service.start_run, member, "EASY")
        wait_blocked(pb)
        query(pb, "UPDATE games SET status = %s WHERE slug = 'python-block'", (status,))
        connection.commit()
    call.finish()
    assert isinstance(call.error, service.PythonBlockError) and call.error.code == "GAME_NOT_PUBLISHED"
    assert match_count(pb, member) == 0


def test_uncommitted_status_change_is_serialized_with_start(pb, member):
    """B-3: 운영자의 상태 변경이 커밋 전이면 새 경기 생성 직전에 기다렸다가 최신 상태로 판정한다."""
    with held(pb) as (connection, cursor):
        cursor.execute("UPDATE games SET status = 'DRAFT' WHERE slug = 'python-block'")
        call = Call(service.start_run, member, "EASY")
        wait_blocked(pb)
        connection.commit()
    call.finish()
    assert isinstance(call.error, service.PythonBlockError) and call.error.code == "GAME_NOT_PUBLISHED"
    assert match_count(pb, member) == 0


def test_publish_lock_is_minimal(pb, member):
    """B-3: 생성 중에는 상태 변경만 기다리고, 다른 회원의 시작·FK 확인은 막지 않는다."""
    with db_cursor(commit=True) as cursor:
        assert repo.lock_game(cursor)["status"] == "PUBLISHED"
        with held(pb) as (_, other):
            other.execute("SET LOCAL lock_timeout = '200ms'")
            with pytest.raises(psycopg2.errors.LockNotAvailable):
                other.execute("UPDATE games SET status = 'DRAFT' WHERE slug = 'python-block'")
        call = Call(service.start_run, member, "EASY").finish()
        assert call.error is None and call.value[0] is True


def test_expiry_is_kept_when_start_is_refused_after_close(pb, member):
    """B-3: 시작 중 마감 확정한 기존 경기는, 이어진 공개 상태 거부에도 EXPIRED로 커밋된다."""
    old = insert_started_run(pb, member, seconds_ago=61)
    with held(pb) as (connection, cursor):
        repo.lock_member_start(cursor, member)
        call = Call(service.start_run, member, "EASY")
        wait_blocked(pb)
        query(pb, "UPDATE games SET status = 'DRAFT' WHERE slug = 'python-block'")
        connection.commit()
    call.finish()
    assert call.error.code == "GAME_NOT_PUBLISHED"
    assert assert_consistent(pb, old)["run_status"] == "EXPIRED"


# ================================================================ B-4

@pytest.mark.parametrize("ddl", [
    "ALTER TABLE xp_award_policies RENAME COLUMN xp_amount TO xp_amount_old",
    "ALTER TABLE xp_limit_policies RENAME COLUMN limit_value TO limit_value_old",
    "ALTER TABLE member_levels RENAME COLUMN total_xp TO total_xp_old",
    "ALTER TABLE level_policies RENAME TO level_policies_old",
])
def test_xp_schema_problem_does_not_block_play(pb, member, ddl):
    """B-4: XP 컬럼·테이블 누락은 xp_available=false로만 나타나고, 게임은 진행되며 XP는 UNAVAILABLE."""
    run_script(pb, ddl)
    readiness.clear_cache()
    api = Api(member)
    config = api.get("/config")
    body = config.json()
    assert config.status_code == 200 and body["can_start"] is True
    assert body["xp_available"] is False and body["xp_reason"] == "XP_SCHEMA_MISSING"
    run_id = started(api)
    run = api.submit(run_id, answer_order(pb, run_id)).json()["run"]
    assert run["run_status"] == "CLEARED" and run["xp_status"] == "UNAVAILABLE"
    assert_consistent(pb, run_id)


@pytest.mark.parametrize("table", ["xp_award_policies", "xp_limit_policies", "member_xp_history"])
def test_xp_permission_problem_does_not_block_play(full_template, monkeypatch, table):
    """B-4: 앱 계정에 XP 테이블 조회 권한이 없어도 게임은 진행된다(일회용 역할, 테스트 뒤 삭제)."""
    role, password = f"pb_role_{uuid.uuid4().hex[:10]}", secrets.token_hex(12)
    names = psycopg2.sql.Identifier(role)
    admin = connect(_with_db(full_template, "postgres"))  # 템플릿에 접속해 있으면 복제할 수 없다
    try:
        with admin.cursor() as cursor:
            cursor.execute(psycopg2.sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                names, psycopg2.sql.Literal(password)))
        with clone_db(full_template) as url:
            run_script(url, FORWARD)
            run_script(url, PUBLISH)
            run_script(url, f"""GRANT USAGE ON SCHEMA public TO {role};
                                GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO {role};
                                REVOKE ALL ON {table} FROM {role}""")
            member_id = new_member(url)
            target = urlsplit(url)
            app_url = target._replace(netloc=f"{role}:{password}@{target.hostname}:{target.port}").geturl()
            with _service_env(monkeypatch, app_url):
                api = Api(member_id)
                body = api.get("/config").json()
                assert body["can_start"] is True and body["xp_available"] is False
                assert body["xp_reason"] == "XP_PERMISSION_DENIED"
                run_id = started(api)
                run = api.submit(run_id, answer_order(url, run_id)).json()["run"]
                assert run["run_status"] == "CLEARED" and run["xp_status"] == "UNAVAILABLE"
                assert_consistent(url, run_id)
    finally:
        with admin.cursor() as cursor:
            cursor.execute(psycopg2.sql.SQL("DROP ROLE IF EXISTS {}").format(names))
        admin.close()


# ================================================================ B-5

def test_retry_rejects_problem_whose_difficulty_changed(pb, member, monkeypatch):
    """B-5: 문제은행에서 난이도가 바뀐 문제의 재도전은 409, 새 경기 없음."""
    api = Api(member)
    first = started(api)
    api.request("POST", f"/runs/{first}/abandon")
    real = load_bank()
    problem_id = run_row(pb, first)["problem_id"]
    problems = dict(real.problems)
    problems[problem_id] = dataclasses.replace(problems[problem_id], difficulty="NORMAL")
    monkeypatch.setattr(bank_module, "_CACHE", type(real)(problems=problems, files=real.files))
    response = api.start("EASY", retry_of=first)
    assert response.status_code == 409 and response.json()["code"] == "PROBLEM_DIFFICULTY_CHANGED"
    assert api.start("NORMAL", retry_of=first).json()["code"] == "DIFFICULTY_MISMATCH"
    assert match_count(pb, member) == 1


def test_explicit_retry_is_always_practice(pb, member):
    """B-5: 공식 기록 없이 연습 기록만 있는 예외 데이터에서도 명시적 재도전은 연습이다."""
    old = insert_started_run(pb, member, seconds_ago=1, is_ranked=False)
    api = Api(member)
    api.request("POST", f"/runs/{old}/abandon")
    assert api.start("EASY", retry_of=old).json()["run"]["is_ranked"] is False


# ================================================================ B-6

def test_current_does_not_report_other_finish_as_expired(pb, member):
    """B-6: 만료 확인 중 다른 요청이 먼저 ABANDONED를 확정하면 expired_run_id로 표현하지 않는다."""
    run_id = insert_started_run(pb, member, seconds_ago=61)
    with held(pb) as (connection, cursor):
        run = repo.lock_run(cursor, run_id, member)
        call = Call(service.current_run, member)
        wait_blocked(pb)
        just_before = run["deadline_at"] - timedelta(milliseconds=1)
        repo.finish_run(cursor, run, status="ABANDONED", finished_at=just_before, count_submission=False,
                        remaining_ms=None, score=0, duration_ms=59_999, finalized_at=just_before)
        repo.set_xp(cursor, run_id, "INELIGIBLE", 0)
        connection.commit()
    call.finish()
    assert call.error is None and call.value == {"run": None, "expired_run_id": None}
    assert assert_consistent(pb, run_id)["run_status"] == "ABANDONED"
