"""LINUX QUEST 실제 PostgreSQL 통합 테스트.

PLAYMATE_LOCAL_TEST_DB_URL에 000~080이 적용된 로컬 일회용 테스트 DB(127.0.0.1/localhost, DB 이름에 test 포함)를
줄 때만 실행한다. 공용 .env DB 설정은 사용하지 않는다.

검증 범위
- 081 최초 적용 / 재실행(멱등) / XP 이력이 남은 상태의 롤백 / 재적용 후 ARCHIVED 유지 / 수동 재공개
- 080(코딩 배틀) 제약·트리거와 공존 (game_* 7테이블 유지, judge_status NULL)
- 스토리 클리어 → 서버 재실행 확정, 최초 1회 XP, 같은 스테이지 재클리어 시 XP 미지급
- 같은 request_id 재전송 중복 차단, 다른 회원 경기 접근 차단
- 동시 경기 시작 경쟁(같은 회원) → 진행 중 경기는 1개, 5xx 없음
- 서로 다른 회원 동시 클리어 → 각자 1회만 XP
- 일일 XP 상한, 자유 실습 XP 미지급, 세션 복원(캐시 비운 뒤 DB 로그 재실행) 중복 지급 없음
"""

from __future__ import annotations

import threading
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import psycopg2
import pytest
from psycopg2.extras import RealDictCursor

from app.core import db_connect
from app.core.db_connect import db_cursor
from app.services import linux_quest_service as service

from backend.tests.local_test_db import require_local_test_db_url, skip_unless_tables

SQL_DIR = Path(__file__).resolve().parents[3] / "database" / "sql"
FORWARD = SQL_DIR / "081_linux_quest.sql"
ROLLBACK = SQL_DIR / "081_linux_quest_rollback.sql"
REPUBLISH = ("UPDATE public.games SET status = 'PUBLISHED', updated_at = NOW() "
             "WHERE slug = 'linux-quest' AND status = 'ARCHIVED'")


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


def run_script(url: str, path_or_sql) -> None:
    sql = path_or_sql.read_text(encoding="utf-8") if isinstance(path_or_sql, Path) else path_or_sql
    connection = psycopg2.connect(url)
    try:
        connection.autocommit = True  # 스크립트가 스스로 BEGIN/COMMIT 한다
        with connection.cursor() as cursor:
            cursor.execute(sql)
    finally:
        connection.close()


def query(url: str, sql: str, params=()):
    connection = psycopg2.connect(url, cursor_factory=RealDictCursor)
    try:
        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            return cursor.fetchall() if cursor.description else None
    finally:
        connection.close()


def ensure_published(url: str) -> None:
    run_script(url, FORWARD)
    run_script(url, REPUBLISH)


@pytest.fixture(scope="module")
def url():
    value = require_local_test_db_url()
    connection = psycopg2.connect(value)
    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            skip_unless_tables(cursor, "members", "member_enrollments", "cohorts", "games", "game_matches",
                               "game_match_players", "game_attempts", "member_xp_history", "member_levels",
                               "xp_award_policies", "xp_limit_policies", "achievement_definitions")
            cursor.execute("""SELECT column_name FROM information_schema.columns
                              WHERE table_schema='public' AND table_name='game_attempts'
                                AND column_name='judge_status'""")
            if cursor.fetchone() is None:
                pytest.skip("080(코딩 배틀)이 적용된 테스트 DB가 필요합니다")
    finally:
        connection.close()
    return value


@pytest.fixture
def env(url, monkeypatch):
    set_db_env(monkeypatch, url)
    ensure_published(url)
    service.LIMITER.reset()
    service.CACHE.clear()
    yield url
    service.CACHE.clear()
    db_connect.close_pool()


def query_commit(url: str, sql: str, params=()):
    connection = psycopg2.connect(url, cursor_factory=RealDictCursor)
    try:
        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            rows = cursor.fetchall() if cursor.description else None
        connection.commit()
        return rows
    finally:
        connection.close()


