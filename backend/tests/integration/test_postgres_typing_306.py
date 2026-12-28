"""Real PostgreSQL transactions, concurrency and migration lifecycle in a disposable DB.

Only PLAYMATE_LOCAL_TEST_DB_URL with a local host and a 'test' database is accepted.
A separate random database is created and removed; no shared schema is modified.
"""
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg2
import pytest
from psycopg2 import sql
from psycopg2.extras import RealDictCursor

from app.core import db_connect, typing_bank as bank
from app.services import typing_service as service
from backend.tests.local_test_db import require_local_test_db_url
from backend.tests.test_typing_306 import payload

ROOT = Path(__file__).resolve().parents[3]
FORWARD = ROOT / "database/sql/084_typing_xp_policy.sql"
ROLLBACK = ROOT / "database/sql/084_typing_xp_policy_rollback.sql"


@pytest.fixture(scope="module")
def test_url():
    url = require_local_test_db_url()
    target = urlsplit(url)
    name = "typing_test_" + uuid.uuid4().hex
    with psycopg2.connect(url) as check:
        with check.cursor() as cursor:
            cursor.execute("SELECT current_database()")
            assert "test" in cursor.fetchone()[0].lower()
    admin = psycopg2.connect(url)
    admin.autocommit = True
    with admin.cursor() as cursor:
        cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    isolated = urlunsplit(target._replace(path="/" + name))
    try:
        with psycopg2.connect(isolated) as conn, conn.cursor() as cursor:
            cursor.execute("CREATE TABLE public.members (member_id bigint PRIMARY KEY)")
            # Use the actual repository DDL for the balances and ledger.
            baseline = (ROOT / "database/sql/000_baseline_schema.sql").read_text(encoding="utf-8")
            for table in ("member_levels", "member_xp_history"):
                ddl = re.search(rf"CREATE TABLE IF NOT EXISTS {table} \(.*?\n\);", baseline, re.S)
                assert ddl is not None
                cursor.execute(ddl.group())
            cursor.execute("""CREATE TABLE public.xp_award_policies (activity_type text PRIMARY KEY, xp_amount integer NOT NULL);
                CREATE TABLE public.xp_limit_policies (limit_key text PRIMARY KEY, limit_value integer NOT NULL);
                CREATE TABLE public.level_policies (level_type text NOT NULL, level integer NOT NULL,
                    min_xp bigint NOT NULL, PRIMARY KEY(level_type, level));
                INSERT INTO public.level_policies VALUES ('OVERALL', 1, 0), ('OVERALL', 2, 100), ('OVERALL', 3, 300);""")
        yield isolated
    finally:
        db_connect.close_pool()
        with admin.cursor() as cursor:
            cursor.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
        admin.close()


def query(url, statement, args=()):
    with psycopg2.connect(url) as conn, conn.cursor(cursor_factory=RealDictCursor) as cursor:
        cursor.execute(statement, args)
        return cursor.fetchall() if cursor.description else []


def run_script(url, path):
    with psycopg2.connect(url) as conn, conn.cursor() as cursor:
        cursor.execute(path.read_text(encoding="utf-8"))


@pytest.fixture
def env(test_url, monkeypatch):
    db_connect.close_pool()
    target = urlsplit(test_url)
    for key, value in {"DB_HOST": target.hostname, "DB_PORT": str(target.port or 5432),
                       "DB_USER": target.username, "DB_PASSWORD": target.password,
                       "DB_NAME": target.path[1:], "DB_SSLMODE": "disable", "DB_POOL_MAX_CONNECTIONS": "4"}.items():
        monkeypatch.setenv(key, value)
    query(test_url, "TRUNCATE public.member_xp_history, public.member_levels, public.members, public.xp_award_policies, public.xp_limit_policies CASCADE")
    query(test_url, "INSERT INTO public.members VALUES (1), (2); INSERT INTO public.member_levels(member_id, total_xp, level) VALUES (1, 95, 1)")
    run_script(test_url, FORWARD)
    yield test_url
    db_connect.close_pool()


def problem(difficulty="EASY", index=0):
    return [p for p in bank.PROBLEMS.values() if p["difficulty"] == difficulty][index]


