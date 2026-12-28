"""Coding Battle XP PostgreSQL integration tests - Issue #301."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg2
import pytest
from psycopg2 import sql
from psycopg2.extras import RealDictCursor

from app.services import coding_battle_xp_service as xp
from app.repositories import coding_battle_history_repository as history

from backend.tests.local_test_db import require_local_test_db_url


ENV = "PLAYMATE_CB083_TEMPLATE_URL"

SQL_DIR = Path(__file__).resolve().parents[3] / "database" / "sql"

FORWARD = SQL_DIR / "083_coding_battle_xp_policy.sql"
ROLLBACK = SQL_DIR / "083_coding_battle_xp_policy_rollback.sql"

NOW = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)


def with_db(url, name):
    return urlsplit(url)._replace(path="/" + name).geturl()


@pytest.fixture
def db_url():
    template_url = require_local_test_db_url(ENV)
    template = urlsplit(template_url).path.lstrip("/")
    name = f"cb083_{uuid4().hex[:12]}_test"

    # Only disposable clones are modified.
    with closing(psycopg2.connect(
        with_db(template_url, "postgres"),
        connect_timeout=5,
    )) as admin:
        admin.autocommit = True

        with admin.cursor() as cursor:
            cursor.execute(
                sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                    sql.Identifier(name),
                    sql.Identifier(template),
                )
            )

        try:
            yield with_db(template_url, name)
        finally:
            with admin.cursor() as cursor:
                cursor.execute(
                    sql.SQL(
                        "DROP DATABASE IF EXISTS {} WITH (FORCE)"
                    ).format(sql.Identifier(name))
                )


@contextmanager
def transaction(url):
    with closing(psycopg2.connect(
        url,
        cursor_factory=RealDictCursor,
        connect_timeout=5,
    )) as conn:
        with conn:
            with conn.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout = '10s'")
                cursor.execute("SET LOCAL statement_timeout = '15s'")
                yield cursor


def query(url, statement, params=None):
    with transaction(url) as cursor:
        cursor.execute(statement, params)
        return cursor.fetchall() if cursor.description else []


def run_script(url, path):
    with closing(psycopg2.connect(
        url, connect_timeout=5
    )) as conn:
        conn.autocommit = True

        with conn.cursor() as cursor:
            cursor.execute(path.read_text(encoding="utf-8"))


def new_member(url):
    marker = "cb301-" + uuid4().hex[:12]

    return query(
        url,
        """
        INSERT INTO public.members (
            nickname, discord_id, member_status
        )
        VALUES (%s, %s, 'ACTIVE')
        RETURNING member_id
        """,
        (marker, marker),
    )[0]["member_id"]


def award(url, member_id, match_id, difficulty=5, at=NOW):
    with transaction(url) as cursor:
        return xp.award(
            cursor,
            member_id=member_id,
            match_id=match_id,
            difficulty=difficulty,
            at=at,
        )


def ledger(url, member_id):
    return query(
        url,
        """
        SELECT event_key, xp_change, activity_date
        FROM public.member_xp_history
        WHERE member_id = %s
        ORDER BY history_id
        """,
        (member_id,),
    )


def member_level(url, member_id):
    return query(
        url,
        """
        SELECT total_xp, level
        FROM public.member_levels
        WHERE member_id = %s
        """,
        (member_id,),
    )[0]


def policy_snapshot(url):
    return (
        query(
            url,
            "SELECT * FROM public.xp_award_policies ORDER BY activity_type",
        ),
        query(
            url,
            "SELECT * FROM public.xp_limit_policies ORDER BY limit_key",
        ),
    )


@pytest.mark.parametrize(
    "difficulty,expected",
    [(1, 10), (3, 20), (5, 30)],
)
def test_difficulty_award(db_url, difficulty, expected):
    member = new_member(db_url)

    result = award(db_url, member, 500, difficulty)

    assert result.status == "AWARDED"
    assert result.amount == expected
    assert ledger(db_url, member)[0]["xp_change"] == expected
    assert member_level(db_url, member)["total_xp"] == expected


def test_daily_cap_and_level(db_url):
    member = new_member(db_url)

    results = [
        award(db_url, member, match_id)
        for match_id in range(1, 7)
    ]

    assert [r.amount for r in results] == [30] * 5 + [0]
    assert results[-1].status == "DAILY_LIMIT"

    assert len(ledger(db_url, member)) == 5

    assert member_level(db_url, member) == {
        "total_xp": 150,
        "level": 2,
    }


def test_duplicate_concurrent_award(db_url):
    member = new_member(db_url)
    barrier = Barrier(2, timeout=10)

    def worker():
        barrier.wait()
        return award(db_url, member, 500)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(worker) for _ in range(2)]
        results = [future.result(timeout=30) for future in futures]

    assert sorted(r.amount for r in results) == [0, 30]
    assert {r.status for r in results} == {"AWARDED", "ALREADY"}
    assert len(ledger(db_url, member)) == 1
    assert member_level(db_url, member)["total_xp"] == 30


def test_concurrent_daily_cap(db_url):
    member = new_member(db_url)

    for match_id in range(1, 5):
        assert award(db_url, member, match_id).amount == 30

    assert award(db_url, member, 5, difficulty=3).amount == 20

    # 140 XP earned. Six independent transactions compete
    # for the remaining 10 XP.
    barrier = Barrier(6, timeout=10)

    def worker(match_id):
        barrier.wait()
        return award(db_url, member, match_id)

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [
            pool.submit(worker, match_id)
            for match_id in range(10, 16)
        ]
        results = [future.result(timeout=30) for future in futures]

    assert sorted(r.amount for r in results) == [0] * 5 + [10]
    assert sum(row["xp_change"] for row in ledger(db_url, member)) == 150
    assert member_level(db_url, member)["total_xp"] == 150


def test_kst_daily_reset(db_url):
    member = new_member(db_url)

    before = datetime(
        2026, 12, 26, 14, 59, 59,
        tzinfo=timezone.utc,
    )
    after = before + timedelta(seconds=1)

    for match_id in range(1, 6):
        assert award(
            db_url, member, match_id, at=before
        ).amount == 30

    assert award(db_url, member, 6, at=before).amount == 0
    assert award(db_url, member, 7, at=after).amount == 30

    assert member_level(db_url, member)["total_xp"] == 180


def test_missing_policy(db_url):
    member = new_member(db_url)

    with transaction(db_url) as cursor:
        cursor.execute(
            """
            DELETE FROM public.xp_limit_policies
            WHERE limit_key = 'CODING_BATTLE_DAILY_XP'
            """
        )

        result = xp.award(
            cursor,
            member_id=member,
            match_id=500,
            difficulty=5,
            at=NOW,
        )

        assert result.status == "UNAVAILABLE"
        assert result.amount == 0

        cursor.execute("SELECT 1 AS alive")
        assert cursor.fetchone()["alive"] == 1

    assert ledger(db_url, member) == []


def test_level_failure_rolls_back_ledger(db_url):
    member = new_member(db_url)

    with transaction(db_url) as cursor:
        cursor.execute(
            """
            DELETE FROM public.level_policies
            WHERE level_type = 'OVERALL'
            """
        )

        result = xp.award(
            cursor,
            member_id=member,
            match_id=500,
            difficulty=5,
            at=NOW,
        )

        assert result.status == "UNAVAILABLE"
        assert result.amount == 0

        cursor.execute("SELECT 1 AS alive")
        assert cursor.fetchone()["alive"] == 1

    assert ledger(db_url, member) == []

    assert query(
        db_url,
        "SELECT * FROM public.member_levels WHERE member_id = %s",
        (member,),
    ) == []


def test_result_read_is_idempotent(db_url):
    member = new_member(db_url)

    assert award(db_url, member, 500).amount == 30

    match = {
        "status": "FINISHED",
        "finish_reason": "ACCEPTED",
        "winner_member_id": member,
    }

    with transaction(db_url) as cursor:
        for _ in range(3):
            assert history.get_awarded_xp(
                cursor, match, 500, member
            ) == 30

    assert len(ledger(db_url, member)) == 1
    assert member_level(db_url, member)["total_xp"] == 30


def test_migration_idempotence_and_rollback(db_url):
    member = new_member(db_url)

    assert award(db_url, member, 500).amount == 30

    original_policies = policy_snapshot(db_url)
    original_ledger = ledger(db_url, member)
    original_level = member_level(db_url, member)

    run_script(db_url, FORWARD)
    run_script(db_url, FORWARD)

    assert policy_snapshot(db_url) == original_policies

    run_script(db_url, ROLLBACK)

    awards, limits = policy_snapshot(db_url)

    assert awards == [
        row for row in original_policies[0]
        if row["activity_type"] not in xp.DIFFICULTIES.values()
    ]

    assert limits == [
        row for row in original_policies[1]
        if row["limit_key"] != xp.DAILY_LIMIT_KEY
    ]

    assert ledger(db_url, member) == original_ledger
    assert member_level(db_url, member) == original_level

    run_script(db_url, FORWARD)

    assert policy_snapshot(db_url) == original_policies