def new_member(url: str, *, cohort: bool = True) -> int:
    marker = uuid.uuid4().hex[:10]
    member_id = query_commit(url, """INSERT INTO members (nickname, discord_id, member_status)
                                     VALUES (%s, %s, 'ACTIVE') RETURNING member_id""",
                             (f"lq-{marker}", f"lq-{marker}"))[0]["member_id"]
    if cohort:
        cohort_id = query(url, "SELECT cohort_id FROM cohorts ORDER BY cohort_id LIMIT 1")[0]["cohort_id"]
        query_commit(url, """INSERT INTO member_enrollments (member_id, cohort_id, enrollment_status)
                             VALUES (%s, %s, 'ACTIVE')""", (member_id, cohort_id))
    return member_id


def xp_rows(url: str, member_id: int) -> list[dict]:
    return query(url, """SELECT event_key, xp_change AS xp_amount FROM member_xp_history
                         WHERE member_id = %s AND event_key LIKE 'LINUX\\_QUEST:%%' ORDER BY event_key""",
                 (member_id,))


def play(member_id: int, run_id: int, *commands: str) -> dict:
    response = None
    for command in commands:
        response = service.act(member_id, run_id, "command", command, str(uuid.uuid4()))
    return response


def clear_story(member_id: int, stage_id: str = "easy-01") -> dict:
    run = service.start_run(member_id, "STORY", None, stage_id)["run"]
    return play(member_id, run["run_id"], *_solution(stage_id))


def _solution(stage_id: str):
    from app.linux_quest.stages import STAGES
    return STAGES[stage_id].solution


# ---------------------------------------------------------------- migration
def test_migration_lifecycle_with_xp_history_and_battle_schema(env):
    url = env
    run_script(url, FORWARD)  # 재실행(멱등)
    tables = query(url, """SELECT COUNT(*) AS n FROM pg_tables
                           WHERE schemaname='public' AND (tablename='games' OR tablename ~ '^game_')""")
    assert tables[0]["n"] == 7, "080의 GameZone 7테이블 불변식을 깨면 안 된다"
    assert query(url, "SELECT to_regclass('public.linux_quest_stage_records') AS t")[0]["t"] is None
    assert query(url, "SELECT COUNT(*) AS n FROM xp_award_policies WHERE activity_type LIKE 'LINUX\\_QUEST\\_%%'")[0]["n"] == 3

    member = new_member(url)
    result = clear_story(member, "easy-01")["result"]
    assert result["xp"]["status"] == "AWARDED"

    run_script(url, ROLLBACK)
    assert query(url, "SELECT to_regclass('public.linux_quest_runs') AS t")[0]["t"] is None
    assert query(url, "SELECT status FROM games WHERE slug='linux-quest'")[0]["status"] == "ARCHIVED"
    assert len(xp_rows(url, member)) == 1, "롤백해도 XP 원장은 보존된다"
    with db_cursor(read_only=True) as cursor:
        assert service.repo.official_ready(cursor) is False

    run_script(url, FORWARD)  # 롤백 후 재적용
    assert query(url, "SELECT status FROM games WHERE slug='linux-quest'")[0]["status"] == "ARCHIVED"
    with pytest.raises(service.LinuxQuestError) as exc:
        service.start_run(member, "STORY", None, "easy-02")
    assert exc.value.code == "OFFICIAL_UNAVAILABLE"
    run_script(url, REPUBLISH)  # 문서화된 수동 재공개
    assert service.start_run(member, "STORY", None, "easy-02")["run"]["status"] == "RUNNING"


