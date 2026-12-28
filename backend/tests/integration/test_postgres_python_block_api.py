"""Code Shuffle(python-block) Backend API·XP 서비스 실제 PostgreSQL 통합 테스트(4단계).

082 테스트와 같은 로컬 일회용 템플릿 DB를 복제해 실행하고 끝나면 복제 DB만 삭제한다.
  PLAYMATE_PB082_FULL_TEMPLATE_URL : 000~081 적용 템플릿(복제 후 082 적용, 게임을 PUBLISHED로 바꾼다 — 복제 DB 한정)
  PLAYMATE_PB082_MIN_TEMPLATE_URL  : 000~079 적용 템플릿(082 없이 기동 확인)
공용 .env DB 설정은 사용하지 않는다. 앱의 db_connect는 테스트마다 복제 DB 주소로만 다시 연결한다.

요구 검증 항목(O-n) 번호를 각 테스트 docstring에 적었다. 단위 테스트(test_python_block_api.py)가 맡는 항목도 있다.
"""
from __future__ import annotations

import asyncio
import functools
import json
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import psycopg2
import psycopg2.errors
import psycopg2.extras
import psycopg2.sql
import pytest

from app.core import db_connect
from app.core.auth import get_current_member_id
from app.core.db_connect import db_cursor
from app.main import app
from app.python_block import bank as bank_module
from app.python_block import scoring
from app.python_block.bank import load_bank
from app.python_block.grader import from_snapshot, issue_problem, to_snapshot
from app.repositories import python_block_repository as repo
from app.services import python_block_readiness as readiness
from app.services import python_block_service as service
from app.services import python_block_xp_service as xp

from backend.tests.local_test_db import require_local_test_db_url

SQL_DIR = Path(__file__).resolve().parents[3] / "database" / "sql"
FORWARD = SQL_DIR / "082_python_block.sql"
FULL_ENV = "PLAYMATE_PB082_FULL_TEMPLATE_URL"
MIN_ENV = "PLAYMATE_PB082_MIN_TEMPLATE_URL"
BASE = "/api/gamezone/python-block"
PUBLISH = "UPDATE games SET status = 'PUBLISHED', updated_at = NOW() WHERE slug = 'python-block'"
KST_TODAY = "(clock_timestamp() AT TIME ZONE 'Asia/Seoul')::date"
FORBIDDEN_KEYS = ("snapshot", "solution", "expected_output", "explanation", "answers", "answer_order", "key",
                  "problem_hash", "content_hash", "issued", "accepted_answer_count")


# ---------------------------------------------------------------- DB 도우미

def _with_db(url: str, name: str) -> str:
    return urlsplit(url)._replace(path="/" + name).geturl()


@contextmanager
def clone_db(template_url: str):
    name = f"pb082_{uuid.uuid4().hex[:12]}_test"
    template = urlsplit(template_url).path.lstrip("/")
    admin = psycopg2.connect(_with_db(template_url, "postgres"))
    admin.autocommit = True
    try:
        with admin.cursor() as cursor:
            cursor.execute(psycopg2.sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                psycopg2.sql.Identifier(name), psycopg2.sql.Identifier(template)))
        try:
            yield _with_db(template_url, name)
        finally:
            with admin.cursor() as cursor:
                cursor.execute(psycopg2.sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    psycopg2.sql.Identifier(name)))
    finally:
        admin.close()


def connect(url: str):
    connection = psycopg2.connect(url, cursor_factory=psycopg2.extras.RealDictCursor)
    connection.autocommit = True
    return connection


def run_script(url: str, path_or_sql) -> None:
    text = path_or_sql.read_text(encoding="utf-8") if isinstance(path_or_sql, Path) else path_or_sql
    connection = connect(url)
    try:
        with connection.cursor() as cursor:
            cursor.execute(text)
    finally:
        connection.close()


def query(url: str, statement: str, params=None):
    connection = connect(url)
    try:
        with connection.cursor() as cursor:
            cursor.execute(statement, params)
            return cursor.fetchall() if cursor.description else None
    finally:
        connection.close()


def scalar(url: str, statement: str, params=None):
    rows = query(url, statement, params)
    return next(iter(rows[0].values())) if rows else None


def set_db_env(monkeypatch, url: str) -> None:
    target = urlsplit(url)
    db_connect.close_pool()
    for key, value in {
        "DB_HOST": target.hostname, "DB_PORT": str(target.port or 5432),
        "DB_USER": target.username, "DB_PASSWORD": target.password or "unused",
        "DB_NAME": target.path.lstrip("/"), "DB_SSLMODE": "disable", "APP_ENV": "test",
        "DB_POOL_MAX_CONNECTIONS": "4",
    }.items():
        monkeypatch.setenv(key, value)


def new_member(url: str, *, cohort: bool = True) -> int:
    marker = uuid.uuid4().hex[:10]
    member_id = scalar(url, """INSERT INTO members (nickname, discord_id, member_status)
                               VALUES (%s, %s, 'ACTIVE') RETURNING member_id""", (f"pb-{marker}", f"pb-{marker}"))
    if cohort:
        cohort_id = scalar(url, "SELECT cohort_id FROM cohorts ORDER BY cohort_id LIMIT 1")
        query(url, "INSERT INTO member_enrollments (member_id, cohort_id, enrollment_status) VALUES (%s, %s, 'ACTIVE')",
              (member_id, cohort_id))
    return member_id


def run_row(url: str, run_id: int) -> dict:
    return query(url, """
        SELECT r.*, m.status AS match_status, m.started_at, m.finished_at AS match_finished_at, m.question_id,
               p.player_status, p.score, p.duration_ms, p.is_valid, p.finalized_at,
               (SELECT count(*) FROM game_attempts AS a WHERE a.match_id = r.match_id)::int AS attempt_rows
        FROM python_block_runs AS r
        JOIN game_matches AS m ON m.match_id = r.match_id
        JOIN game_match_players AS p ON p.match_id = r.match_id AND p.member_id = r.member_id
        WHERE r.match_id = %s""", (run_id,))[0]


def issue_of(url: str, run_id: int):
    return from_snapshot(scalar(url, "SELECT snapshot FROM python_block_runs WHERE match_id = %s", (run_id,)))


def answer_order(url: str, run_id: int) -> list[str]:
    issue = issue_of(url, run_id)
    id_of = {item.key: item.public_id for item in issue.blocks}
    return [id_of[key] for key in issue.problem.answers[0]]


def wrong_order(url: str, run_id: int) -> list[str]:
    """발급 순서 그대로(출제 모듈이 정답과 다르게 섞었음을 보장)."""
    return list(issue_of(url, run_id).public_ids())


@functools.lru_cache(maxsize=1)
def file_bank():
    """파일에서 한 번만 읽은 실제 문제은행. 서비스 캐시를 바꿔 끼우는 테스트의 영향을 받지 않는다."""
    return load_bank()


def insert_started_run(url: str, member_id: int, *, seconds_ago: float, problem_id: str = "pb-0001",
                       is_ranked: bool = True) -> int:
    """과거에 시작한 경기(마감 경과 재현용). 정상 경로와 같은 공용 테이블 순서로 넣는다."""
    problem = file_bank().get(problem_id)
    snapshot = to_snapshot(issue_problem(problem))
    cohort_id = scalar(url, "SELECT cohort_id FROM member_enrollments WHERE member_id = %s", (member_id,))
    match_id = scalar(url, """
        INSERT INTO game_matches (game_id, game_mode, host_member_id, status, max_players, started_at)
        VALUES ((SELECT game_id FROM games WHERE slug = 'python-block'), 'SOLO', %s, 'RUNNING', 1,
                clock_timestamp() - %s * INTERVAL '1 second')
        RETURNING match_id""", (member_id, seconds_ago))
    query(url, "INSERT INTO game_match_players (match_id, member_id, cohort_id) VALUES (%s, %s, %s)",
          (match_id, member_id, cohort_id))
    limit = scoring.time_limit_ms(problem.difficulty)
    query(url, """
        INSERT INTO python_block_runs (match_id, member_id, difficulty, problem_id, problem_version, problem_hash,
            is_ranked, time_limit_ms, deadline_at, max_attempts, score_policy_version, snapshot)
        SELECT %s, %s, %s, %s, %s, %s, %s, %s, started_at + %s * INTERVAL '1 millisecond', 3, 1, %s::jsonb
        FROM game_matches WHERE match_id = %s""",
          (match_id, member_id, problem.difficulty, problem.id, problem.version, problem.content_hash, is_ranked,
           limit, limit, json.dumps(snapshot, ensure_ascii=False), match_id))
    return match_id


