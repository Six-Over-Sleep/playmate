"""미로찾기(#292) 실제 PostgreSQL 통합 테스트.

PLAYMATE_LOCAL_TEST_DB_URL에 000~081이 적용된 로컬 일회용 테스트 DB(127.0.0.1/localhost, DB 이름에 test 포함)를
줄 때만 실행한다. 공용 .env DB 설정은 사용하지 않는다.

검증 범위
- 082 최초 적용 / 재실행(멱등) / XP 이력이 남은 상태의 롤백(원장 보존) / 재적용
- 정책이 없을 때 클리어는 받되 XP 없음(UNAVAILABLE)
- 최초 클리어 1회만 XP, 재클리어 ALREADY, 진행 현황 반영
- 같은 회원 동시 클리어 경쟁 → XP 1회만
- 학습실 Python 스킬 총 XP와 마이페이지 XP 내역 라벨 반영
"""

from __future__ import annotations

import threading
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import psycopg2
import pytest
from psycopg2.extras import RealDictCursor

from app.core import maze_bank as bank
from app.core import db_connect
from app.core.db_connect import db_cursor
from app.services import maze_service as service
from app.routers.mypage import get_my_skills
from app.services.quiz_xp_service import category_xp_progress

from backend.tests.local_test_db import require_local_test_db_url, skip_unless_tables

SQL_DIR = Path(__file__).resolve().parents[3] / "database" / "sql"
FORWARD = SQL_DIR / "082_maze_xp_policy.sql"
ROLLBACK = SQL_DIR / "082_maze_xp_policy_rollback.sql"


def set_db_env(monkeypatch, url):
    target = urlsplit(url)
    db_connect.close_pool()
    for key, value in {
        "DB_HOST": target.hostname, "DB_PORT": str(target.port or 5432),
        "DB_USER": target.username or "postgres", "DB_PASSWORD": target.password or "unused",
        "DB_NAME": target.path.lstrip("/"), "DB_SSLMODE": "disable", "APP_ENV": "test",
        "DB_POOL_MAX_CONNECTIONS": "4",
    }.items():
        monkeypatch.setenv(key, value)


def run_script(url: str, path: Path) -> None:
    connection = psycopg2.connect(url)
    try:
        connection.autocommit = True  # 스크립트가 스스로 BEGIN/COMMIT 한다
        with connection.cursor() as cursor:
            cursor.execute(path.read_text(encoding="utf-8"))
    finally:
        connection.close()


def query(url: str, sql: str, params=(), *, commit: bool = False):
    connection = psycopg2.connect(url, cursor_factory=RealDictCursor)
    try:
        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            rows = cursor.fetchall() if cursor.description else None
        if commit:
            connection.commit()
        return rows
    finally:
        connection.close()


@pytest.fixture(scope="module")
def url():
    value = require_local_test_db_url()
    connection = psycopg2.connect(value)
    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            skip_unless_tables(cursor, "members", "member_levels", "member_xp_history", "xp_award_policies",
                               "level_policies", "quiz_categories")
    finally:
        connection.close()
    return value


@pytest.fixture
def env(url, monkeypatch):
    set_db_env(monkeypatch, url)
    run_script(url, FORWARD)
    yield url
    db_connect.close_pool()


def new_member(url: str) -> int:
    marker = uuid.uuid4().hex[:10]
    return query(url, """INSERT INTO members (nickname, discord_id, member_status)
                         VALUES (%s, %s, 'ACTIVE') RETURNING member_id""",
                 (f"cr-{marker}", f"cr-{marker}"), commit=True)[0]["member_id"]


def correct_run(difficulty: str) -> list[tuple[str, str]]:
    """미로 구간 순서대로, 칸 수가 맞는 서로 다른 문제와 대표 정답."""
    level = bank.BANK["levels"][difficulty]
    used, answers = set(), []
    for _, steps in level["segments"]:
        problem = next(p for p in level["problems"] if p["steps"] == steps and p["id"] not in used)
        used.add(problem["id"])
        answers.append((problem["id"], problem["ans"]))
    return answers


def ledger(url: str, member_id: int) -> list[dict]:
    return query(url, """SELECT event_key, activity_type, source_type, xp_change FROM member_xp_history
                         WHERE member_id = %s AND event_key = ANY(%s) ORDER BY event_key""",
                 (member_id, bank.EVENT_KEYS))


def policy_count(url: str) -> int:
    return query(url, "SELECT COUNT(*) AS n FROM xp_award_policies WHERE activity_type = ANY(%s)",
                 ([bank.policy_key(d) for d in bank.DIFFICULTIES],))[0]["n"]