# ---------------------------------------------------------------- story / xp
def test_story_clear_awards_xp_once_and_records_aggregate(env):
    url = env
    member = new_member(url)
    first = clear_story(member, "easy-04")
    assert first["result"]["xp"]["status"] == "AWARDED" and first["result"]["xp"]["xp"] == 10
    second = clear_story(member, "easy-04")
    assert second["result"]["xp"]["status"] == "ALREADY" and second["result"]["xp"]["xp"] == 0
    assert [row["event_key"] for row in xp_rows(url, member)] == ["LINUX_QUEST:STAGE:easy-04"]

    progress = service.progress(member)
    record = next(row for row in progress["stages"] if row["stage_id"] == "easy-04")
    assert record["clear_count"] == 2 and record["best_score"] == 100 and record["xp_awarded"] == 10
    assert record["best_stars"] == 3
    shared = query(url, """SELECT p.score, p.finalized_at IS NOT NULL AS done, m.status, a.judge_status
                           FROM game_match_players p JOIN game_matches m USING (match_id)
                           JOIN game_attempts a USING (match_id) WHERE p.member_id = %s LIMIT 1""", (member,))
    assert shared[0]["score"] == 100 and shared[0]["done"] and shared[0]["status"] == "FINISHED"
    assert shared[0]["judge_status"] is None


def test_hint_reduces_score_and_stars_in_aggregate(env):
    member = new_member(env)
    run = service.start_run(member, "STORY", None, "easy-05")["run"]
    service.act(member, run["run_id"], "hint", None, str(uuid.uuid4()))
    result = play(member, run["run_id"], *_solution("easy-05"))["result"]
    assert result["score"] == 90 and result["stars"] == 2
    record = next(r for r in service.progress(member)["stages"] if r["stage_id"] == "easy-05")
    assert record["best_score"] == 90 and record["best_stars"] == 2


def test_duplicate_request_id_and_foreign_run_are_rejected(env):
    url = env
    owner = new_member(url)
    other = new_member(url)
    run = service.start_run(owner, "STORY", None, "easy-04")["run"]
    request_id = str(uuid.uuid4())
    service.act(owner, run["run_id"], "command", "mkdir workspace", request_id)
    again = service.act(owner, run["run_id"], "command", "mkdir workspace", request_id)
    assert again["view"]["duplicate"] is True
    attempts = query(url, "SELECT COUNT(*) AS n FROM game_attempts WHERE match_id = %s", (run["run_id"],))
    assert attempts[0]["n"] == 1
    for call in (lambda: service.get_run(other, run["run_id"]),
                 lambda: service.act(other, run["run_id"], "command", "ls", str(uuid.uuid4())),
                 lambda: service.finish(other, run["run_id"])):
        with pytest.raises(service.LinuxQuestError) as exc:
            call()
        assert exc.value.status == 404


def test_session_restore_replays_from_db_without_double_award(env):
    url = env
    member = new_member(url)
    run = service.start_run(member, "STORY", None, "easy-07")["run"]
    solution = _solution("easy-07")
    play(member, run["run_id"], *solution[:-1])
    service.CACHE.clear()  # 새로고침 / 다른 워커
    restored = service.get_run(member, run["run_id"])
    assert len(restored["transcript"]) == len(solution) - 1
    final = play(member, run["run_id"], solution[-1])
    assert final["result"]["xp"]["status"] == "AWARDED"
    service.CACHE.clear()
    again = service.get_run(member, run["run_id"])
    assert again["run"]["status"] == "CLEARED"
    assert len(xp_rows(url, member)) == 1