def seed_abandoned_runs(url: str, member_id: int, problems) -> None:
    """많은 공식 포기 경기를 한 연결로 빠르게 넣는다(서비스의 저장소 함수로 생성·종료)."""
    cohort_id = scalar(url, "SELECT cohort_id FROM member_enrollments WHERE member_id = %s", (member_id,))
    with db_connect.db_cursor(commit=True) as cursor:
        game = repo.game(cursor)
        for problem in problems:
            run_id = repo.create_run(
                cursor, game_id=game["game_id"], member_id=member_id, cohort_id=cohort_id,
                difficulty=problem.difficulty, problem_id=problem.id, problem_version=problem.version,
                problem_hash=problem.content_hash, is_ranked=True,
                time_limit_ms=scoring.time_limit_ms(problem.difficulty), max_attempts=scoring.MAX_ATTEMPTS,
                score_policy_version=scoring.SCORE_POLICY_VERSION, snapshot=to_snapshot(issue_problem(problem)))
            run = repo.lock_run(cursor, run_id, member_id)
            service._finish(cursor, run, "ABANDONED", repo.db_now(cursor))


def unplayed(url: str, member_id: int, difficulty: str = "EASY") -> str:
    played = {row["problem_id"] for row in query(
        url, "SELECT problem_id FROM python_block_runs WHERE member_id = %s AND is_ranked", (member_id,))}
    return next(p.id for p in file_bank().active(difficulty) if p.id not in played)


def xp_rows(url: str, member_id: int) -> list[dict]:
    return query(url, """SELECT activity_type, source_type, source_id, event_key, xp_change, activity_date
                         FROM member_xp_history WHERE member_id = %s ORDER BY history_id""", (member_id,))


def total_xp(url: str, member_id: int) -> int | None:
    return scalar(url, "SELECT total_xp FROM member_levels WHERE member_id = %s", (member_id,))


def policy(url: str, key: str) -> int:
    return scalar(url, "SELECT xp_amount FROM xp_award_policies WHERE activity_type = %s", (key,))


def assert_consistent(url: str, run_id: int) -> dict:
    """O-31·O-45: 경기·참가자·제출·전용 행의 최종 정합성."""
    row = run_row(url, run_id)
    status = row["run_status"]
    assert row["question_id"] is None
    assert row["attempt_rows"] == row["attempts_used"]
    if status == "RUNNING":
        assert row["match_status"] == "RUNNING" and row["finalized_at"] is None and row["xp_status"] == "PENDING"
        return row
    assert row["xp_status"] != "PENDING"
    assert row["match_status"] == service.MATCH_STATUS[status]
    assert row["match_finished_at"] == row["finished_at"]
    assert row["finalized_at"] is not None and row["is_valid"] is bool(row["is_ranked"])
    assert row["player_status"] == ("LEFT" if status == "ABANDONED" else "FINISHED")
    if status == "CLEARED":
        last = query(url, "SELECT is_correct, points_awarded FROM game_attempts WHERE match_id = %s "
                          "ORDER BY attempt_no DESC LIMIT 1", (run_id,))[0]
        assert last["is_correct"] is True and last["points_awarded"] == row["score"]
        assert row["score"] == scoring.clear_score(remaining_ms=row["remaining_ms_at_clear"],
                                                   time_limit_ms=row["time_limit_ms"],
                                                   previous_wrong=row["attempts_used"] - 1)
    else:
        assert row["score"] == 0
    if row["xp_status"] == "AWARDED":
        assert row["xp_awarded"] > 0
    else:
        assert row["xp_awarded"] == 0
    return row


def contains_key(value, keys) -> bool:
    if isinstance(value, dict):
        return any(k in keys or contains_key(v, keys) for k, v in value.items())
    if isinstance(value, list):
        return any(contains_key(v, keys) for v in value)
    return False


# ---------------------------------------------------------------- HTTP 도우미

class Api:
    def __init__(self, member_id: int | None):
        self.member_id = member_id

    def request(self, method: str, path: str, **kwargs) -> httpx.Response:
        if self.member_id is not None:
            app.dependency_overrides[get_current_member_id] = lambda: self.member_id
        try:
            async def send():
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    return await client.request(method, BASE + path, **kwargs)
            return asyncio.run(send())
        finally:
            app.dependency_overrides.pop(get_current_member_id, None)

    def start(self, difficulty="EASY", retry_of=None):
        body = {"difficulty": difficulty}
        if retry_of is not None:
            body["retry_of"] = retry_of
        return self.request("POST", "/runs", json=body)

    def submit(self, run_id, order, request_id=None):
        return self.request("POST", f"/runs/{run_id}/submissions",
                            json={"request_id": str(request_id or uuid.uuid4()), "order": order})

    def get(self, path):
        return self.request("GET", path)


# ---------------------------------------------------------------- fixtures

@pytest.fixture
def full_template() -> str:
    return require_local_test_db_url(FULL_ENV)


@contextmanager
def _service_env(monkeypatch, url):
    set_db_env(monkeypatch, url)
    readiness.clear_cache()
    service.LIMITER.reset()
    try:
        yield url
    finally:
        readiness.clear_cache()
        db_connect.close_pool()


@pytest.fixture
def pb(full_template, monkeypatch):
    """082 적용 + 게임 PUBLISHED(복제 DB 한정) + 앱 연결 대상 전환."""
    with clone_db(full_template) as url:
        run_script(url, FORWARD)
        run_script(url, PUBLISH)
        with _service_env(monkeypatch, url):
            yield url


@pytest.fixture
def member(pb) -> int:
    return new_member(pb)


def started(api: Api, difficulty="EASY") -> int:
    response = api.start(difficulty)
    assert response.status_code == 201, response.text
    return response.json()["run"]["run_id"]


# ================================================================ 인증·소유자·기동·준비 상태

def test_requires_login_on_every_endpoint(pb):
    """O-1: 모든 엔드포인트 인증 필수(세션 없으면 401)."""
    api = Api(None)
    calls = [("GET", "/config"), ("POST", "/runs"), ("GET", "/runs/current"), ("GET", "/runs/1"),
             ("POST", "/runs/1/submissions"), ("POST", "/runs/1/abandon"), ("GET", "/runs/1/result")]
    for method, path in calls:
        assert api.request(method, path, json={}).status_code == 401, (method, path)


def test_other_members_run_is_not_found(pb, member):
    """O-2: 다른 회원 경기는 존재 여부와 관계없이 404, 아무것도 바뀌지 않는다."""
    owner = Api(member)
    run_id = started(owner)
    other = Api(new_member(pb))
    for response in (other.get(f"/runs/{run_id}"), other.get(f"/runs/{run_id}/result"),
                     other.submit(run_id, answer_order(pb, run_id)),
                     other.request("POST", f"/runs/{run_id}/abandon"),
                     other.start("EASY", retry_of=run_id)):
        assert response.status_code == 404 and response.json()["code"] == "RUN_NOT_FOUND"
        assert str(run_id) not in response.text
    assert other.get("/runs/999999999").json()["code"] == "RUN_NOT_FOUND"
    row = assert_consistent(pb, run_id)
    assert row["run_status"] == "RUNNING" and row["attempt_rows"] == 0