def test_migration_lifecycle_keeps_ledger_on_rollback(env):
    url = env
    run_script(url, FORWARD)  # 재실행(멱등)
    assert policy_count(url) == len(bank.DIFFICULTIES)

    member = new_member(url)
    assert service.clear(member, "BEGINNER", correct_run("BEGINNER"))["status"] == "AWARDED"

    run_script(url, ROLLBACK)
    assert policy_count(url) == 0
    assert len(ledger(url, member)) == 1, "롤백해도 XP 원장은 보존된다"
    unavailable = service.clear(member, "INTERMEDIATE", correct_run("INTERMEDIATE"))
    assert unavailable["status"] == "UNAVAILABLE" and unavailable["earned_xp"] == 0
    assert len(ledger(url, member)) == 1, "정책이 없으면 XP를 쓰지 않는다"

    run_script(url, FORWARD)  # 롤백 후 재적용
    assert policy_count(url) == len(bank.DIFFICULTIES)
    assert service.clear(member, "BEGINNER", correct_run("BEGINNER"))["status"] == "ALREADY"


def test_first_clear_awards_policy_xp_once_and_updates_progress(env):
    url = env
    member = new_member(url)
    xp = {row["activity_type"]: row["xp_amount"] for row in query(
        url, "SELECT activity_type, xp_amount FROM xp_award_policies WHERE activity_type = ANY(%s)",
        ([bank.policy_key(d) for d in bank.DIFFICULTIES],))}

    first = service.clear(member, "ADVANCED", correct_run("ADVANCED"))
    assert first["status"] == "AWARDED" and first["earned_xp"] == xp[bank.policy_key("ADVANCED")]
    level = query(url, "SELECT total_xp, level FROM member_levels WHERE member_id = %s", (member,))[0]
    assert (first["total_xp"], first["level"]) == (level["total_xp"], level["level"])

    second = service.clear(member, "ADVANCED", correct_run("ADVANCED"))
    assert second["status"] == "ALREADY" and second["earned_xp"] == 0
    assert second["total_xp"] == first["total_xp"]

    assert ledger(url, member) == [{"event_key": bank.event_key("ADVANCED"), "activity_type": bank.policy_key("ADVANCED"),
                                    "source_type": bank.SOURCE_TYPE, "xp_change": xp[bank.policy_key("ADVANCED")]}]
    cleared = {row["difficulty"]: row["cleared"] for row in service.progress(member)["difficulties"]}
    assert cleared == {"BEGINNER": False, "INTERMEDIATE": False, "ADVANCED": True}


def test_concurrent_clears_by_same_member_award_once(env):
    url = env
    member = new_member(url)
    answers = correct_run("BEGINNER")
    results, errors = [], []

    def worker():
        try:
            results.append(service.clear(member, "BEGINNER", answers)["status"])
        except Exception as exc:  # noqa: BLE001 - 경쟁 중 예외도 실패로 기록
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors
    assert sorted(results) == ["ALREADY", "ALREADY", "ALREADY", "AWARDED"]
    assert len(ledger(url, member)) == 1


def test_skill_total_and_xp_history_label_include_maze(env):
    url = env
    member = new_member(url)
    with db_cursor(read_only=True) as cursor:
        quiz_before = category_xp_progress(cursor, member)
    before = {row["category_code"]: row["total_xp"] for row in get_my_skills(member_id=member)}
    earned = service.clear(member, "INTERMEDIATE", correct_run("INTERMEDIATE"))["earned_xp"]
    skills = get_my_skills(member_id=member)
    after = {row["category_code"]: row["total_xp"] for row in skills}
    assert after[bank.SKILL_CATEGORY] == before[bank.SKILL_CATEGORY] + earned
    assert all(after[code] == before[code] for code in after if code != bank.SKILL_CATEGORY)
    assert all(row["today_xp"] == 0 for row in skills), "미로찾기 XP는 학습실 일일 XP에 넣지 않는다"
    with db_cursor(read_only=True) as cursor:
        assert category_xp_progress(cursor, member) == quiz_before, "학습실 퀴즈 XP 계산은 그대로"

    history = bank.with_activity_labels(query(
        url, "SELECT activity_type, NULL::text AS activity_label FROM member_xp_history WHERE member_id = %s", (member,)))
    name = bank.BANK["levels"]["INTERMEDIATE"]["name"]
    assert history == [{"activity_type": bank.policy_key("INTERMEDIATE"), "activity_label": f"{bank.TITLE} {name} 최초 클리어"}]