def complete(item=None, member=1, **changes):
    return service.complete(member, **payload(item or problem(), **changes))


def history(url):
    return query(url, "SELECT * FROM public.member_xp_history ORDER BY history_id")


@pytest.mark.parametrize("difficulty,amount", [("EASY", 10), ("NORMAL", 20), ("HARD", 30)])
def test_first_completion_duplicate_and_other_member(env, client, difficulty, amount):
    body = payload(problem(difficulty))
    result = client.post("/api/gamezone/typing/complete", json=body)
    assert result.status_code == 200
    assert result.json() == service.response("AWARDED", earned=amount, total=95 + amount, level=2)
    again = client.post("/api/gamezone/typing/complete", json=body).json()
    assert again == service.response("ALREADY", total=95 + amount, level=2)
    assert complete(problem(difficulty), member=2)["earned_xp"] == amount
    assert len(history(env)) == 2
    row = history(env)[0]
    assert row["event_key"] == bank.event_key(body["problem_id"])
    assert row["source_type"] == "TYPING"
    progress = client.get("/api/gamezone/typing/progress").json()
    assert progress["available"] and progress["remaining_xp"] == 150 - amount
    assert progress["cleared_problem_ids"] == [body["problem_id"]]


def test_problem_version_change_does_not_reset_lifetime_reward(env, monkeypatch):
    item = problem()
    assert complete(item)["status"] == "AWARDED"
    updated = dict(item, version=2, code=item["code"] + "\n# revised")
    monkeypatch.setitem(bank.PROBLEMS, item["id"], updated)
    assert complete(updated)["status"] == "ALREADY"
    assert len(history(env)) == 1


def seed_today(url, xp, activity="TYPING_HARD"):
    query(url, """INSERT INTO public.member_xp_history
        (member_id, activity_type, source_type, event_key, xp_change, activity_date)
        VALUES (1, %s, 'TEST', %s, %s, (clock_timestamp() AT TIME ZONE 'Asia/Seoul')::date)""",
        (activity, "TEST:" + uuid.uuid4().hex, xp))
    query(url, "UPDATE public.member_levels SET total_xp = total_xp + %s WHERE member_id = 1", (xp,))


def test_partial_award_and_separate_limit_from_other_games(env):
    seed_today(env, 145)
    seed_today(env, 150, "CODING_BATTLE_HARD")
    assert complete(problem("HARD"))["earned_xp"] == 5
    assert complete(problem("HARD", 1))["status"] == "DAILY_LIMIT"
    assert service.progress(1)["remaining_xp"] == 0
    assert len(history(env)) == 3


def test_duplicate_simultaneous_submissions_award_exactly_once(env):
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(lambda _: complete(), range(12)))
    assert sorted(r["status"] for r in results) == ["ALREADY"] * 11 + ["AWARDED"]
    assert len(history(env)) == 1
    assert query(env, "SELECT total_xp FROM public.member_levels WHERE member_id=1")[0]["total_xp"] == 105


def test_concurrent_different_problems_share_the_daily_cap(env):
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(lambda p: complete(p), [problem("HARD", i) for i in range(10)]))
    assert sum(r["earned_xp"] for r in results) == 150
    assert sum(r["status"] == "DAILY_LIMIT" for r in results) == 5
    assert query(env, "SELECT total_xp FROM public.member_levels WHERE member_id=1")[0]["total_xp"] == 245


def test_partial_cap_is_atomic_under_concurrent_requests(env):
    seed_today(env, 145)
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(lambda p: complete(p), [problem("HARD", i) for i in range(4)]))
    assert sum(r["earned_xp"] for r in results) == 5
    assert len(history(env)) == 2


def test_concurrent_other_activity_cannot_lose_balance_updates(env):
    def other_award():
        # Same lock contract as existing game/attendance services, independent connection.
        with psycopg2.connect(env) as conn, conn.cursor() as cursor:
            cursor.execute("SELECT total_xp FROM public.member_levels WHERE member_id=1 FOR UPDATE")
            total = cursor.fetchone()[0]
            cursor.execute("""INSERT INTO public.member_xp_history
                (member_id,activity_type,event_key,xp_change,activity_date)
                VALUES(1,'ATTEND','ATTEND:test',7,CURRENT_DATE)""")
            cursor.execute("UPDATE public.member_levels SET total_xp=%s WHERE member_id=1", (total + 7,))

    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [executor.submit(other_award), executor.submit(complete),
                   executor.submit(complete, problem("HARD"))]
        for future in futures: future.result()
    assert query(env, "SELECT total_xp FROM public.member_levels WHERE member_id=1")[0]["total_xp"] == 142
    assert service.progress(1)["today_xp"] == 40