def test_app_serves_without_082_and_reports_reason(monkeypatch):
    """O-3·O-4: 082가 없는 DB(000~079)에서도 앱이 응답하고, 준비 상태 사유를 알려 준다(스키마 오류를 삼키지 않음)."""
    with clone_db(require_local_test_db_url(MIN_ENV)) as url, _service_env(monkeypatch, url):
        member_id = new_member(url)
        api = Api(member_id)
        config = api.get("/config")
        assert config.status_code == 200
        body = config.json()
        assert body["available"] is False and body["can_start"] is False and body["reason"] == "SCHEMA_MISSING"
        assert "python_block_runs" not in config.text  # 내부 객체 이름은 응답하지 않는다
        for response in (api.start("EASY"), api.get("/runs/current"), api.get("/runs/1")):
            assert response.status_code == 503 and response.json()["code"] == "SCHEMA_MISSING"
        state = readiness.evaluate()
        assert "python_block_runs" in state.missing and state.xp_reason == "XP_POLICY_MISSING"  # 정책 행도 082가 추가


def test_missing_schema_parts_are_reported(full_template, monkeypatch):
    """O-4: 082 미적용(000~081)·전용 트리거 없음·request_id UNIQUE 없음을 각각 준비 안 됨으로 보고한다."""
    with clone_db(full_template) as url, _service_env(monkeypatch, url):
        assert readiness.evaluate().core_reason == "SCHEMA_MISSING"
        run_script(url, FORWARD)
        state = readiness.evaluate()
        assert state.core_ready and state.can_start is False and state.start_reason == "GAME_NOT_PUBLISHED"
        run_script(url, "ALTER TABLE python_block_runs DISABLE TRIGGER trg_python_block_runs_guard_082")
        state = readiness.evaluate()
        assert state.core_reason == "SCHEMA_MISSING" and "trigger trg_python_block_runs_guard_082" in state.missing
        run_script(url, "ALTER TABLE python_block_runs ENABLE TRIGGER trg_python_block_runs_guard_082")
        assert readiness.evaluate().core_ready


def test_draft_blocks_new_runs_and_published_allows(pb, member):
    """O-5·O-6: DRAFT/ARCHIVED는 새 경기 403, PUBLISHED는 시작 가능(게임 상태는 트랜잭션 안에서 최신 값으로 확인)."""
    api = Api(member)
    for status in ("DRAFT", "ARCHIVED"):
        query(pb, "UPDATE games SET status = %s WHERE slug = 'python-block'", (status,))
        response = api.start("EASY")  # 준비 상태 캐시가 PUBLISHED여도 시작 트랜잭션이 다시 본다
        assert response.status_code == 403 and response.json()["code"] == "GAME_NOT_PUBLISHED"
    assert scalar(pb, "SELECT count(*) FROM python_block_runs") == 0
    assert scalar(pb, "SELECT count(*) FROM game_matches m JOIN games g USING (game_id) "
                      "WHERE g.slug = 'python-block'") == 0
    query(pb, PUBLISH)
    readiness.clear_cache()
    response = api.start("EASY")
    assert response.status_code == 201
    assert api.get("/config").json()["can_start"] is True


def test_missing_cohort_is_rejected(pb):
    """O-7: 기수 정보가 없는 회원은 명확한 오류(403 NO_COHORT), 경기 미생성."""
    member_id = new_member(pb, cohort=False)
    response = Api(member_id).start("EASY")
    assert response.status_code == 403 and response.json()["code"] == "NO_COHORT"
    assert scalar(pb, "SELECT count(*) FROM game_matches WHERE host_member_id = %s", (member_id,)) == 0


# ================================================================ 시작·출제

def test_start_creates_ranked_first_play_in_common_tables(pb, member):
    """O-6·O-8·O-31: 첫 플레이는 공식(is_ranked), 공용 테이블 순서대로 생성, DB 시각 기준 마감."""
    response = Api(member).start("NORMAL")
    assert response.status_code == 201 and response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["created"] is True
    run = body["run"]
    assert run["is_ranked"] is True and run["run_status"] == "RUNNING" and run["difficulty"] == "NORMAL"
    assert run["attempts_used"] == 0 and run["remaining_attempts"] == 3 and run["time_limit_ms"] == 120_000
    assert 0 < run["remaining_ms"] <= 120_000
    row = assert_consistent(pb, run["run_id"])
    assert row["deadline_at"] == row["started_at"] + timedelta(milliseconds=120_000)
    assert row["player_status"] == "JOINED" and row["xp_status"] == "PENDING"
    assert {b["id"] for b in run["problem"]["blocks"]} == set(issue_of(pb, run["run_id"]).public_ids())


def test_practice_after_all_played_and_never_practice_first(pb, member, monkeypatch):
    """O-8·O-9·O-10: 미플레이 문제가 남아 있으면 항상 공식, 모두 공식 플레이한 뒤에만 연습(직전 문제 제외)."""
    # 전체를 소진하는 흐름은 초기 30문제로 줄인 은행에서 확인한다(1,000문제 은행은 아래 테스트)
    real = load_bank()
    small = {pid: p for pid, p in real.problems.items() if pid <= "pb-0030"}
    monkeypatch.setattr(bank_module, "_CACHE", type(real)(problems=small, files=real.files))
    api = Api(member)
    count = len(bank_module.get_bank().active("EASY"))
    assert count == 10
    seen = set()
    for _ in range(count):
        run_id = started(api)
        row = run_row(pb, run_id)
        assert row["is_ranked"] is True and row["problem_id"] not in seen
        seen.add(row["problem_id"])
        assert api.request("POST", f"/runs/{run_id}/abandon").status_code == 200
    service.LIMITER.reset()
    last = row["problem_id"]
    run_id = started(api)
    row = run_row(pb, run_id)
    assert row["is_ranked"] is False and row["problem_id"] != last
    # 공식 기록 없는 문제는 연습으로 시작될 수 없다(DB 제약 + 서버 판정)
    assert scalar(pb, """SELECT count(*) FROM python_block_runs r WHERE NOT r.is_ranked AND NOT EXISTS (
                           SELECT 1 FROM python_block_runs q WHERE q.member_id = r.member_id
                             AND q.problem_id = r.problem_id AND q.is_ranked)""") == 0


def test_full_bank_serves_last_unplayed_problem_as_ranked_then_practice(pb, member):
    """7단계: EASY 400문제 중 399개를 공식 플레이한 회원은 남은 1개를 공식으로, 그다음은 연습으로 받는다."""
    easy = load_bank().active("EASY")
    assert len(easy) == 400
    left, played = easy[277], [p for p in easy if p.id != easy[277].id]
    template = insert_started_run(pb, member, seconds_ago=1, problem_id=played[0].id)
    api = Api(member)
    assert api.request("POST", f"/runs/{template}/abandon").status_code == 200
    seed_abandoned_runs(pb, member, played[1:])
    service.LIMITER.reset()
    run_id = started(api)
    row = run_row(pb, run_id)
    assert row["problem_id"] == left.id and row["is_ranked"] is True
    assert api.request("POST", f"/runs/{run_id}/abandon").status_code == 200
    run_id = started(api)
    row = run_row(pb, run_id)
    assert row["is_ranked"] is False and row["problem_id"] != left.id


def test_config_reports_full_bank_counts(pb, member):
    """7단계: /config의 난이도별 문제 수가 400/350/250이다."""
    body = Api(member).get("/config").json()
    assert {d["difficulty"]: d["problem_count"] for d in body["difficulties"]} == {
        "EASY": 400, "NORMAL": 350, "HARD": 250}