def test_concurrent_start_same_member_keeps_one_running_without_5xx(env):
    """수정 전에는 uq_linux_quest_runs_one_running UniqueViolation(→ HTTP 500)이 재현됐다."""
    url = env
    for _trial in range(5):
        member = new_member(url)
        errors, results = [], []
        barrier = threading.Barrier(4)

        def worker():
            barrier.wait()
            try:
                results.append(service.start_run(member, "STORY", None, "easy-01")["run"]["run_id"])
            except service.LinuxQuestError as exc:  # 정상적인 4xx 는 허용
                results.append(exc.code)
            except Exception as exc:  # noqa: BLE001 - 5xx 원인이 되는 예외
                errors.append(repr(exc))

        service.LIMITER.reset()
        threads = [threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert errors == []
        assert len(results) == 4
        running = query(url, """SELECT COUNT(*) AS n FROM linux_quest_runs
                                WHERE member_id=%s AND run_status='RUNNING'""", (member,))
        assert running[0]["n"] == 1


def test_concurrent_clears_by_different_members_award_each_once(env):
    url = env
    members = [new_member(url) for _ in range(3)]
    runs = {m: service.start_run(m, "STORY", None, "easy-02")["run"]["run_id"] for m in members}
    solution = _solution("easy-02")
    for member in members:
        play(member, runs[member], *solution[:-1])
    errors = []
    barrier = threading.Barrier(len(members))

    def worker(member):
        barrier.wait()
        try:
            play(member, runs[member], solution[-1])
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))

    threads = [threading.Thread(target=worker, args=(m,)) for m in members]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    for member in members:
        assert [r["event_key"] for r in xp_rows(url, member)] == ["LINUX_QUEST:STAGE:easy-02"]


def test_daily_xp_cap(env):
    url = env
    member = new_member(url)
    original = query(url, "SELECT limit_value FROM xp_limit_policies WHERE limit_key='LINUX_QUEST_DAILY_XP'")[0]
    query_commit(url, "UPDATE xp_limit_policies SET limit_value = 15 WHERE limit_key='LINUX_QUEST_DAILY_XP'")
    try:
        assert clear_story(member, "easy-01")["result"]["xp"]["xp"] == 10
        capped = clear_story(member, "easy-02")["result"]["xp"]
        assert capped["xp"] == 5, capped  # 상한까지만 지급
        blocked = clear_story(member, "easy-03")["result"]["xp"]
        assert blocked["status"] == "DAILY_LIMIT" and blocked["xp"] == 0
        total = sum(r["xp_amount"] for r in xp_rows(url, member))
        assert total == 15
    finally:
        query_commit(url, "UPDATE xp_limit_policies SET limit_value = %s WHERE limit_key='LINUX_QUEST_DAILY_XP'",
                     (original["limit_value"],))


def test_practice_and_unenrolled_members_never_get_official_xp(env):
    url = env
    member = new_member(url)
    solution = _solution("easy-01")
    history = [{"kind": "command", "text": text} for text in solution[:-1]]
    response = service.practice_execute(member, "STORY", None, "easy-01", history,
                                        {"kind": "command", "text": solution[-1]})
    assert response["official"] is False and response["result"]["official"] is False
    assert response["result"]["xp"] == {"status": "UNOFFICIAL", "xp": 0}
    assert xp_rows(url, member) == []
    stranger = new_member(url, cohort=False)
    with pytest.raises(service.LinuxQuestError) as exc:
        service.start_run(stranger, "STORY", None, "easy-01")
    assert exc.value.code == "NO_COHORT"


def test_time_attack_finish_and_ranking_use_server_values(env):
    url = env
    member = new_member(url)
    run = service.start_run(member, "TIME_ATTACK", "EASY", None)["run"]
    from app.linux_quest.stages import TIME_ATTACK
    play(member, run["run_id"], *_solution(TIME_ATTACK["EASY"]["stages"][0]))
    finished = service.finish(member, run["run_id"])
    assert finished["run"]["status"] == "FINISHED"
    assert finished["result"]["cleared_count"] == 1 and finished["result"]["xp"]["status"] == "NOT_APPLICABLE"
    board = service.rankings(member, "EASY")
    assert board["me"] is not None and board["me"]["cleared_count"] == 1
    assert xp_rows(url, member) == []
    assert query(url, "SELECT status FROM game_matches WHERE match_id=%s", (run["run_id"],))[0]["status"] == "FINISHED"