def test_midnight_uses_kst_and_never_resets_lifetime_identity(env, monkeypatch):
    real_db_cursor = service.db_cursor
    instant = ["2026-12-28T14:59:59+00:00"]  # 23:59:59 KST

    class ClockCursor:
        def __init__(self, cursor): self.cursor = cursor
        def execute(self, statement, args=()):
            if statement.startswith("SELECT (clock_timestamp()"):
                return self.cursor.execute("SELECT (%s::timestamptz AT TIME ZONE 'Asia/Seoul')::date AS today", (instant[0],))
            return self.cursor.execute(statement, args)
        def __getattr__(self, key): return getattr(self.cursor, key)

    @contextmanager
    def clock_cursor(**options):
        with real_db_cursor(**options) as cursor: yield ClockCursor(cursor)

    monkeypatch.setattr(service, "db_cursor", clock_cursor)
    query(env, """INSERT INTO public.member_xp_history
        (member_id,activity_type,event_key,xp_change,activity_date)
        VALUES(1,'TYPING_HARD','old-day',150,'2026-12-28')""")
    assert complete()["status"] == "DAILY_LIMIT"
    instant[0] = "2026-12-28T15:00:00+00:00"
    assert complete()["status"] == "AWARDED"
    assert history(env)[-1]["activity_date"] == date(2026, 12, 29)
    instant[0] = "2026-12-29T15:00:00+00:00"
    assert complete()["status"] == "ALREADY"
    assert complete(problem(index=1))["status"] == "AWARDED"


def test_unknown_failure_after_ledger_insert_rolls_back_everything(env, monkeypatch):
    def fail(*args): raise RuntimeError("injected level calculation failure")
    monkeypatch.setattr(service, "calculate_level", fail)
    with pytest.raises(RuntimeError): complete()
    assert history(env) == []
    assert query(env, "SELECT total_xp FROM public.member_levels WHERE member_id=1")[0]["total_xp"] == 95


def test_missing_level_policy_rolls_back_savepoint_without_false_success(env):
    query(env, "DELETE FROM public.level_policies")
    try:
        assert complete()["status"] == "UNAVAILABLE"
        assert history(env) == []
        assert query(env, "SELECT total_xp FROM public.member_levels WHERE member_id=1")[0]["total_xp"] == 95
    finally:
        query(env, "INSERT INTO public.level_policies VALUES ('OVERALL',1,0),('OVERALL',2,100),('OVERALL',3,300)")


def test_policy_missing_invalid_and_disabled_never_awards(env):
    query(env, "DELETE FROM public.xp_award_policies WHERE activity_type='TYPING_EASY'")
    assert not service.progress(1)["available"]
    assert complete()["status"] == "UNAVAILABLE"
    run_script(env, FORWARD)
    query(env, "UPDATE public.xp_limit_policies SET limit_value=0 WHERE limit_key='TYPING_DAILY_XP'")
    assert complete()["status"] == "UNAVAILABLE"
    assert history(env) == []


def test_migration_reexecution_and_rollback_preserve_operator_values_and_history(env):
    query(env, "UPDATE public.xp_award_policies SET xp_amount=12 WHERE activity_type='TYPING_EASY'")
    run_script(env, FORWARD)
    assert complete()["earned_xp"] == 12
    run_script(env, ROLLBACK)
    assert not service.progress(1)["available"]
    assert complete(problem(index=1))["status"] == "UNAVAILABLE"
    assert len(history(env)) == 1
    run_script(env, FORWARD)
    assert complete()["status"] == "ALREADY"
    assert complete(problem(index=1))["earned_xp"] == 10


def test_pasted_round_does_not_consume_first_reward(env):
    assert complete(pasted=True)["status"] == "PASTED"
    assert history(env) == []
    assert complete()["status"] == "AWARDED"