@pytest.mark.parametrize("difficulty", ["EASY", "NORMAL", "HARD"])
def test_new_problems_are_served_and_graded(pb, member, difficulty):
    """7단계: 새 문제 중 허용 정답이 가장 많은 문제를 난이도별로 출제해 마지막 허용 정답으로 통과한다."""
    problem = max((p for p in load_bank().active(difficulty) if p.id > "pb-0030"), key=lambda p: len(p.answers))
    run_id = insert_started_run(pb, member, seconds_ago=1, problem_id=problem.id)
    issue = issue_of(pb, run_id)
    id_of = {item.key: item.public_id for item in issue.blocks}
    api = Api(member)
    assert api.submit(run_id, wrong_order(pb, run_id)).json()["run"]["run_status"] == "RUNNING"
    body = api.submit(run_id, [id_of[key] for key in problem.answers[-1]]).json()
    assert body["run"]["run_status"] == "CLEARED"
    assert run_row(pb, run_id)["problem_hash"] == problem.content_hash


def test_retired_problems_are_not_served(pb, member, monkeypatch):
    """O-11: retired 문제는 새 출제·재도전에서 제외(진행 중 경기는 스냅샷으로 계속)."""
    real = load_bank()
    easy = real.active("EASY")
    keep = easy[0].id
    problems = {pid: (p if p.difficulty != "EASY" or pid == keep else _retired(p))
                for pid, p in real.problems.items()}
    monkeypatch.setattr(bank_module, "_CACHE", type(real)(problems=problems, files=real.files))
    api = Api(member)
    run_id = started(api)
    assert run_row(pb, run_id)["problem_id"] == keep
    api.request("POST", f"/runs/{run_id}/abandon")
    other_member = new_member(pb)
    other_run = insert_started_run(pb, other_member, seconds_ago=1, problem_id=easy[1].id)
    Api(other_member).request("POST", f"/runs/{other_run}/abandon")
    response = Api(other_member).start("EASY", retry_of=other_run)
    assert response.status_code == 409 and response.json()["code"] == "PROBLEM_RETIRED"


def _retired(problem):
    import dataclasses
    return dataclasses.replace(problem, status="retired")


def test_retry_rules(pb, member):
    """O-12: 끝난 자기 경기만 재도전, 같은 문제·새 발급 ID·연습(공식 1회 사용 후), 다른 난이도·진행 중은 거부."""
    api = Api(member)
    first = started(api)
    response = api.start("EASY", retry_of=first)
    assert response.status_code == 409 and response.json()["code"] == "RUN_IN_PROGRESS"
    api.request("POST", f"/runs/{first}/abandon")
    response = api.start("NORMAL", retry_of=first)
    assert response.status_code == 422 and response.json()["code"] == "DIFFICULTY_MISMATCH"
    response = api.start("EASY", retry_of=first)
    assert response.status_code == 201
    retry = response.json()["run"]
    assert retry["is_ranked"] is False and retry["problem"]["problem_id"] == run_row(pb, first)["problem_id"]
    assert set(issue_of(pb, retry["run_id"]).public_ids()).isdisjoint(issue_of(pb, first).public_ids())
    response = api.start("EASY", retry_of=retry["run_id"])
    assert response.status_code == 409  # 진행 중인 경기(재도전 경기 자신)
    other = new_member(pb)
    assert Api(other).start("EASY", retry_of=first).status_code == 404


def test_concurrent_start_creates_one_run(pb, member):
    """O-13: 같은 회원 동시 시작 → 진행 중 경기 1개, 5xx 없음(advisory lock + 부분 UNIQUE)."""
    results, errors = [], []
    barrier = threading.Barrier(6)

    def worker():
        barrier.wait()
        try:
            results.append(service.start_run(member, "EASY"))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert sum(1 for created, _ in results if created) == 1
    assert len({run["run_id"] for _, run in results}) == 1
    assert scalar(pb, "SELECT count(*) FROM python_block_runs WHERE member_id = %s", (member,)) == 1


def test_running_conflict_and_same_difficulty_returns_existing(pb, member):
    """O-14: 같은 난이도 재요청은 기존 경기(200), 다른 난이도는 409 RUN_IN_PROGRESS(자동 포기 없음)."""
    api = Api(member)
    run_id = started(api)
    again = api.start("EASY")
    assert again.status_code == 200 and again.json()["created"] is False and again.json()["run"]["run_id"] == run_id
    conflict = api.start("HARD")
    assert conflict.status_code == 409 and conflict.json()["code"] == "RUN_IN_PROGRESS"
    assert run_row(pb, run_id)["run_status"] == "RUNNING"


def test_expired_running_run_is_closed_before_new_start(pb, member):
    """O-14·O-28: 마감 지난 진행 중 경기는 시작 시 먼저 EXPIRED 확정(커밋) 후 새 경기."""
    old = insert_started_run(pb, member, seconds_ago=61)
    response = Api(member).start("HARD")
    assert response.status_code == 201
    row = assert_consistent(pb, old)
    assert row["run_status"] == "EXPIRED" and row["finished_at"] == row["deadline_at"]
    assert row["xp_status"] == "INELIGIBLE"


# ================================================================ 복원·노출

def test_refresh_restores_same_issue_and_current(pb, member):
    """O-15: 새로고침·재조회 시 같은 블록·같은 ID·같은 마감(스냅샷 복원)."""
    api = Api(member)
    first = api.start("EASY").json()["run"]
    current = api.get("/runs/current").json()
    assert current["run"]["run_id"] == first["run_id"] and current["expired_run_id"] is None
    again = api.get(f"/runs/{first['run_id']}").json()
    for view in (current["run"], again):
        assert view["problem"] == first["problem"] and view["deadline_at"] == first["deadline_at"]
    assert api.get(f"/runs/{first['run_id']}/result").status_code == 409


def test_snapshot_is_used_after_problem_file_change(pb, member, monkeypatch):
    """O-16: 시작 후 문제 파일이 바뀌어도(제목·블록·정답 변경, 은행 손상) 진행 중 경기는 스냅샷으로 판정·표시."""
    api = Api(member)
    run = api.start("EASY").json()["run"]
    order = answer_order(pb, run["run_id"])
    monkeypatch.setattr(bank_module, "_CACHE", None)
    monkeypatch.setattr(bank_module, "PROBLEMS_DIR", Path("Z:/does-not-exist"))
    readiness.clear_cache()  # 준비 상태를 다시 계산해도(은행 오류) 진행 중 경기는 계속된다
    config = api.get("/config").json()
    assert config["available"] is True and config["can_start"] is False and config["reason"] == "BANK_INVALID"
    view = api.get(f"/runs/{run['run_id']}").json()
    assert view["problem"] == run["problem"]
    response = api.submit(run["run_id"], order)
    assert response.status_code == 200 and response.json()["correct"] is True


def leaf_values(value) -> list:
    if isinstance(value, dict):
        return [leaf for item in value.values() for leaf in leaf_values(item)]
    if isinstance(value, list):
        return [leaf for item in value for leaf in leaf_values(item)]
    return [value]


def assert_no_answers(response, problem) -> None:
    """정답 코드·해설은 응답 어디에도 없어야 한다. 예상 출력은 '2'처럼 짧아 설명·시각에 우연히 들어가므로 값 단위로 본다."""
    for secret in (problem.solution, problem.explanation):
        assert json.dumps(secret, ensure_ascii=False)[1:-1] not in response.text
    assert problem.expected_output not in leaf_values(response.json())


