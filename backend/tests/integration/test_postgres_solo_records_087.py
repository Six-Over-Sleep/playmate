"""Real PostgreSQL checks; only a local disposable test DB with existing schema.

The repository's local-test guard is mandatory. Never use the shared defaultdb.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg2
import pytest
from psycopg2.extras import RealDictCursor

from app.core import db_connect, maze_bank, typing_bank
from app.repositories.solo_record_repository import SoloRecordError
from app.services import solo_record_service as service
from backend.tests.local_test_db import require_local_test_db_url, skip_unless_tables

SQL = Path(__file__).resolve().parents[3] / "database" / "sql"


def query(url, statement, params=()):
    with psycopg2.connect(url) as conn, conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(statement, params)
        return cursor.fetchall() if cursor.description else []


@pytest.fixture
def env(monkeypatch):
    url = require_local_test_db_url()
    with psycopg2.connect(url) as conn, conn.cursor() as cursor:
        cursor.execute("SELECT current_database()")
        assert "test" in cursor.fetchone()[0].lower()
        skip_unless_tables(cursor, "members", "member_enrollments", "cohorts", "games", "game_matches",
                           "game_match_players", "game_attempts", "member_levels", "member_xp_history",
                           "xp_award_policies", "xp_limit_policies", "level_policies")
        cursor.execute("SELECT cohort_id FROM public.cohorts ORDER BY cohort_id LIMIT 1")
        if cursor.fetchone() is None:
            pytest.skip("로컬 테스트 DB에 기수 데이터가 필요합니다")
    connection = psycopg2.connect(url)
    try:
        connection.autocommit = True
        with connection.cursor() as cursor:
            for filename in ("082_maze_xp_policy.sql", "084_typing_xp_policy.sql", "087_gamezone_solo_records.sql"):
                cursor.execute((SQL / filename).read_text(encoding="utf-8-sig"))
    finally:
        connection.close()
    target = urlsplit(url)
    db_connect.close_pool()
    for key, value in {"DB_HOST": target.hostname, "DB_PORT": str(target.port or 5432),
                       "DB_USER": target.username or "postgres", "DB_PASSWORD": target.password or "unused",
                       "DB_NAME": target.path.lstrip("/"), "DB_SSLMODE": "disable", "APP_ENV": "test",
                       "DB_POOL_MAX_CONNECTIONS": "4", "PLAYMATE_SOLO_RECORDS_ENABLED": "1"}.items():
        monkeypatch.setenv(key, value)
    yield url
    db_connect.close_pool()


def member(url):
    marker = "solo-" + uuid4().hex[:10]
    row = query(url, "INSERT INTO public.members(nickname,discord_id,member_status) VALUES (%s,%s,'ACTIVE') RETURNING member_id",
                (marker, marker))[0]
    mid = row["member_id"]
    query(url, """INSERT INTO public.member_enrollments(member_id,cohort_id,enrollment_status)
                   SELECT %s,cohort_id,'ACTIVE' FROM public.cohorts ORDER BY cohort_id LIMIT 1""", (mid,))
    return mid


def typing_start(mid, problem, key=None):
    return service.start_typing(mid, key or uuid4(), problem["difficulty"], problem["id"], problem["version"])


def saved(url, mid):
    return query(url, """SELECT m.status,p.is_valid,p.duration_ms,a.submission
                         FROM public.game_matches m JOIN public.game_match_players p USING(match_id)
                         JOIN public.game_attempts a ON a.match_id=p.match_id AND a.member_id=p.member_id
                         WHERE p.member_id=%s AND m.rules_snapshot->>'record_schema'='solo-v1'
                         ORDER BY m.match_id""", (mid,))


def test_typing_repeat_success_and_same_request_concurrency(env):
    mid = member(env)
    problem = next(iter(typing_bank.PROBLEMS.values()))
    start_key = uuid4()
    first = typing_start(mid, problem, start_key)
    assert typing_start(mid, problem, start_key)["match_id"] == first["match_id"]
    mid_run, finish_key = int(first["match_id"]), uuid4()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: service.finish_typing(mid, mid_run, finish_key, problem["code"], False), range(2)))
    assert results[0] == results[1]
    assert results[0]["outcome"] == "SUCCESS" and results[0]["xp_awarded"] > 0
    second = typing_start(mid, problem)
    result = service.finish_typing(mid, int(second["match_id"]), uuid4(), problem["code"], False)
    assert result["outcome"] == "SUCCESS" and result["xp_awarded"] == 0
    rows = saved(env, mid)
    assert len(rows) == 2 and all(not r["is_valid"] for r in rows)
    assert sum(r["submission"]["xp_awarded"] for r in rows) == results[0]["xp_awarded"]
    assert len(query(env, "SELECT 1 FROM public.member_xp_history WHERE member_id=%s AND source_type='TYPING'", (mid,))) == 1


def test_typing_wrong_and_pasted_rounds_never_award(env):
    mid = member(env)
    problem = next(iter(typing_bank.PROBLEMS.values()))
    for code, pasted, outcome in (("", False, "FAILURE"), (problem["code"], True, "SUCCESS")):
        run = typing_start(mid, problem)
        result = service.finish_typing(mid, int(run["match_id"]), uuid4(), code, pasted)
        assert result["outcome"] == outcome and result["xp_awarded"] == 0
        assert result["details"]["practice"] is pasted
    assert len(saved(env, mid)) == 2
    assert not query(env, "SELECT 1 FROM public.member_xp_history WHERE member_id=%s", (mid,))


def test_maze_server_assignment_success_failure_and_ownership(env):
    mid, other = member(env), member(env)
    difficulty = "BEGINNER"
    level = maze_bank.BANK["levels"][difficulty]
    by_id = {p["id"]: p for p in level["problems"]}
    run = service.start_maze(mid, uuid4(), difficulty)
    match = int(run["match_id"])
    events = [(pid, by_id[pid]["ans"]) for pid in run["challenge"]["problem_ids"]]
    with pytest.raises(SoloRecordError, match="RUN_NOT_FOUND"):
        service.finish_maze(other, match, uuid4(), events)
    with pytest.raises(SoloRecordError, match="MAZE_NOT_FINISHED"):
        service.finish_maze(mid, match, uuid4(), events[:1])
    good = service.finish_maze(mid, match, uuid4(), events)
    assert good["outcome"] == "SUCCESS" and good["xp_awarded"] > 0
    run = service.start_maze(mid, uuid4(), difficulty)
    pid = run["challenge"]["problem_ids"][0]
    p = by_id[pid]
    wrong = next(answer for answer in p["outcomes"] if answer not in p["accepted"])
    bad = service.finish_maze(mid, int(run["match_id"]), uuid4(), [(pid, wrong)] * maze_bank.BANK["hearts"])
    assert bad["outcome"] == "FAILURE" and bad["xp_awarded"] == 0
    assert len(saved(env, mid)) == 2


def test_cancelled_run_does_not_count_and_concurrent_start_keeps_one(env):
    mid = member(env)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: service.start_maze(mid, uuid4(), "BEGINNER"), range(2)))
    rows = query(env, """SELECT match_id,status FROM public.game_matches WHERE host_member_id=%s
                          AND rules_snapshot->>'record_schema'='solo-v1' ORDER BY match_id""", (mid,))
    assert sorted(r["status"] for r in rows) == ["CANCELLED", "RUNNING"]
    active = next(r["match_id"] for r in rows if r["status"] == "RUNNING")
    assert service.cancel("maze", mid, active)["status"] == "CANCELLED"
    assert saved(env, mid) == []