def test_every_problem_hides_answers_while_running(pb):
    """O-17: 무작위 출제에 기대지 않고 초기 30문제와 새 문제 대표를 진행 중 화면으로 확인한다.

    1,000문제 전체의 공개 화면은 같은 함수(public_view)를 쓰는 test_python_block_full_bank.py가 확인한다.
    """
    member_id = new_member(pb)
    api = Api(member_id)
    # 새 문제는 25개마다 하나씩(난이도·주제가 고르게 섞인다)
    chosen = [p for p in load_bank().problems.values() if p.id <= "pb-0030" or int(p.id[3:]) % 25 == 0]
    assert len(chosen) >= 60 and {p.difficulty for p in chosen} == {"EASY", "NORMAL", "HARD"}
    for problem in chosen:
        run_id = insert_started_run(pb, member_id, seconds_ago=1, problem_id=problem.id)
        response = api.get(f"/runs/{run_id}")
        assert response.status_code == 200 and not contains_key(response.json(), FORBIDDEN_KEYS)
        assert_no_answers(response, problem)
        service.LIMITER.reset()
        assert api.request("POST", f"/runs/{run_id}/abandon").status_code == 200


def test_running_responses_never_leak_answers(pb, member):
    """O-17: 진행 중 응답(시작·조회·현재·오답 제출)에 정답·해설·스냅샷·내부 key 없음. 종료 후 결과에서만 공개."""
    api = Api(member)
    start = api.start("EASY")
    run_id = start.json()["run"]["run_id"]
    issue = issue_of(pb, run_id)
    wrong = api.submit(run_id, wrong_order(pb, run_id))
    for response in (start, api.get(f"/runs/{run_id}"), api.get("/runs/current"), wrong):
        assert not contains_key(response.json(), FORBIDDEN_KEYS), response.text
        assert_no_answers(response, issue.problem)
    api.request("POST", f"/runs/{run_id}/abandon")
    result = api.get(f"/runs/{run_id}/result").json()
    assert result["reveal"]["solution"] == issue.problem.solution
    assert not contains_key(result, ("snapshot", "issued", "answers", "problem_hash"))


# ================================================================ 제출

@pytest.mark.parametrize("wrong_before", [0, 1, 2])
def test_correct_answer_on_each_attempt(pb, member, wrong_before):
    """O-18·O-19·O-20: 1·2·3번째 제출 정답 → CLEARED, 점수 = 100 + 시간 보너스 − 10×오답."""
    api = Api(member)
    run_id = started(api)
    for index in range(wrong_before):
        body = api.submit(run_id, wrong_order(pb, run_id)).json()
        assert body["correct"] is False and body["run"]["run_status"] == "RUNNING"
        assert body["run"]["remaining_attempts"] == 2 - index
    body = api.submit(run_id, answer_order(pb, run_id)).json()
    assert body["correct"] is True and body["attempt_no"] == wrong_before + 1
    run = body["run"]
    assert run["run_status"] == "CLEARED" and run["xp_status"] == "AWARDED"
    row = assert_consistent(pb, run_id)
    assert row["attempts_used"] == wrong_before + 1 and run["score"] == row["score"]
    assert 100 - 10 * wrong_before <= row["score"] <= 150 - 10 * wrong_before


def test_last_wrong_answer_fails(pb, member):
    """O-21·O-34: 세 번째 오답 → FAILED(0점, XP 없음), 이후 제출 409."""
    api = Api(member)
    run_id = started(api)
    for _ in range(3):
        body = api.submit(run_id, wrong_order(pb, run_id)).json()
    assert body["run"]["run_status"] == "FAILED" and body["run"]["score"] == 0
    row = assert_consistent(pb, run_id)
    assert row["attempts_used"] == 3 and row["xp_status"] == "INELIGIBLE"
    assert api.submit(run_id, answer_order(pb, run_id)).json()["code"] == "RUN_FINISHED"
    assert xp_rows(pb, member) == []


def test_format_and_forged_ids_do_not_consume_attempts(pb, member):
    """O-22: 형식 오류·위조/누락/중복 ID·다른 경기 ID는 422, 제출 횟수·기록 미소모."""
    api = Api(member)
    run_id = started(api)
    order = answer_order(pb, run_id)
    other_run = started(Api(new_member(pb)))
    cases = [
        {"order": []}, {"order": "abc"}, {"order": [1, 2, 3]}, {"order": ["x" * 33]},
        {"order": order + ["A" * 12]}, {"order": order[:-1]}, {"order": [order[0]] * len(order)},
        {"order": ["A" * 12] + order[1:]}, {"order": ["bad id!!!!!!"] + order[1:]},
        {"order": answer_order(pb, other_run)},
    ]
    for case in cases:
        response = api.request("POST", f"/runs/{run_id}/submissions",
                               json={"request_id": str(uuid.uuid4()), **case})
        assert response.status_code == 422, (case, response.text)
    for extra in ({"score": 150}, {"member_id": 1}, {"is_correct": True}):
        response = api.request("POST", f"/runs/{run_id}/submissions",
                               json={"request_id": str(uuid.uuid4()), "order": order, **extra})
        assert response.status_code == 422
    row = assert_consistent(pb, run_id)
    assert row["attempts_used"] == 0 and row["attempt_rows"] == 0
    assert api.submit(run_id, order).json()["correct"] is True


def test_same_request_id_replays_and_conflicts(pb, member):
    """O-23·O-24: 같은 request_id·같은 배열 재전송은 저장 결과 재생(횟수 1회), 다른 배열은 409."""
    api = Api(member)
    run_id = started(api)
    request_id = uuid.uuid4()
    first = api.submit(run_id, wrong_order(pb, run_id), request_id)
    again = api.submit(run_id, wrong_order(pb, run_id), request_id)
    assert first.status_code == again.status_code == 200
    assert again.json()["replayed"] is True and again.json()["attempt_no"] == first.json()["attempt_no"]
    assert again.json()["correct"] is False
    conflict = api.submit(run_id, answer_order(pb, run_id), request_id)
    assert conflict.status_code == 409 and conflict.json()["code"] == "REQUEST_ID_REUSED"
    assert assert_consistent(pb, run_id)["attempts_used"] == 1
    # 정답 응답 유실 후 재전송: 경기가 끝났어도 같은 결과를 재생
    win_id = uuid.uuid4()
    win = api.submit(run_id, answer_order(pb, run_id), win_id).json()
    replay = api.submit(run_id, answer_order(pb, run_id), win_id).json()
    assert replay["replayed"] is True and replay["correct"] is True
    for field in ("run_status", "score", "xp_status", "xp_awarded", "finished_at", "attempts_used"):
        assert replay["run"][field] == win["run"][field]
    assert xp_rows(pb, member)[0]["xp_change"] == win["run"]["xp_awarded"] and len(xp_rows(pb, member)) == 1


def test_request_id_from_another_match_is_rejected_without_leak(pb, member):
    """O-25: 다른 경기(이전 경기)에서 쓴 request_id는 409, 그 경기 정보는 응답하지 않는다."""
    api = Api(member)
    old = started(api)
    request_id = uuid.uuid4()
    api.submit(old, wrong_order(pb, old), request_id)
    api.request("POST", f"/runs/{old}/abandon")
    new = started(api)
    response = api.submit(new, wrong_order(pb, new), request_id)
    assert response.status_code == 409 and response.json()["code"] == "REQUEST_ID_REUSED"
    assert set(response.json()) == {"detail", "code"} and str(old) not in response.text
    assert run_row(pb, new)["attempts_used"] == 0
    # 다른 회원이 같은 request_id를 쓰는 것은 충돌이 아니다(UNIQUE(member_id, request_id))
    other = Api(new_member(pb))
    other_run = started(other)
    assert other.submit(other_run, wrong_order(pb, other_run), request_id).status_code == 200


def test_concurrent_same_request_id_records_once(pb, member):
    """O-23: 같은 request_id 동시 재전송 → 기록 1건, 둘 다 같은 결과(500 없음)."""
    run_id = service.start_run(member, "EASY")[1]["run_id"]
    order, request_id = wrong_order(pb, run_id), str(uuid.uuid4())
    results, errors = [], []
    barrier = threading.Barrier(4)

    def worker():
        barrier.wait()
        try:
            results.append(service.submit(member, run_id, request_id, order))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == [] and len(results) == 4
    assert sum(1 for r in results if not r["replayed"]) == 1
    assert assert_consistent(pb, run_id)["attempts_used"] == 1


def test_submit_and_abandon_race_is_consistent(pb):
    """O-26: 정답 제출과 포기가 동시에 와도 한 가지 종료만 확정(행 잠금), 나머지는 409, 5xx 없음."""
    outcomes = {"CLEARED": 0, "ABANDONED": 0}
    for _ in range(4):
        member_id = new_member(pb)
        run_id = service.start_run(member_id, "EASY")[1]["run_id"]
        order = answer_order(pb, run_id)
        barrier = threading.Barrier(2)
        errors = []

        def do(fn):
            barrier.wait()
            try:
                fn()
            except service.PythonBlockError as exc:
                if (exc.status, exc.code) != (409, "RUN_FINISHED"):
                    errors.append(exc)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=do, args=(lambda: service.submit(member_id, run_id, str(uuid.uuid4()),
                                                                            order),)),
                   threading.Thread(target=do, args=(lambda: service.abandon(member_id, run_id),))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert errors == []
        row = assert_consistent(pb, run_id)
        assert row["run_status"] in outcomes
        outcomes[row["run_status"]] += 1
        if row["run_status"] == "ABANDONED":
            assert row["attempt_rows"] == 0 and xp_rows(pb, member_id) == []
        else:
            assert len(xp_rows(pb, member_id)) == 1


def test_deadline_boundary(pb, member, monkeypatch):
    """O-27: 마감 시각과 정확히 같으면 EXPIRED(정답이어도), 1µs 전이면 CLEARED(잔여 0ms, 보너스 0)."""
    api = Api(member)
    exact = started(api)
    deadline = run_row(pb, exact)["deadline_at"]
    with monkeypatch.context() as patch:
        patch.setattr(repo, "db_now", lambda cursor: deadline)
        response = api.submit(exact, answer_order(pb, exact))
    assert response.status_code == 409 and response.json()["code"] == "RUN_EXPIRED"
    row = assert_consistent(pb, exact)
    assert row["run_status"] == "EXPIRED" and row["attempt_rows"] == 0 and row["finished_at"] == deadline
    edge = started(api)
    deadline = run_row(pb, edge)["deadline_at"]
    with monkeypatch.context() as patch:
        patch.setattr(repo, "db_now", lambda cursor: deadline - timedelta(microseconds=1))
        body = api.submit(edge, answer_order(pb, edge)).json()
    assert body["run"]["run_status"] == "CLEARED" and body["run"]["score"] == 100
    row = assert_consistent(pb, edge)
    assert row["remaining_ms_at_clear"] == 0 and row["finished_at"] == deadline - timedelta(microseconds=1)


def test_expired_state_is_committed_with_error_response(pb, member):
    """O-28: 마감 후 제출 → 409 RUN_EXPIRED 응답과 함께 EXPIRED가 실제로 커밋된다(롤백되지 않음). 조회도 동일."""
    api = Api(member)
    run_id = insert_started_run(pb, member, seconds_ago=61)
    response = api.submit(run_id, answer_order(pb, run_id))
    assert response.status_code == 409 and response.json()["code"] == "RUN_EXPIRED"
    row = assert_consistent(pb, run_id)
    assert row["run_status"] == "EXPIRED" and row["attempts_used"] == 0 and row["xp_status"] == "INELIGIBLE"
    other = insert_started_run(pb, new_member(pb), seconds_ago=61)
    owner = run_row(pb, other)["member_id"]
    current = Api(owner).get("/runs/current").json()
    assert current == {"run": None, "expired_run_id": other}
    assert run_row(pb, other)["run_status"] == "EXPIRED"


def test_resubmit_after_finish_and_abandon_idempotent(pb, member):
    """O-29·O-30: 종료 경기 재제출 409, 포기는 멱등(같은 상태 반환), 끝난 경기 포기는 409."""
    api = Api(member)
    run_id = started(api)
    first = api.request("POST", f"/runs/{run_id}/abandon")
    second = api.request("POST", f"/runs/{run_id}/abandon")
    assert first.status_code == second.status_code == 200
    assert first.json()["run_status"] == second.json()["run_status"] == "ABANDONED"
    assert first.json()["finished_at"] == second.json()["finished_at"]
    assert api.submit(run_id, answer_order(pb, run_id)).json()["code"] == "RUN_FINISHED"
    row = assert_consistent(pb, run_id)
    assert row["score"] == 0 and row["xp_status"] == "INELIGIBLE" and row["player_status"] == "LEFT"
    service.LIMITER.reset()
    cleared = started(api)
    api.submit(cleared, answer_order(pb, cleared))
    response = api.request("POST", f"/runs/{cleared}/abandon")
    assert response.status_code == 409 and response.json()["code"] == "RUN_FINISHED"
    late = insert_started_run(pb, new_member(pb), seconds_ago=61)
    owner = run_row(pb, late)["member_id"]
    response = Api(owner).request("POST", f"/runs/{late}/abandon")
    assert response.status_code == 200 and response.json()["run_status"] == "EXPIRED"


def test_result_view_after_finish(pb, member):
    """O-17·O-31: 결과 화면은 종료 후에만, 내 제출 기록과 정답 공개 포함."""
    api = Api(member)
    run_id = started(api)
    api.submit(run_id, wrong_order(pb, run_id))
    api.submit(run_id, answer_order(pb, run_id))
    result = api.get(f"/runs/{run_id}/result")
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    body = result.json()
    assert [a["correct"] for a in body["attempts"]] == [False, True]
    assert body["attempts"][1]["order"] == answer_order(pb, run_id)
    assert body["reveal"]["answer_order"] == answer_order(pb, run_id)
    assert body["run"]["score"] == run_row(pb, run_id)["score"]


# ================================================================ XP

def test_xp_by_difficulty_uses_policy_table(pb, member):
    """O-32·O-36·O-44: 난이도별 지급량은 정책 표 값(변경 반영), event_key·source·원장·레벨 정합성."""
    query(pb, "UPDATE xp_award_policies SET xp_amount = 7 WHERE activity_type = 'PYTHON_BLOCK_EASY'")
    api = Api(member)
    expected = {}
    for difficulty in ("EASY", "NORMAL", "HARD"):
        run_id = started(api, difficulty)
        body = api.submit(run_id, answer_order(pb, run_id)).json()
        expected[run_id] = policy(pb, f"PYTHON_BLOCK_{difficulty}")
        assert body["run"]["xp_status"] == "AWARDED" and body["run"]["xp_awarded"] == expected[run_id]
    assert list(expected.values()) == [7, 20, 30]
    rows = xp_rows(pb, member)
    for row, (run_id, amount) in zip(rows, expected.items()):
        problem_id = run_row(pb, run_id)["problem_id"]
        assert row["event_key"] == f"PYTHON_BLOCK:PROBLEM:{problem_id}"
        assert row["source_type"] == "PYTHON_BLOCK" and row["source_id"] == run_id and row["xp_change"] == amount
        assert row["activity_type"] == "PYTHON_BLOCK_" + run_row(pb, run_id)["difficulty"]
    assert total_xp(pb, member) == sum(expected.values())
    level = scalar(pb, "SELECT level FROM member_levels WHERE member_id = %s", (member,))
    assert level == scalar(pb, "SELECT max(level) FROM level_policies WHERE level_type = 'OVERALL' AND min_xp <= %s",
                           (sum(expected.values()),))


def test_practice_and_unfinished_runs_get_no_xp(pb, member):
    """O-33·O-34·O-35: 연습 클리어·실패·포기·시간 초과는 XP 없음, 같은 문제는 1회만."""
    api = Api(member)
    first = started(api)
    api.submit(first, answer_order(pb, first))
    service.LIMITER.reset()
    retry = api.start("EASY", retry_of=first).json()["run"]["run_id"]
    body = api.submit(retry, answer_order(pb, retry)).json()
    assert body["run"]["is_ranked"] is False and body["run"]["xp_status"] == "INELIGIBLE"
    assert body["run"]["xp_awarded"] == 0
    assert run_row(pb, retry)["is_valid"] is False  # 연습 결과는 공용 랭킹 뷰 합산 제외
    assert len(xp_rows(pb, member)) == 1
    abandoned = started(api)
    api.request("POST", f"/runs/{abandoned}/abandon")
    expired = insert_started_run(pb, member, seconds_ago=61, problem_id=unplayed(pb, member))
    api.get(f"/runs/{expired}")
    for run_id in (abandoned, expired):
        row = assert_consistent(pb, run_id)
        assert row["xp_status"] == "INELIGIBLE" and row["xp_awarded"] == 0
    assert len(xp_rows(pb, member)) == 1
    # 같은 문제 원장이 이미 있으면(다른 경로로 지급된 경우 포함) ALREADY
    other = new_member(pb)
    run_id = started(Api(other))
    problem_id = run_row(pb, run_id)["problem_id"]
    query(pb, f"""INSERT INTO member_xp_history (member_id, activity_type, source_type, event_key, xp_change,
                  activity_date) VALUES (%s, 'PYTHON_BLOCK_EASY', 'PYTHON_BLOCK', %s, 5, {KST_TODAY})""",
          (other, f"PYTHON_BLOCK:PROBLEM:{problem_id}"))
    body = Api(other).submit(run_id, answer_order(pb, run_id)).json()
    assert body["run"]["xp_status"] == "ALREADY" and body["run"]["xp_awarded"] == 0


def _seed_today(url, member_id, amount, activity="PYTHON_BLOCK_HARD"):
    query(url, f"""INSERT INTO member_xp_history (member_id, activity_type, source_type, event_key, xp_change,
                   activity_date) VALUES (%s, %s, 'TEST', %s, %s, {KST_TODAY})""",
          (member_id, activity, f"TEST:{uuid.uuid4()}", amount))


def test_daily_limit_and_partial_award(pb):
    """O-37·O-38·O-47: 하루 상한 도달 → DAILY_LIMIT, 남은 한도만큼 부분 지급, 다른 게임 XP는 합산 제외."""
    limit = scalar(pb, "SELECT limit_value FROM xp_limit_policies WHERE limit_key = 'PYTHON_BLOCK_DAILY_XP'")
    full = new_member(pb)
    _seed_today(pb, full, limit)
    run_id = started(Api(full))
    body = Api(full).submit(run_id, answer_order(pb, run_id)).json()
    assert body["run"]["xp_status"] == "DAILY_LIMIT" and body["run"]["xp_awarded"] == 0
    partial = new_member(pb)
    _seed_today(pb, partial, limit - 3)
    _seed_today(pb, partial, 500, activity="LINUX_QUEST_HARD")
    run_id = started(Api(partial))
    body = Api(partial).submit(run_id, answer_order(pb, run_id)).json()
    assert body["run"]["xp_status"] == "AWARDED" and body["run"]["xp_awarded"] == 3
    assert_consistent(pb, run_id)


def _fake_run(member_id, problem_id, match_id=1, difficulty="EASY"):
    return {"member_id": member_id, "match_id": match_id, "problem_id": problem_id, "difficulty": difficulty,
            "is_ranked": True, "run_status": "CLEARED"}


def test_kst_date_boundary(pb):
    """O-39: 하루 상한은 Asia/Seoul 날짜 기준. KST 23:59:59.999 와 다음 날 00:00 은 다른 날."""
    member_id = new_member(pb)
    limit = scalar(pb, "SELECT limit_value FROM xp_limit_policies WHERE limit_key = 'PYTHON_BLOCK_DAILY_XP'")
    day_end = datetime(2026, 12, 21, 14, 59, 59, 999000, tzinfo=timezone.utc)  # KST 12-21 23:59:59.999
    next_day = datetime(2026, 12, 21, 15, 0, 0, tzinfo=timezone.utc)           # KST 12-22 00:00:00
    query(pb, """INSERT INTO member_xp_history (member_id, activity_type, source_type, event_key, xp_change,
                 activity_date) VALUES (%s, 'PYTHON_BLOCK_HARD', 'TEST', 'TEST:seed', %s, DATE '2026-12-21')""",
          (member_id, limit))
    with db_cursor(commit=True) as cursor:
        late = xp.award(cursor, _fake_run(member_id, "pb-0001"), day_end)
        early = xp.award(cursor, _fake_run(member_id, "pb-0002"), next_day)
    assert late.status == "DAILY_LIMIT" and early.status == "AWARDED"
    rows = xp_rows(pb, member_id)
    assert str(rows[-1]["activity_date"]) == "2026-12-22"


def test_concurrent_xp_awards_once_and_respects_limit(pb):
    """O-40: 같은 문제 동시 지급 → 1회(ALREADY), 상한 근처 동시 지급 → 합계 ≤ 상한(member_levels 행 잠금)."""
    member_id = new_member(pb)
    limit = scalar(pb, "SELECT limit_value FROM xp_limit_policies WHERE limit_key = 'PYTHON_BLOCK_DAILY_XP'")
    at = datetime.now(timezone.utc)

    def race(runs):
        results, errors = [], []
        barrier = threading.Barrier(len(runs))

        def worker(run):
            barrier.wait()
            try:
                with db_cursor(commit=True) as cursor:
                    results.append(xp.award(cursor, run, at))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
        threads = [threading.Thread(target=worker, args=(run,)) for run in runs]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert errors == []
        return results

    same = race([_fake_run(member_id, "pb-0001", match_id=i) for i in range(4)])
    assert sorted(r.status for r in same) == ["ALREADY", "ALREADY", "ALREADY", "AWARDED"]
    easy = policy(pb, "PYTHON_BLOCK_EASY")
    _seed_today(pb, member_id, limit - easy - 15)  # 남은 한도 15
    spread = race([_fake_run(member_id, f"pb-00{n:02d}", match_id=n) for n in range(2, 6)])
    today_sum = scalar(pb, f"""SELECT sum(xp_change) FROM member_xp_history WHERE member_id = %s
                               AND activity_date = {KST_TODAY} AND activity_type LIKE 'PYTHON\\_BLOCK\\_%%'""",
                       (member_id,))
    assert today_sum == limit
    assert sum(r.amount for r in spread) == 15
    assert total_xp(pb, member_id) == sum(r.amount for r in same + spread)


def test_missing_policy_row_marks_unavailable(pb, member):
    """O-41: XP 정책 행이 없으면 게임 결과는 확정하고 XP만 UNAVAILABLE, 설정 화면도 XP 미지원 표시."""
    query(pb, "DELETE FROM xp_award_policies WHERE activity_type = 'PYTHON_BLOCK_EASY'")
    api = Api(member)
    config = api.get("/config").json()
    assert config["available"] is True and config["xp_available"] is False
    assert config["xp_reason"] == "XP_POLICY_MISSING"
    run_id = started(api)
    body = api.submit(run_id, answer_order(pb, run_id)).json()
    assert body["run"]["run_status"] == "CLEARED" and body["run"]["xp_status"] == "UNAVAILABLE"
    row = assert_consistent(pb, run_id)
    assert row["score"] >= 100 and xp_rows(pb, member) == [] and total_xp(pb, member) is None


def test_recoverable_xp_sql_error_keeps_game_result(pb, member, monkeypatch):
    """O-42: XP 처리 중 복구 가능한 DB 오류(테이블 없음)는 SAVEPOINT로 되돌리고 UNAVAILABLE, 경기 결과는 유지."""
    original = xp._award

    def broken(cursor, **kwargs):
        cursor.execute("INSERT INTO public.member_levels (member_id) VALUES (%s) ON CONFLICT DO NOTHING",
                       (kwargs["member_id"],))
        cursor.execute("SELECT * FROM public.python_block_missing_table")
        return original(cursor, **kwargs)

    monkeypatch.setattr(xp, "_award", broken)
    api = Api(member)
    run_id = started(api)
    body = api.submit(run_id, answer_order(pb, run_id)).json()
    assert body["run"]["run_status"] == "CLEARED" and body["run"]["xp_status"] == "UNAVAILABLE"
    row = assert_consistent(pb, run_id)
    assert row["attempt_rows"] == 1
    assert total_xp(pb, member) is None  # SAVEPOINT 안의 member_levels INSERT도 되돌려짐


def test_non_recoverable_error_rolls_back_whole_transaction(pb, member, monkeypatch):
    """O-43: 잠금 시간 초과(교착·직렬화 실패와 같은 운영 오류 계열)는 삼키지 않고 전파 → 제출 전체 롤백."""
    api = Api(member)
    run_id = started(api)
    order = answer_order(pb, run_id)
    original = xp._award

    def short_lock(cursor, **kwargs):
        cursor.execute("SET LOCAL lock_timeout = '200ms'")
        return original(cursor, **kwargs)

    monkeypatch.setattr(xp, "_award", short_lock)
    query(pb, "INSERT INTO member_levels (member_id) VALUES (%s)", (member,))
    holder = connect(pb)
    holder.autocommit = False
    try:
        with holder.cursor() as cursor:
            cursor.execute("SELECT 1 FROM member_levels WHERE member_id = %s FOR UPDATE", (member,))
            with pytest.raises(psycopg2.errors.LockNotAvailable):
                service.submit(member, run_id, str(uuid.uuid4()), order)
    finally:
        holder.rollback()
        holder.close()
    row = assert_consistent(pb, run_id)
    assert row["run_status"] == "RUNNING" and row["attempt_rows"] == 0 and row["attempts_used"] == 0
    monkeypatch.setattr(xp, "_award", original)
    assert service.submit(member, run_id, str(uuid.uuid4()), order)["run"]["xp_status"] == "AWARDED"


def test_unknown_error_inside_xp_rolls_back(pb, member, monkeypatch):
    """O-43: 복구 대상이 아닌 DB 오류(0으로 나누기 등)도 전파되어 경기 종료·제출 기록이 함께 롤백된다."""
    original = xp._award

    def divide(cursor, **kwargs):
        cursor.execute("SELECT 1 / 0")
        return original(cursor, **kwargs)

    monkeypatch.setattr(xp, "_award", divide)
    run_id = service.start_run(member, "EASY")[1]["run_id"]
    with pytest.raises(psycopg2.errors.DivisionByZero):
        service.submit(member, run_id, str(uuid.uuid4()), answer_order(pb, run_id))
    row = assert_consistent(pb, run_id)
    assert row["run_status"] == "RUNNING" and row["attempt_rows"] == 0


def test_no_pending_xp_after_any_finish(pb, member):
    """O-45: 모든 종료 경로 후 xp_status PENDING 없음."""
    api = Api(member)
    a = started(api)
    api.submit(a, answer_order(pb, a))
    b = started(api)
    api.request("POST", f"/runs/{b}/abandon")
    c = started(api)
    for _ in range(3):
        api.submit(c, wrong_order(pb, c))
    insert_started_run(pb, member, seconds_ago=61, problem_id=unplayed(pb, member))
    api.get("/runs/current")
    assert scalar(pb, "SELECT count(*) FROM python_block_runs WHERE run_status <> 'RUNNING' "
                      "AND xp_status = 'PENDING'") == 0
    assert scalar(pb, "SELECT count(*) FROM python_block_runs WHERE member_id = %s", (member,)) == 4


def test_existing_run_can_finish_after_deactivation(pb, member):
    """O-46: 진행 중 게임을 DRAFT로 내려도 기존 경기 조회·제출·결과는 가능, 새 경기는 403."""
    api = Api(member)
    run_id = started(api)
    query(pb, "UPDATE games SET status = 'DRAFT' WHERE slug = 'python-block'")
    readiness.clear_cache()
    assert api.get(f"/runs/{run_id}").status_code == 200
    body = api.submit(run_id, answer_order(pb, run_id)).json()
    assert body["run"]["run_status"] == "CLEARED" and body["run"]["xp_status"] == "AWARDED"
    assert api.get(f"/runs/{run_id}/result").status_code == 200
    assert api.start("NORMAL").json()["code"] == "GAME_NOT_PUBLISHED"
    assert api.get("/config").json()["reason"] == "GAME_NOT_PUBLISHED"


def test_linux_quest_tables_and_ranking_view_unaffected(pb, member):
    """O-47: 다른 게임 테이블·공용 랭킹 뷰 정의를 바꾸지 않고, 연습 결과는 랭킹 합산에서 빠진다."""
    before = scalar(pb, "SELECT md5(pg_get_viewdef('v_game_member_rankings'::regclass))")
    api = Api(member)
    first = started(api)
    api.submit(first, answer_order(pb, first))
    service.LIMITER.reset()
    retry = api.start("EASY", retry_of=first).json()["run"]["run_id"]
    api.submit(retry, answer_order(pb, retry))
    ranked_score = run_row(pb, first)["score"]
    total = scalar(pb, """SELECT sum(mp.score) FROM game_match_players mp JOIN game_matches m USING (match_id)
                          WHERE mp.member_id = %s AND mp.is_valid AND mp.finalized_at IS NOT NULL
                            AND m.status = 'FINISHED'""", (member,))
    assert total == ranked_score
    assert scalar(pb, "SELECT md5(pg_get_viewdef('v_game_member_rankings'::regclass))") == before
    assert scalar(pb, "SELECT count(*) FROM linux_quest_runs") == 0


def test_corrupted_snapshot_hides_internals(pb, member):
    """O-48: 스냅샷 손상(해시 불일치) → 500 RUN_DATA_INVALID, 내부 정보·정답 비노출, 제출 횟수 미소모."""
    api = Api(member)
    run_id = started(api)
    issue = issue_of(pb, run_id)
    run_script(pb, "ALTER TABLE python_block_runs DISABLE TRIGGER trg_python_block_runs_guard_082")
    query(pb, """UPDATE python_block_runs
                 SET snapshot = jsonb_set(snapshot, '{problem,title}', '"tampered"') WHERE match_id = %s""", (run_id,))
    run_script(pb, "ALTER TABLE python_block_runs ENABLE TRIGGER trg_python_block_runs_guard_082")
    for response in (api.get(f"/runs/{run_id}"), api.get("/runs/current"),
                     api.submit(run_id, answer_order_from(issue))):
        assert response.status_code == 500 and response.json() == {"detail": "게임 기록을 불러오지 못했습니다.",
                                                                  "code": "RUN_DATA_INVALID"}
        assert "tampered" not in response.text and issue.problem.solution not in response.text
    row = run_row(pb, run_id)
    assert row["attempts_used"] == 0 and row["attempt_rows"] == 0
    # 포기는 스냅샷 없이 확정되고, 응답 구성 실패여도 종료 자체는 커밋된다
    assert api.request("POST", f"/runs/{run_id}/abandon").status_code == 500
    assert run_row(pb, run_id)["run_status"] == "ABANDONED"


def answer_order_from(issue) -> list[str]:
    id_of = {item.key: item.public_id for item in issue.blocks}
    return [id_of[key] for key in issue.problem.answers[0]]
