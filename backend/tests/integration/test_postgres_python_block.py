"""Code Shuffle(python-block) 082 마이그레이션 실제 PostgreSQL 통합 테스트.

로컬 일회용 PostgreSQL 템플릿 DB 두 개를 줄 때만 실행한다(127.0.0.1/localhost, DB 이름에 test 포함).
  PLAYMATE_PB082_FULL_TEMPLATE_URL : 000~081 적용(080·081 포함, 검증·롤백·배포 후 전용 SQL 제외)
  PLAYMATE_PB082_MIN_TEMPLATE_URL  : 000~079 적용(080·081 없이 최소 전제만)
각 테스트는 템플릿을 복제한 새 DB(pb082_<임의값>_test)에서 실행하고 끝나면 그 복제 DB만 삭제한다.
템플릿 DB에는 접속해 쓰지 않는다. 공용 .env DB 설정은 사용하지 않는다.
"""

from __future__ import annotations

import json
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from random import Random
from urllib.parse import urlsplit, urlunsplit

import psycopg2
import pytest
from psycopg2 import errors, sql
from psycopg2.extras import RealDictCursor

from app.python_block import scoring
from app.python_block.bank import MAX_PROBLEM_BYTES, load_bank, validate_problem
from app.python_block.grader import (
    MAX_SUBMISSION_BLOCKS,
    from_snapshot,
    issue_problem,
    judge,
    problem_to_raw,
    to_snapshot,
)

from backend.tests.local_test_db import require_local_test_db_url

SQL_DIR = Path(__file__).resolve().parents[3] / "database" / "sql"
FORWARD = SQL_DIR / "082_python_block.sql"
ROLLBACK = SQL_DIR / "082_python_block_rollback.sql"
LINUX_QUEST = SQL_DIR / "081_linux_quest.sql"
FULL_ENV = "PLAYMATE_PB082_FULL_TEMPLATE_URL"
MIN_ENV = "PLAYMATE_PB082_MIN_TEMPLATE_URL"
SNAPSHOT_LIMIT = 32768
AWARD_KEYS = ("PYTHON_BLOCK_EASY", "PYTHON_BLOCK_NORMAL", "PYTHON_BLOCK_HARD")
TABLE_COMMENT = "Code Shuffle(python-block) 경기별 출제·진행 메타데이터. owner=082_python_block"


# ---------------------------------------------------------------- DB 도우미

def _with_db(url: str, name: str) -> str:
    return urlunsplit(urlsplit(url)._replace(path="/" + name))


@contextmanager
def clone_db(template_url: str | None):
    """템플릿을 복제한 일회용 DB. template_url이 None이면 빈 DB(template0)."""
    base = template_url or require_local_test_db_url(FULL_ENV)
    template = urlsplit(template_url).path.lstrip("/") if template_url else "template0"
    name = f"pb082_{uuid.uuid4().hex[:12]}_test"
    admin = psycopg2.connect(_with_db(base, "postgres"))
    admin.autocommit = True
    try:
        with admin.cursor() as cursor:
            cursor.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(name), sql.Identifier(template)))
        try:
            yield _with_db(base, name)
        finally:
            with admin.cursor() as cursor:
                cursor.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
    finally:
        admin.close()


def connect(url: str):
    connection = psycopg2.connect(url, cursor_factory=RealDictCursor)
    connection.autocommit = True
    return connection


def run_script(url: str, path_or_sql) -> list[str]:
    """스크립트를 그대로 실행한다(스크립트가 스스로 BEGIN/COMMIT). NOTICE 목록을 돌려준다."""
    text = path_or_sql.read_text(encoding="utf-8") if isinstance(path_or_sql, Path) else path_or_sql
    connection = connect(url)
    try:
        with connection.cursor() as cursor:
            cursor.execute(text)
        return list(connection.notices)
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
    row = query(url, statement, params)[0]
    return next(iter(row.values()))


def fails(url: str, statement: str, params=None, *, code: str, match: str | None = None) -> str:
    with pytest.raises(psycopg2.Error) as info:
        query(url, statement, params)
    assert info.value.pgcode == code, (info.value.pgcode, str(info.value))
    if match is not None:
        assert match in str(info.value), str(info.value)
    return str(info.value)


def script_fails(url: str, path_or_sql, match: str, code: str | None = None) -> str:
    with pytest.raises(psycopg2.Error) as info:
        run_script(url, path_or_sql)
    assert match in str(info.value), str(info.value)
    if code is not None:
        assert info.value.pgcode == code, (info.value.pgcode, str(info.value))
    return str(info.value)


def owned_state(url: str) -> dict:
    """082 소유 객체 존재 여부와 행 버전(xmin). 변경이 없었는지 비교할 때 쓴다."""
    return query(url, """
        SELECT to_regclass('public.python_block_runs')::TEXT AS table_name,
               to_regprocedure('public.fn_python_block_runs_guard_082()')::TEXT AS function_name,
               (SELECT xmin::TEXT FROM pg_class WHERE oid = to_regclass('public.python_block_runs')) AS table_xmin,
               (SELECT xmin::TEXT FROM pg_proc
                 WHERE oid = to_regprocedure('public.fn_python_block_runs_guard_082()')) AS function_xmin,
               (SELECT string_agg(xmin::TEXT, ',' ORDER BY tgname) FROM pg_trigger
                 WHERE tgrelid = to_regclass('public.python_block_runs')) AS trigger_xmin,
               (SELECT string_agg(c.relname || ':' || c.xmin::TEXT, ',' ORDER BY c.relname)
                  FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
                 WHERE i.indrelid = to_regclass('public.python_block_runs')) AS index_xmin,
               (SELECT row_to_json(g)::TEXT FROM (SELECT xmin::TEXT AS x, game_id, title, status, rules
                                                   FROM games WHERE slug = 'python-block') g) AS game,
               (SELECT string_agg(activity_type || '=' || xp_amount || '@' || xmin::TEXT, ',' ORDER BY activity_type)
                  FROM xp_award_policies WHERE activity_type LIKE 'PYTHON\\_BLOCK\\_%') AS award,
               (SELECT string_agg(limit_key || '=' || limit_value || '@' || xmin::TEXT, ',' ORDER BY limit_key)
                  FROM xp_limit_policies WHERE limit_key LIKE 'PYTHON\\_BLOCK\\_%') AS xp_limit
    """)[0]


EMPTY_STATE_KEYS = ("table_name", "function_name", "game", "award", "xp_limit")


def assert_not_applied(url: str) -> None:
    state = owned_state(url)
    assert all(state[key] is None for key in EMPTY_STATE_KEYS), state


def table_fingerprint(url: str, table: str, where: str = "TRUE") -> str:
    """기존 데이터 보존 비교용: 행 전체를 정렬한 md5."""
    return scalar(url, f"SELECT md5(COALESCE(string_agg(t::TEXT, '|' ORDER BY t::TEXT), '')) "
                       f"FROM public.{table} AS t WHERE {where}")


def game_table_count(url: str) -> int:
    return scalar(url, r"""SELECT COUNT(*) FROM information_schema.tables
                          WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
                            AND (table_name = 'games' OR table_name LIKE 'game\_%')""")


# ---------------------------------------------------------------- 게임 데이터 도우미

BANK = None


def bank():
    global BANK
    if BANK is None:
        BANK = load_bank()
    return BANK


def snapshot_for(problem_id: str = "pb-0001", seed: int = 1) -> dict:
    return to_snapshot(issue_problem(bank().get(problem_id), rng=Random(seed)))


def new_member(url: str) -> tuple[int, int]:
    marker = uuid.uuid4().hex[:10]
    member_id = scalar(url, """INSERT INTO members (nickname, discord_id, member_status)
                               VALUES (%s, %s, 'ACTIVE') RETURNING member_id""", (f"pb-{marker}", f"pb-{marker}"))
    cohort_id = scalar(url, "SELECT cohort_id FROM cohorts ORDER BY cohort_id LIMIT 1")
    query(url, "INSERT INTO member_enrollments (member_id, cohort_id, enrollment_status) VALUES (%s, %s, 'ACTIVE')",
          (member_id, cohort_id))
    return member_id, cohort_id


def start_match(url: str, member: tuple[int, int], *, slug: str = "python-block", status: str = "RUNNING") -> int:
    member_id, cohort_id = member
    match_id = scalar(url, """
        INSERT INTO game_matches (game_id, game_mode, host_member_id, status, max_players, started_at)
        VALUES ((SELECT game_id FROM games WHERE slug = %s), 'SOLO', %s, %s, 1, NOW() - INTERVAL '5 seconds')
        RETURNING match_id""", (slug, member_id, status))
    query(url, "INSERT INTO game_match_players (match_id, member_id, cohort_id) VALUES (%s, %s, %s)",
          (match_id, member_id, cohort_id))
    return match_id


INSERT_RUN = """
    INSERT INTO python_block_runs
        (match_id, member_id, difficulty, problem_id, problem_version, problem_hash, is_ranked,
         time_limit_ms, deadline_at, max_attempts, score_policy_version, snapshot)
    VALUES (%(match_id)s, %(member_id)s, %(difficulty)s, %(problem_id)s, %(problem_version)s, %(problem_hash)s,
            %(is_ranked)s, %(time_limit_ms)s,
            (SELECT started_at FROM game_matches WHERE match_id = %(deadline_match)s)
                + %(time_limit_ms)s * INTERVAL '1 millisecond' + %(deadline_shift)s * INTERVAL '1 millisecond',
            %(max_attempts)s, %(score_policy_version)s, %(snapshot)s::jsonb)
"""


def run_params(match_id: int, member_id: int, *, snapshot: dict | None = None, problem_id: str = "pb-0001",
               is_ranked: bool = True, **overrides) -> dict:
    snap = snapshot if snapshot is not None else snapshot_for(problem_id)
    problem = snap["problem"]
    params = {
        "match_id": match_id, "member_id": member_id, "difficulty": problem["difficulty"],
        "problem_id": problem["id"], "problem_version": problem["version"], "problem_hash": snap["content_hash"],
        "is_ranked": is_ranked, "time_limit_ms": scoring.time_limit_ms(problem["difficulty"]),
        "deadline_match": match_id, "deadline_shift": 0, "max_attempts": scoring.MAX_ATTEMPTS,
        "score_policy_version": scoring.SCORE_POLICY_VERSION, "snapshot": json.dumps(snap, ensure_ascii=False),
    }
    params.update(overrides)
    return params


def insert_run(url: str, match_id: int, member_id: int, **kwargs) -> int:
    query(url, INSERT_RUN, run_params(match_id, member_id, **kwargs))
    return match_id


def new_run(url: str, member=None, **kwargs) -> tuple[int, tuple[int, int]]:
    member = member or new_member(url)
    match_id = start_match(url, member)
    insert_run(url, match_id, member[0], **kwargs)
    return match_id, member


REMAINING_SQL = "floor(extract(epoch FROM deadline_at - NOW()) * 1000)::int"

# 상태 전이 계약(DB 트리거·CHECK와 같음)
#   정답 → CLEARED, 제출 수 +1, 마감 전, 잔여 시간 = floor(deadline_at - finished_at)
#   마지막 오답 → FAILED, 제출 수 +1 = max_attempts, 마감 전
#   포기 → ABANDONED(마감 전) / 시간 초과 → EXPIRED(마감 이후), 제출 수 유지
FINISH_DEFAULTS = {
    "ABANDONED": {"finished_at": "NOW()"},
    "EXPIRED": {"finished_at": "deadline_at"},
    "CLEARED": {"finished_at": "NOW()", "attempts_used": "attempts_used + 1", "remaining_ms_at_clear": REMAINING_SQL},
    "FAILED": {"finished_at": "NOW()", "attempts_used": "attempts_used + 1"},
}


def finish(url: str, match_id: int, status: str = "ABANDONED", **fields) -> None:
    values = {"run_status": f"'{status}'", **FINISH_DEFAULTS[status], **fields}
    assignments = ", ".join(f"{key} = {value}" for key, value in values.items())
    query(url, f"UPDATE python_block_runs SET {assignments} WHERE match_id = %s", (match_id,))


def submit_wrong(url: str, match_id: int, times: int = 1) -> None:
    """RUNNING 중 오답 제출: 제출 수를 1씩 늘린다."""
    for _ in range(times):
        query(url, "UPDATE python_block_runs SET attempts_used = attempts_used + 1 WHERE match_id = %s", (match_id,))


def set_xp(url: str, match_id: int, status: str, amount: int = 0) -> None:
    query(url, "UPDATE python_block_runs SET xp_status = %s, xp_awarded = %s WHERE match_id = %s",
          (status, amount, match_id))


def max_size_problem() -> dict:
    """문제은행 한도 안에서 가장 큰 HARD 문제 원본(블록 15개, 정답 8개, 긴 한국어 텍스트)."""
    keys = [f"k{i:03d}" for i in range(MAX_SUBMISSION_BLOCKS)]

    def build(fill: int) -> dict:
        blocks = [{"key": key, "indent": 0, "code": f'print("{index:02d}' + "가" * fill + '")'}
                  for index, key in enumerate(keys)]
        answers = [keys[shift:] + keys[:shift] for shift in range(8)]
        by_key = {block["key"]: block["code"] for block in blocks}
        return {
            "id": "pb-9999", "version": 1, "difficulty": "HARD", "topic": "algorithms",
            "title": "가" * 80, "description": "나" * 600,
            "blocks": blocks, "answers": answers,
            "solution": "\n".join(by_key[key] for key in answers[0]),
            "expected_output": "다" * 1000, "explanation": "라" * 1500, "status": "active",
        }

    best = None
    for fill in range(1, 240):
        raw = build(fill)
        if len(raw["blocks"][0]["code"]) > 240:
            break
        if len(json.dumps(raw, ensure_ascii=False).encode("utf-8")) > MAX_PROBLEM_BYTES:
            break
        best = raw
    assert best is not None
    return best


# ---------------------------------------------------------------- fixtures

@pytest.fixture
def full_template() -> str:
    return require_local_test_db_url(FULL_ENV)


@pytest.fixture
def min_template() -> str:
    return require_local_test_db_url(MIN_ENV)


@pytest.fixture
def full_url(full_template):
    with clone_db(full_template) as url:
        yield url


@pytest.fixture
def min_url(min_template):
    with clone_db(min_template) as url:
        yield url


@pytest.fixture
def applied(full_url):
    run_script(full_url, FORWARD)
    return full_url


# ================================================================ 적용·재실행·롤백 수명주기

def test_first_apply_creates_owned_objects(full_url):
    notices = run_script(full_url, FORWARD)
    assert any("first apply completed" in notice for notice in notices)
    game = query(full_url, """SELECT title, category_code, category_name, category_sort_order, game_type, status,
                                     supported_modes, rules->>'migration' AS owner FROM games
                              WHERE slug = 'python-block'""")
    assert game == [{"title": "Code Shuffle", "category_code": "PYTHON", "category_name": "Python",
                     "category_sort_order": 10, "game_type": "MINI", "status": "DRAFT",
                     "supported_modes": ["SOLO"], "owner": "082_python_block"}]
    award = query(full_url, "SELECT activity_type, xp_amount FROM xp_award_policies "
                            "WHERE activity_type LIKE 'PYTHON\\_BLOCK\\_%' ORDER BY xp_amount")
    assert [(row["activity_type"], row["xp_amount"]) for row in award] == list(zip(AWARD_KEYS, (10, 20, 30)))
    assert scalar(full_url, "SELECT limit_value FROM xp_limit_policies WHERE limit_key = 'PYTHON_BLOCK_DAILY_XP'") == 150
    assert scalar(full_url, "SELECT obj_description('public.python_block_runs'::regclass, 'pg_class')") == TABLE_COMMENT
    indexes = {row["indexname"] for row in query(
        full_url, "SELECT indexname FROM pg_indexes WHERE tablename = 'python_block_runs'")}
    assert indexes == {"pk_python_block_runs", "uq_python_block_runs_one_running", "uq_python_block_runs_one_ranked",
                       "idx_python_block_runs_member_recent", "idx_python_block_runs_member_problem",
                       "idx_python_block_runs_ranked_clear"}


def test_rerun_issues_no_ddl_or_dml(applied):
    before = owned_state(applied)
    notices = run_script(applied, FORWARD)
    assert any("verifying definitions only" in notice for notice in notices)
    assert owned_state(applied) == before


def test_rerun_keeps_published_game_and_tuned_xp(applied):
    query(applied, "UPDATE games SET status = 'PUBLISHED', title = 'Code Shuffle Beta' WHERE slug = 'python-block'")
    query(applied, "UPDATE xp_award_policies SET xp_amount = 15 WHERE activity_type = 'PYTHON_BLOCK_EASY'")
    query(applied, "UPDATE xp_limit_policies SET limit_value = 90 WHERE limit_key = 'PYTHON_BLOCK_DAILY_XP'")
    before = owned_state(applied)
    run_script(applied, FORWARD)
    assert owned_state(applied) == before
    assert scalar(applied, "SELECT status FROM games WHERE slug = 'python-block'") == "PUBLISHED"
    assert scalar(applied, "SELECT xp_amount FROM xp_award_policies WHERE activity_type = 'PYTHON_BLOCK_EASY'") == 15


def test_rollback_removes_only_owned_objects(full_url):
    before = {table: table_fingerprint(full_url, table)
              for table in ("games", "xp_award_policies", "xp_limit_policies", "member_xp_history")}
    run_script(full_url, FORWARD)
    notices = run_script(full_url, ROLLBACK)
    assert any("rollback: removed" in notice for notice in notices)
    assert_not_applied(full_url)
    assert {table: table_fingerprint(full_url, table) for table in before} == before


def test_rollback_rerun_is_noop(applied):
    run_script(applied, ROLLBACK)
    notices = run_script(applied, ROLLBACK)
    assert any("nothing to roll back" in notice for notice in notices)
    assert_not_applied(applied)


def test_reapply_after_rollback_and_rerun(applied):
    run_script(applied, ROLLBACK)
    assert any("first apply completed" in n for n in run_script(applied, FORWARD))
    assert any("verifying definitions only" in n for n in run_script(applied, FORWARD))
    match_id, _ = new_run(applied)
    assert scalar(applied, "SELECT run_status FROM python_block_runs WHERE match_id = %s", (match_id,)) == "RUNNING"


# ================================================================ 사전 조건·충돌·불완전 상태

def test_missing_prerequisite_aborts_without_changes(full_template):
    with clone_db(None) as empty_url:
        script_fails(empty_url, FORWARD, "082 prerequisite: missing tables")
        assert scalar(empty_url, "SELECT COUNT(*) FROM pg_class WHERE relnamespace = 'public'::regnamespace") == 0


@pytest.mark.parametrize("breakage, message", [
    ("ALTER TABLE games DROP CONSTRAINT games_status_check; "
     "ALTER TABLE games ADD CONSTRAINT games_status_check CHECK (status IN ('PUBLISHED', 'ARCHIVED')) NOT VALID",
     "must allow DRAFT"),
    ("ALTER TABLE game_match_players DROP CONSTRAINT game_match_players_match_id_fkey; "
     "ALTER TABLE game_match_players ADD CONSTRAINT game_match_players_match_id_fkey "
     "FOREIGN KEY (match_id) REFERENCES game_matches(match_id)",
     "ON DELETE CASCADE required"),
    ("ALTER TABLE game_matches RENAME COLUMN started_at TO started_at_old", "missing or different columns"),
    ("ALTER TABLE member_xp_history RENAME COLUMN event_key TO event_key_old", "missing or different columns"),
], ids=["status-check-without-draft", "player-fk-without-cascade", "match-started-at-missing",
        "xp-event-key-missing"])
def test_wrong_prerequisite_definition_aborts(full_url, breakage, message):
    query(full_url, breakage)
    script_fails(full_url, FORWARD, message)
    assert_not_applied(full_url)


def test_backend_only_prerequisites_are_not_required_by_082(full_url):
    """Backend 서비스 전제(결과 컬럼·game_attempts·member_levels 등)는 082 적용 조건이 아니다."""
    query(full_url, "ALTER TABLE game_match_players RENAME COLUMN finalized_at TO finalized_at_backend; "
                    "ALTER TABLE game_attempts RENAME TO game_attempts_backend; "
                    "ALTER TABLE member_levels RENAME TO member_levels_backend")
    assert any("first apply completed" in n for n in run_script(full_url, FORWARD))
    assert any("verifying definitions only" in n for n in run_script(full_url, FORWARD))


@pytest.mark.parametrize("damage", [
    "DROP TRIGGER trg_python_block_runs_guard_082 ON python_block_runs; DROP FUNCTION fn_python_block_runs_guard_082()",
    "DELETE FROM xp_award_policies WHERE activity_type = 'PYTHON_BLOCK_HARD'",
    "DELETE FROM xp_limit_policies WHERE limit_key = 'PYTHON_BLOCK_DAILY_XP'",
], ids=["function-missing", "award-policy-missing", "limit-policy-missing"])
def test_incomplete_state_aborts_without_repair(applied, damage):
    query(applied, damage)
    before = owned_state(applied)
    script_fails(applied, FORWARD, "082 incomplete state")
    assert owned_state(applied) == before


def test_partial_new_table_without_marker_is_conflict(full_url):
    query(full_url, "CREATE TABLE python_block_runs (match_id BIGINT PRIMARY KEY)")
    script_fails(full_url, FORWARD, "082 conflict: unexpected existing object")
    assert scalar(full_url, "SELECT COUNT(*) FROM games WHERE slug = 'python-block'") == 0
    assert scalar(full_url, "SELECT obj_description('public.python_block_runs'::regclass, 'pg_class')") is None


@pytest.mark.parametrize("change, message", [
    ("ALTER TABLE python_block_runs ALTER COLUMN problem_hash TYPE VARCHAR(80)", "python_block_runs columns"),
    ("ALTER TABLE python_block_runs ALTER COLUMN run_status SET DEFAULT 'CLEARED'", "python_block_runs columns"),
    ("ALTER TABLE python_block_runs DROP CONSTRAINT chk_python_block_runs_xp; "
     "ALTER TABLE python_block_runs ADD CONSTRAINT chk_python_block_runs_xp CHECK (xp_awarded >= 0) NOT VALID",
     "python_block_runs constraints"),
    ("ALTER TABLE python_block_runs DROP CONSTRAINT chk_python_block_runs_snapshot; "
     "ALTER TABLE python_block_runs ADD CONSTRAINT chk_python_block_runs_snapshot "
     "CHECK (jsonb_typeof(snapshot) = 'object' AND octet_length(snapshot::text) <= 32768) NOT VALID",
     "python_block_runs constraints"),
    ("DROP INDEX uq_python_block_runs_one_running; "
     "CREATE UNIQUE INDEX uq_python_block_runs_one_running ON python_block_runs (member_id, run_status)",
     "python_block_runs indexes"),
    ("CREATE INDEX idx_extra_python_block ON python_block_runs (problem_id)", "python_block_runs indexes"),
    ("ALTER TABLE python_block_runs DISABLE TRIGGER trg_python_block_runs_guard_082", "python_block_runs triggers"),
    ("CREATE OR REPLACE FUNCTION fn_python_block_runs_guard_082() RETURNS trigger LANGUAGE plpgsql "
     "SET search_path = pg_catalog, pg_temp AS $$BEGIN RETURN NEW; END;$$", "fn_python_block_runs_guard_082"),
], ids=["column-type", "column-default", "constraint-changed", "constraint-not-valid", "index-predicate",
        "extra-index", "trigger-disabled", "function-body"])
def test_differently_defined_existing_object_aborts(applied, change, message):
    query(applied, change)
    before = owned_state(applied)
    script_fails(applied, FORWARD, f"082 definition mismatch: {message}")
    assert owned_state(applied) == before


def test_existing_catalog_row_is_conflict_not_overwritten(full_url):
    query(full_url, """INSERT INTO games (slug, title, category_code, category_name, category_sort_order,
                                         game_type, status, rules, supported_modes)
                       VALUES ('python-block', 'Other Team Game', 'PYTHON', 'Python', 10, 'QUIZ', 'PUBLISHED',
                               '{}', ARRAY['SOLO'])""")
    before = table_fingerprint(full_url, "games")
    script_fails(full_url, FORWARD, "082 conflict: unexpected existing object")
    assert table_fingerprint(full_url, "games") == before
    assert to_regclass(full_url) is None


def to_regclass(url: str):
    return scalar(url, "SELECT to_regclass('public.python_block_runs')::TEXT")


@pytest.mark.parametrize("statement", [
    "INSERT INTO xp_award_policies (activity_type, xp_amount) VALUES ('PYTHON_BLOCK_EASY', 99)",
    "INSERT INTO xp_limit_policies (limit_key, limit_value) VALUES ('PYTHON_BLOCK_DAILY_XP', 99)",
], ids=["award-policy", "limit-policy"])
def test_existing_xp_policy_is_conflict_not_overwritten(full_url, statement):
    query(full_url, statement)
    before = (table_fingerprint(full_url, "xp_award_policies"), table_fingerprint(full_url, "xp_limit_policies"))
    script_fails(full_url, FORWARD, "082 conflict: XP policies with 082 names already exist")
    assert (table_fingerprint(full_url, "xp_award_policies"),
            table_fingerprint(full_url, "xp_limit_policies")) == before
    assert to_regclass(full_url) is None


def test_existing_data_and_other_policies_preserved(full_url):
    member = new_member(full_url)
    query(full_url, """INSERT INTO member_xp_history (member_id, activity_type, source_type, event_key, xp_change,
                                                     activity_date)
                       VALUES (%s, 'LINUX_QUEST_EASY', 'LINUX_QUEST', 'LINUX_QUEST:test', 10, CURRENT_DATE)""",
          (member[0],))
    linux_match = start_match(full_url, member, slug="linux-quest")
    query(full_url, """INSERT INTO linux_quest_runs (match_id, member_id, play_mode, difficulty, stage_id)
                       VALUES (%s, %s, 'STORY', 'EASY', 'easy-01')""", (linux_match, member[0]))
    tables = ("member_xp_history", "xp_award_policies", "xp_limit_policies", "linux_quest_runs", "game_matches",
              "game_match_players", "achievement_definitions", "member_levels")
    before = {table: table_fingerprint(full_url, table) for table in tables}
    before["games"] = table_fingerprint(full_url, "games")
    run_script(full_url, FORWARD)
    after = {table: table_fingerprint(full_url, table) for table in tables
             if table not in ("xp_award_policies", "xp_limit_policies")}
    assert after == {k: v for k, v in before.items() if k in after}
    assert table_fingerprint(full_url, "xp_award_policies", "activity_type NOT LIKE 'PYTHON\\_BLOCK\\_%'") \
        == before["xp_award_policies"]
    assert table_fingerprint(full_url, "xp_limit_policies", "limit_key NOT LIKE 'PYTHON\\_BLOCK\\_%'") \
        == before["xp_limit_policies"]
    assert table_fingerprint(full_url, "games", "slug <> 'python-block'") == before["games"]
    run_script(full_url, ROLLBACK)
    assert {table: table_fingerprint(full_url, table) for table in before} == before


# ================================================================ 제약: 유일성·회원/경기 조합

def test_one_running_run_per_member(applied):
    match_id, member = new_run(applied)
    second = start_match(applied, member)
    fails(applied, INSERT_RUN, run_params(second, member[0], problem_id="pb-0002"), code="23505",
          match="uq_python_block_runs_one_running")
    finish(applied, match_id)
    insert_run(applied, second, member[0], problem_id="pb-0002")
    other = new_member(applied)
    new_run(applied, other)  # 다른 회원은 영향 없음


def test_one_ranked_run_per_member_and_problem(applied):
    match_id, member = new_run(applied, problem_id="pb-0003")
    finish(applied, match_id)  # 포기해도 공식 1회는 사용한 것
    again = start_match(applied, member)
    fails(applied, INSERT_RUN, run_params(again, member[0], problem_id="pb-0003"), code="23505",
          match="uq_python_block_runs_one_ranked")
    insert_run(applied, again, member[0], problem_id="pb-0003", is_ranked=False)  # 재도전은 비공식
    finish(applied, again)
    new_run(applied, member, problem_id="pb-0004")  # 다른 문제의 공식 도전은 가능
    new_run(applied, new_member(applied), problem_id="pb-0003")  # 다른 회원도 가능


def test_practice_repeats_allowed(applied):
    member = new_member(applied)
    for _ in range(3):
        match_id, _ = new_run(applied, member, problem_id="pb-0005", is_ranked=False)
        finish(applied, match_id, "CLEARED")
        set_xp(applied, match_id, "INELIGIBLE")
    match_id, _ = new_run(applied, member, problem_id="pb-0005", is_ranked=True)
    assert scalar(applied, "SELECT COUNT(*) FROM python_block_runs WHERE member_id = %s AND problem_id = 'pb-0005'",
                  (member[0],)) == 4


def test_wrong_member_or_match_combination_rejected(applied):
    owner = new_member(applied)
    stranger = new_member(applied)
    match_id = start_match(applied, owner)
    # 경기 주인이 아닌 회원(참가자 행 없음) → 트리거 거부
    fails(applied, INSERT_RUN, run_params(match_id, stranger[0]), code="23514", match="hosted by member")
    # 경기 주인이지만 참가자 행이 없는 경기 → 복합 FK 위반
    no_player = scalar(applied, """
        INSERT INTO game_matches (game_id, game_mode, host_member_id, status, max_players, started_at)
        VALUES ((SELECT game_id FROM games WHERE slug = 'python-block'), 'SOLO', %s, 'RUNNING', 1, NOW())
        RETURNING match_id""", (stranger[0],))
    fails(applied, INSERT_RUN, run_params(no_player, stranger[0]), code="23503", match="fk_python_block_runs_player")
    # 참가자 행은 있지만 경기 주인이 아닌 회원 → 트리거 거부
    query(applied, "INSERT INTO game_match_players (match_id, member_id, cohort_id) VALUES (%s, %s, %s)",
          (match_id, stranger[0], stranger[1]))
    fails(applied, INSERT_RUN, run_params(match_id, stranger[0]), code="23514", match="hosted by member")
    # 다른 게임(linux-quest)의 경기 → 거부
    linux_match = start_match(applied, owner, slug="linux-quest")
    fails(applied, INSERT_RUN, run_params(linux_match, owner[0]), code="23514", match="not a python-block SOLO match")
    # 진행 중이 아닌 경기, 마감 시각 불일치 → 거부
    waiting = start_match(applied, new_member(applied), status="WAITING")
    fails(applied, INSERT_RUN, run_params(waiting, scalar(applied, "SELECT host_member_id FROM game_matches "
                                                                    "WHERE match_id = %s", (waiting,))),
          code="23514", match="match must be RUNNING")
    fails(applied, INSERT_RUN, run_params(match_id, owner[0], deadline_shift=1), code="23514",
          match="deadline_at must equal")
    # 새 실행은 RUNNING·시도 0회로만 시작
    fails(applied, INSERT_RUN.replace("score_policy_version, snapshot)", "score_policy_version, snapshot, attempts_used)")
          .replace("%(snapshot)s::jsonb)", "%(snapshot)s::jsonb, 1)"),
          run_params(match_id, owner[0]), code="23514", match="must start RUNNING")


def test_match_delete_cascades_to_run(applied):
    match_id, _ = new_run(applied)
    query(applied, "DELETE FROM game_matches WHERE match_id = %s", (match_id,))
    assert scalar(applied, "SELECT COUNT(*) FROM python_block_runs WHERE match_id = %s", (match_id,)) == 0


# ================================================================ 스냅샷

def test_snapshot_round_trip_for_every_bank_problem(applied):
    """초기 30문제 전체 + 새 문제 대표(난이도별 최대 크기·최다 정답·최다 줄)를 실제 JSONB로 왕복한다.

    1,000문제 전체의 스냅샷 왕복은 순수 Python 테스트(test_python_block_full_bank.py)가 확인한다.
    """
    member = new_member(applied)
    problems = [f"pb-{n:04d}" for n in range(1, 31)]
    added = [p for p in bank().problems.values() if p.id not in problems]
    for difficulty in ("EASY", "NORMAL", "HARD"):
        group = [p for p in added if p.difficulty == difficulty]
        for size in (lambda p: len(json.dumps(problem_to_raw(p), ensure_ascii=False).encode("utf-8")),
                     lambda p: len(p.answers), lambda p: max(b.code.count("\n") for b in p.blocks)):
            chosen = max((p for p in group if p.id not in problems), key=size)
            problems.append(chosen.id)
    assert len(problems) == len(set(problems)) == 39
    for index, problem_id in enumerate(problems):
        issue = issue_problem(bank().get(problem_id), rng=Random(index))
        snap = to_snapshot(issue)
        match_id, _ = new_run(applied, member, snapshot=snap, is_ranked=False)
        stored = scalar(applied, "SELECT snapshot FROM python_block_runs WHERE match_id = %s", (match_id,))
        restored = from_snapshot(stored)
        assert stored == snap
        assert problem_to_raw(restored.problem) == problem_to_raw(issue.problem)
        assert restored.problem.content_hash == issue.problem.content_hash
        assert restored.blocks == issue.blocks
        by_key = {item.key: item.public_id for item in restored.blocks}
        assert judge(restored, [by_key[key] for key in restored.problem.answers[0]]).correct
        finish(applied, match_id)


def test_largest_allowed_snapshot_fits_db_limit(applied):
    raw = max_size_problem()
    problem = validate_problem(raw, expected_difficulty="HARD")
    raw_bytes = len(json.dumps(raw, ensure_ascii=False).encode("utf-8"))
    assert MAX_PROBLEM_BYTES - 200 < raw_bytes <= MAX_PROBLEM_BYTES
    snap = to_snapshot(issue_problem(problem, rng=Random(7)))
    python_bytes = len(json.dumps(snap, ensure_ascii=False).encode("utf-8"))
    match_id, _ = new_run(applied, snapshot=snap)
    db_bytes = scalar(applied, "SELECT octet_length(snapshot::text) FROM python_block_runs WHERE match_id = %s",
                      (match_id,))
    # 문제은행 한도 + 스냅샷 머리(버전·해시·발급 ID 15개)가 DB 한도의 절반 수준에 머문다
    assert db_bytes <= python_bytes + 64 and python_bytes <= SNAPSHOT_LIMIT // 2 + 2048
    restored = from_snapshot(scalar(applied, "SELECT snapshot FROM python_block_runs WHERE match_id = %s",
                                    (match_id,)))
    assert restored.problem.content_hash == problem.content_hash


def test_snapshot_change_rejected(applied):
    match_id, _ = new_run(applied)
    fails(applied, "UPDATE python_block_runs SET snapshot = snapshot || '{\"extra\": 1}' WHERE match_id = %s",
          (match_id,), code="23514", match="issued fields are immutable")
    fails(applied, "UPDATE python_block_runs SET snapshot = jsonb_set(snapshot, '{issued,0,key}', '\"zz\"') "
                   "WHERE match_id = %s", (match_id,), code="23514", match="issued fields are immutable")


@pytest.mark.parametrize("payload, code, constraint", [
    ("[]", "23514", "chk_python_block_runs_snapshot"),
    ('"text"', "23514", "chk_python_block_runs_snapshot"),
    ("{bad json", "22P02", None),
    ("OVERSIZE", "23514", "chk_python_block_runs_snapshot"),
], ids=["array", "scalar", "invalid-json", "oversize"])
def test_snapshot_bad_json_and_oversize_rejected(applied, payload, code, constraint):
    member = new_member(applied)
    match_id = start_match(applied, member)
    params = run_params(match_id, member[0])
    if payload == "OVERSIZE":
        snap = snapshot_for()
        snap["pad"] = "x" * SNAPSHOT_LIMIT
        params["snapshot"] = json.dumps(snap)
    else:
        params["snapshot"] = payload
    fails(applied, INSERT_RUN, params, code=code, match=constraint)


@pytest.mark.parametrize("override", [
    {"problem_hash": "0" * 64},
    {"problem_id": "pb-0002"},
    {"problem_version": 2},
    {"difficulty": "HARD"},
    {"snapshot_version": 2},
    {"issued": None},
], ids=["hash", "problem-id", "version", "difficulty", "snapshot-version", "issued-missing"])
def test_snapshot_identity_mismatch_rejected(applied, override):
    member = new_member(applied)
    match_id = start_match(applied, member)
    snap = snapshot_for()
    params = run_params(match_id, member[0], snapshot=snap)
    if "snapshot_version" in override:
        snap["snapshot_version"] = override["snapshot_version"]
        params["snapshot"] = json.dumps(snap)
    elif "issued" in override:
        del snap["issued"]
        params["snapshot"] = json.dumps(snap)
    else:
        params.update(override)
    fails(applied, INSERT_RUN, params, code="23514", match="chk_python_block_runs_snapshot_identity")


# ================================================================ 상태 전이·시도·잔여 시간·XP

def test_invalid_status_transitions_rejected(applied):
    match_id, _ = new_run(applied)
    fails(applied, "UPDATE python_block_runs SET run_status = 'DONE', finished_at = NOW() WHERE match_id = %s",
          (match_id,), code="23514", match="chk_python_block_runs_status")
    fails(applied, "UPDATE python_block_runs SET run_status = 'CLEARED', finished_at = NOW(), "
                   "attempts_used = attempts_used + 1 WHERE match_id = %s",
          (match_id,), code="23514", match="chk_python_block_runs_cleared")  # 점수 원천 값 없음
    fails(applied, "UPDATE python_block_runs SET run_status = 'EXPIRED' WHERE match_id = %s",
          (match_id,), code="23514", match="chk_python_block_runs_finished")  # 종료 시각 없음
    fails(applied, "UPDATE python_block_runs SET finished_at = NOW() WHERE match_id = %s",
          (match_id,), code="23514", match="chk_python_block_runs_finished")
    submit_wrong(applied, match_id)
    fails(applied, "UPDATE python_block_runs SET run_status = 'FAILED', finished_at = NOW(), attempts_used = 2 "
                   "WHERE match_id = %s", (match_id,), code="23514", match="chk_python_block_runs_cleared")
    fails(applied, "UPDATE python_block_runs SET run_status = 'ABANDONED', "
                   "finished_at = (SELECT started_at FROM game_matches WHERE match_id = %s) - INTERVAL '1 second' "
                   "WHERE match_id = %s", (match_id, match_id), code="23514", match="must not be before")
    finish(applied, match_id, "EXPIRED")
    fails(applied, "UPDATE python_block_runs SET run_status = 'RUNNING', finished_at = NULL WHERE match_id = %s",
          (match_id,), code="23514", match="finished run is immutable")
    fails(applied, "UPDATE python_block_runs SET run_status = 'ABANDONED' WHERE match_id = %s",
          (match_id,), code="23514", match="finished run is immutable")


def test_attempt_limit_follows_score_policy_v1(applied):
    """점수 정책 v1: max_attempts = 3 고정, RUNNING 중 제출 수 < 3."""
    match_id, member = new_run(applied)
    fails(applied, "UPDATE python_block_runs SET attempts_used = 4 WHERE match_id = %s", (match_id,),
          code="23514", match="increases by one per submission")
    for overrides in ({"max_attempts": 2}, {"max_attempts": 4}, {"max_attempts": 10},
                      {"score_policy_version": 2}):
        other = start_match(applied, new_member(applied))
        host = scalar(applied, "SELECT host_member_id FROM game_matches WHERE match_id = %s", (other,))
        fails(applied, INSERT_RUN, run_params(other, host, problem_id="pb-0002", **overrides), code="23514",
              match="chk_python_block_runs_score_policy")
    submit_wrong(applied, match_id, 2)
    # 세 번째 오답이 RUNNING으로 남을 수 없다(반드시 FAILED로 확정)
    fails(applied, "UPDATE python_block_runs SET attempts_used = 3 WHERE match_id = %s", (match_id,),
          code="23514", match="chk_python_block_runs_attempts")
    finish(applied, match_id, "FAILED")
    assert scalar(applied, "SELECT attempts_used FROM python_block_runs WHERE match_id = %s", (match_id,)) == 3


def test_attempts_cannot_decrease_or_jump(applied):
    match_id, _ = new_run(applied)
    submit_wrong(applied, match_id, 2)
    fails(applied, "UPDATE python_block_runs SET attempts_used = 1 WHERE match_id = %s", (match_id,),
          code="23514", match="attempts_used cannot decrease")
    other, _ = new_run(applied)
    fails(applied, "UPDATE python_block_runs SET attempts_used = 2 WHERE match_id = %s", (other,),
          code="23514", match="increases by one per submission")


@pytest.mark.parametrize("prior, status, assignment, message", [
    (0, "CLEARED", "attempts_used = attempts_used", "must count the final submission"),
    (0, "CLEARED", "attempts_used = attempts_used + 2", "must count the final submission"),
    (1, "FAILED", "attempts_used = 3", "must count the final submission"),
    (1, "FAILED", "attempts_used = 2", "chk_python_block_runs_cleared"),
    (1, "ABANDONED", "attempts_used = 2", "ABANDONED/EXPIRED keep attempts_used"),
    (2, "EXPIRED", "attempts_used = 3", "ABANDONED/EXPIRED keep attempts_used"),
], ids=["clear-without-count", "clear-double-count", "fail-jump", "fail-before-limit", "abandon-counts",
        "expire-counts"])
def test_submission_count_transition_contract(applied, prior, status, assignment, message):
    match_id, _ = new_run(applied)
    submit_wrong(applied, match_id, prior)
    values = {"run_status": f"'{status}'", **FINISH_DEFAULTS[status]}
    values.pop("attempts_used", None)
    extra = ", ".join(f"{key} = {value}" for key, value in values.items())
    fails(applied, f"UPDATE python_block_runs SET {extra}, {assignment} WHERE match_id = %s", (match_id,),
          code="23514", match=message)


@pytest.mark.parametrize("prior, status", [
    (0, "CLEARED"), (2, "CLEARED"), (2, "FAILED"), (0, "ABANDONED"), (1, "EXPIRED"),
])
def test_valid_submission_count_transitions(applied, prior, status):
    match_id, _ = new_run(applied)
    submit_wrong(applied, match_id, prior)
    finish(applied, match_id, status)
    expected = prior + 1 if status in ("CLEARED", "FAILED") else prior
    assert scalar(applied, "SELECT attempts_used FROM python_block_runs WHERE match_id = %s", (match_id,)) == expected


@pytest.mark.parametrize("column, value", [
    ("difficulty", "'HARD'"), ("problem_version", "2"), ("is_ranked", "FALSE"), ("time_limit_ms", "90000"),
    ("deadline_at", "deadline_at + INTERVAL '1 second'"), ("max_attempts", "5"), ("score_policy_version", "2"),
    ("created_at", "created_at - INTERVAL '1 day'"),
], ids=["difficulty", "problem_version", "is_ranked", "time_limit_ms", "deadline_at", "max_attempts",
        "score_policy_version", "created_at"])
def test_issued_fields_immutable_while_running(applied, column, value):
    match_id, _ = new_run(applied)
    fails(applied, f"UPDATE python_block_runs SET {column} = {value} WHERE match_id = %s", (match_id,),
          code="23514", match="issued fields are immutable")


def test_identity_columns_immutable(applied):
    match_id, member = new_run(applied)
    other = new_member(applied)
    query(applied, "INSERT INTO game_match_players (match_id, member_id, cohort_id) VALUES (%s, %s, %s)",
          (match_id, other[0], other[1]))
    fails(applied, "UPDATE python_block_runs SET member_id = %s WHERE match_id = %s", (other[0], match_id),
          code="23514", match="issued fields are immutable")
    second = start_match(applied, new_member(applied))
    fails(applied, "UPDATE python_block_runs SET match_id = %s WHERE match_id = %s", (second, match_id),
          code="23514", match="issued fields are immutable")


def test_finished_run_updates_rejected(applied):
    match_id, _ = new_run(applied)
    submit_wrong(applied, match_id)
    finish(applied, match_id, "CLEARED")
    for assignment in ("attempts_used = 3", "remaining_ms_at_clear = 100", "finished_at = NOW() + INTERVAL '1 hour'",
                       "run_status = 'FAILED'"):
        fails(applied, f"UPDATE python_block_runs SET {assignment} WHERE match_id = %s", (match_id,),
              code="23514", match="finished run is immutable")


def test_remaining_time_must_match_deadline(applied):
    match_id, _ = new_run(applied)
    finish(applied, match_id, "CLEARED")
    row = query(applied, """SELECT remaining_ms_at_clear,
                                   floor(extract(epoch FROM deadline_at - finished_at) * 1000)::int AS expected
                            FROM python_block_runs WHERE match_id = %s""", (match_id,))[0]
    assert row["remaining_ms_at_clear"] == row["expected"] > 0
    for remaining in (f"{REMAINING_SQL} - 1", f"{REMAINING_SQL} + 1"):
        other, _ = new_run(applied)
        fails(applied, f"UPDATE python_block_runs SET run_status = 'CLEARED', finished_at = NOW(), "
                       f"attempts_used = 1, remaining_ms_at_clear = {remaining} WHERE match_id = %s", (other,),
              code="23514", match="chk_python_block_runs_deadline")
    for remaining in ("-1", "60001"):
        other, _ = new_run(applied)
        message = fails(applied, f"UPDATE python_block_runs SET run_status = 'CLEARED', finished_at = NOW(), "
                                 f"attempts_used = 1, remaining_ms_at_clear = {remaining} WHERE match_id = %s",
                        (other,), code="23514")
        assert "chk_python_block_runs_remaining" in message or "chk_python_block_runs_deadline" in message
    other, _ = new_run(applied)
    fails(applied, "UPDATE python_block_runs SET remaining_ms_at_clear = 100 WHERE match_id = %s", (other,),
          code="23514", match="chk_python_block_runs_cleared")


@pytest.mark.parametrize("status, prior, finished_at", [
    ("CLEARED", 0, "deadline_at"),
    ("CLEARED", 0, "deadline_at + INTERVAL '1 second'"),
    ("FAILED", 2, "deadline_at"),
    ("ABANDONED", 0, "deadline_at"),
    ("EXPIRED", 0, "NOW()"),
    ("EXPIRED", 0, "deadline_at - INTERVAL '1 millisecond'"),
], ids=["clear-at-deadline", "clear-after-deadline", "fail-at-deadline", "abandon-after-deadline",
        "expire-before-deadline", "expire-1ms-early"])
def test_deadline_decides_terminal_status(applied, status, prior, finished_at):
    """마감 시각과 같거나 지난 뒤에는 CLEARED·FAILED·ABANDONED로 확정할 수 없고, EXPIRED는 마감 이후에만 가능."""
    match_id, _ = new_run(applied)
    submit_wrong(applied, match_id, prior)
    values = {"run_status": f"'{status}'", **FINISH_DEFAULTS[status], "finished_at": finished_at}
    if status == "CLEARED":
        values["remaining_ms_at_clear"] = "0"
    assignments = ", ".join(f"{key} = {value}" for key, value in values.items())
    fails(applied, f"UPDATE python_block_runs SET {assignments} WHERE match_id = %s", (match_id,),
          code="23514", match="chk_python_block_runs_deadline")


def test_xp_cannot_change_while_running(applied):
    match_id, _ = new_run(applied)
    for status in ("INELIGIBLE", "AWARDED"):
        fails(applied, "UPDATE python_block_runs SET xp_status = %s, xp_awarded = %s WHERE match_id = %s",
              (status, 10 if status == "AWARDED" else 0, match_id), code="23514", match="only after the run ends")


@pytest.mark.parametrize("status, amount, ok", [
    ("AWARDED", 20, True), ("AWARDED", 5, True),  # 일일 한도 부분 지급 포함
    ("AWARDED", 0, False), ("DAILY_LIMIT", 0, True), ("ALREADY", 0, True), ("UNAVAILABLE", 0, True),
    ("DAILY_LIMIT", 5, False), ("ALREADY", 20, False), ("UNAVAILABLE", 1, False), ("INELIGIBLE", 0, False),
    ("PENDING", 5, False), ("SKIPPED", 0, False), ("DONE", 0, False),
], ids=lambda value: str(value))
def test_xp_status_for_ranked_clear(applied, status, amount, ok):
    match_id, _ = new_run(applied, problem_id="pb-0011")
    finish(applied, match_id, "CLEARED")
    if ok:
        set_xp(applied, match_id, status, amount)
    else:
        fails(applied, "UPDATE python_block_runs SET xp_status = %s, xp_awarded = %s WHERE match_id = %s",
              (status, amount, match_id), code="23514", match="chk_python_block_runs_xp")


@pytest.mark.parametrize("is_ranked, status, prior", [
    (False, "CLEARED", 0), (True, "FAILED", 2), (True, "ABANDONED", 0), (True, "EXPIRED", 0),
], ids=["practice-clear", "ranked-failed", "ranked-abandoned", "ranked-expired"])
def test_xp_only_for_ranked_clear(applied, is_ranked, status, prior):
    match_id, _ = new_run(applied, is_ranked=is_ranked)
    submit_wrong(applied, match_id, prior)
    finish(applied, match_id, status)
    for xp_status, amount in (("AWARDED", 10), ("DAILY_LIMIT", 0), ("ALREADY", 0), ("UNAVAILABLE", 0)):
        fails(applied, "UPDATE python_block_runs SET xp_status = %s, xp_awarded = %s WHERE match_id = %s",
              (xp_status, amount, match_id), code="23514", match="chk_python_block_runs_xp")
    fails(applied, "UPDATE python_block_runs SET xp_status = 'INELIGIBLE', xp_awarded = 5 WHERE match_id = %s",
          (match_id,), code="23514", match="chk_python_block_runs_xp")
    set_xp(applied, match_id, "INELIGIBLE")


@pytest.mark.parametrize("first", ["AWARDED", "INELIGIBLE", "DAILY_LIMIT", "ALREADY", "UNAVAILABLE"])
def test_xp_status_is_final_once(applied, first):
    ranked = first != "INELIGIBLE"
    match_id, _ = new_run(applied, is_ranked=ranked)
    finish(applied, match_id, "CLEARED")
    set_xp(applied, match_id, first, 10 if first == "AWARDED" else 0)
    for status, amount in (("PENDING", 0), ("AWARDED", 20), ("DAILY_LIMIT", 0), ("INELIGIBLE", 0)):
        if (status, amount) == (first, 10 if first == "AWARDED" else 0):
            continue
        fails(applied, "UPDATE python_block_runs SET xp_status = %s, xp_awarded = %s WHERE match_id = %s",
              (status, amount, match_id), code="23514", match="XP result is already final")


def test_xp_cannot_be_finalized_in_same_update_as_finish(applied):
    match_id, _ = new_run(applied)
    fails(applied, "UPDATE python_block_runs SET run_status = 'CLEARED', finished_at = NOW(), attempts_used = 1, "
                   f"remaining_ms_at_clear = {REMAINING_SQL}, xp_status = 'AWARDED', xp_awarded = 10 "
                   "WHERE match_id = %s", (match_id,), code="23514", match="only after the run ends")


def test_score_source_values_reproduce_game_match_players_score(applied):
    """점수는 game_match_players에만 저장하고, runs의 원천 값으로 같은 점수를 다시 계산할 수 있다."""
    match_id, member = new_run(applied, problem_id="pb-0011")
    submit_wrong(applied, match_id)
    # 마감 60초 전에 정답: 잔여 60000ms (NORMAL 제한 120000ms)
    finish(applied, match_id, "CLEARED", finished_at="deadline_at - INTERVAL '60 seconds'",
           remaining_ms_at_clear="60000")
    row = query(applied, "SELECT time_limit_ms, attempts_used, remaining_ms_at_clear FROM python_block_runs "
                         "WHERE match_id = %s", (match_id,))[0]
    score = scoring.clear_score(remaining_ms=row["remaining_ms_at_clear"], time_limit_ms=row["time_limit_ms"],
                                previous_wrong=row["attempts_used"] - 1)
    query(applied, """UPDATE game_match_players SET score = %s, duration_ms = 60000, is_valid = TRUE,
                             finalized_at = NOW(), player_status = 'FINISHED' WHERE match_id = %s""",
          (score, match_id))
    query(applied, "UPDATE game_matches SET status = 'FINISHED', finished_at = NOW() WHERE match_id = %s", (match_id,))
    assert scalar(applied, "SELECT score FROM game_match_players WHERE match_id = %s", (match_id,)) == score == 115


# ================================================================ 동시성

@pytest.mark.parametrize("kind", ["running", "ranked"])
def test_concurrent_inserts_respect_partial_unique(applied, kind):
    member = new_member(applied)
    first = start_match(applied, member)
    second = start_match(applied, member)
    problem_two = "pb-0001" if kind == "ranked" else "pb-0002"
    connection_a = psycopg2.connect(applied)
    connection_b = psycopg2.connect(applied)
    outcome: dict = {}
    try:
        with connection_a.cursor() as cursor_a:
            cursor_a.execute(INSERT_RUN, run_params(first, member[0]))
            if kind == "ranked":
                cursor_a.execute("UPDATE python_block_runs SET run_status = 'ABANDONED', finished_at = NOW() "
                                 "WHERE match_id = %s", (first,))

            def other():
                try:
                    with connection_b.cursor() as cursor_b:
                        cursor_b.execute(INSERT_RUN, run_params(second, member[0], problem_id=problem_two))
                    connection_b.commit()
                    outcome["result"] = "inserted"
                except psycopg2.Error as exc:
                    connection_b.rollback()
                    outcome["result"] = exc.pgcode
                    outcome["message"] = str(exc)

            worker = threading.Thread(target=other)
            worker.start()
            worker.join(timeout=1.5)
            assert worker.is_alive()  # 첫 트랜잭션 확정 전까지 대기
            connection_a.commit()
            worker.join(timeout=10)
    finally:
        connection_a.close()
        connection_b.close()
    assert outcome["result"] == "23505"
    expected_index = "uq_python_block_runs_one_ranked" if kind == "ranked" else "uq_python_block_runs_one_running"
    assert expected_index in outcome["message"]
    assert scalar(applied, "SELECT COUNT(*) FROM python_block_runs WHERE member_id = %s", (member[0],)) == 1


# ================================================================ 롤백 차단·의존 객체

def test_rollback_blocked_by_run_history(applied):
    new_run(applied)
    before = owned_state(applied)
    script_fails(applied, ROLLBACK, "082 rollback blocked: python_block_runs has 1 rows")
    assert owned_state(applied) == before


def test_rollback_blocked_by_common_match_history(applied):
    start_match(applied, new_member(applied))  # 실행 행 없는 경기도 이 게임의 공용 이력
    before = owned_state(applied)
    script_fails(applied, ROLLBACK, "082 rollback blocked: python-block game has 1 match/question/event rows")
    assert owned_state(applied) == before


def insert_xp_history(url: str, member_id: int, activity: str, event_key: str, source_type: str | None) -> None:
    query(url, """INSERT INTO member_xp_history (member_id, activity_type, source_type, source_id, event_key,
                                                xp_change, activity_date)
                  VALUES (%s, %s, %s, 1, %s, 10, CURRENT_DATE)""", (member_id, activity, source_type, event_key))


@pytest.mark.parametrize("activity, event_key, source_type", [
    ("PYTHON_BLOCK_EASY", "PYTHON_BLOCK:PROBLEM:pb-0001", "GAME_MATCH"),  # 확정 계약
    ("PYTHON_BLOCK_HARD", "other:1", None),
    ("OTHER", "PYTHON_BLOCK:PROBLEM:pb-0001", None),
    ("OTHER", "python_block:problem:pb-0001", None),
    ("OTHER", "PYTHON_BLOCK:1", None),  # 이전 형식
    ("OTHER", "python-block:42", None),  # 이전 제안 형식
    ("OTHER", "other:2", "PYTHON_BLOCK"),
], ids=["contract", "activity-only", "event-key-only", "event-key-lowercase", "legacy-match-key",
        "legacy-slug-key", "source-type-only"])
def test_rollback_blocked_by_xp_history(applied, activity, event_key, source_type):
    member = new_member(applied)
    insert_xp_history(applied, member[0], activity, event_key, source_type)
    before = owned_state(applied)
    script_fails(applied, ROLLBACK, "082 rollback blocked: 1 Code Shuffle XP history rows exist")
    assert owned_state(applied) == before
    assert scalar(applied, "SELECT COUNT(*) FROM member_xp_history WHERE member_id = %s", (member[0],)) == 1


@pytest.mark.parametrize("dependent, check, message", [
    ("CREATE VIEW v_python_block_audit AS SELECT match_id FROM python_block_runs",
     "SELECT to_regclass('public.v_python_block_audit')::TEXT", "unexpected objects depend on python_block_runs"),
    ("CREATE TABLE python_block_notes (match_id BIGINT REFERENCES python_block_runs(match_id))",
     "SELECT to_regclass('public.python_block_notes')::TEXT", "unexpected objects depend on python_block_runs"),
    ("CREATE TABLE python_block_other (id INT); CREATE TRIGGER trg_other BEFORE INSERT ON python_block_other "
     "FOR EACH ROW EXECUTE FUNCTION fn_python_block_runs_guard_082()",
     "SELECT to_regclass('public.python_block_other')::TEXT", "depend on fn_python_block_runs_guard_082"),
], ids=["view", "foreign-key", "function-trigger"])
def test_rollback_preserves_unexpected_dependents(applied, dependent, check, message):
    query(applied, dependent)
    before = owned_state(applied)
    script_fails(applied, ROLLBACK, message)
    assert owned_state(applied) == before
    assert scalar(applied, check) is not None


def test_rollback_not_blocked_by_other_games_xp_history(applied):
    member = new_member(applied)
    insert_xp_history(applied, member[0], "LINUX_QUEST_EASY", "LINUX_QUEST:STAGE:easy-01", "LINUX_QUEST")
    insert_xp_history(applied, member[0], "QUIZ_COMPLETE", "quiz:python-blocks:1", "QUIZ")
    run_script(applied, ROLLBACK)
    assert_not_applied(applied)
    assert scalar(applied, "SELECT COUNT(*) FROM member_xp_history WHERE member_id = %s", (member[0],)) == 2


@pytest.mark.parametrize("change, message, survivor", [
    ("CREATE INDEX idx_python_block_runs_extra ON python_block_runs (problem_id)",
     "python_block_runs indexes", "SELECT to_regclass('public.idx_python_block_runs_extra')::TEXT"),
    ("CREATE UNIQUE INDEX uq_python_block_runs_hash ON python_block_runs (problem_hash, match_id)",
     "python_block_runs indexes", "SELECT to_regclass('public.uq_python_block_runs_hash')::TEXT"),
    ("ALTER TABLE python_block_runs ADD CONSTRAINT chk_python_block_runs_extra CHECK (problem_version < 100)",
     "python_block_runs constraints",
     "SELECT conname FROM pg_constraint WHERE conname = 'chk_python_block_runs_extra'"),
    ("ALTER TABLE python_block_runs ADD COLUMN audit_note TEXT DEFAULT 'kept'", "python_block_runs columns",
     "SELECT attname FROM pg_attribute WHERE attrelid = 'public.python_block_runs'::regclass "
     "AND attname = 'audit_note'"),
    ("ALTER TABLE python_block_runs ALTER COLUMN xp_awarded SET DEFAULT 1", "python_block_runs columns", None),
    ("ALTER TABLE python_block_runs DROP CONSTRAINT chk_python_block_runs_xp; "
     "ALTER TABLE python_block_runs ADD CONSTRAINT chk_python_block_runs_xp CHECK (xp_awarded >= 0)",
     "python_block_runs constraints", None),
    ("ALTER TABLE python_block_runs DROP CONSTRAINT chk_python_block_runs_deadline; "
     "ALTER TABLE python_block_runs ADD CONSTRAINT chk_python_block_runs_deadline CHECK (finished_at IS NULL) "
     "NOT VALID", "python_block_runs constraints", None),
    ("ALTER TABLE python_block_runs DISABLE TRIGGER trg_python_block_runs_guard_082",
     "python_block_runs triggers", None),
    ("CREATE FUNCTION fn_other_audit() RETURNS trigger LANGUAGE plpgsql AS $$BEGIN RETURN NEW; END;$$; "
     "CREATE TRIGGER trg_other_audit BEFORE UPDATE ON python_block_runs FOR EACH ROW "
     "EXECUTE FUNCTION fn_other_audit()",
     "python_block_runs triggers", "SELECT tgname FROM pg_trigger WHERE tgname = 'trg_other_audit'"),
    ("CREATE OR REPLACE FUNCTION fn_python_block_runs_guard_082() RETURNS trigger LANGUAGE plpgsql "
     "SET search_path = pg_catalog, pg_temp AS $$BEGIN RETURN NEW; END;$$",
     "fn_python_block_runs_guard_082", None),
    ("ALTER FUNCTION fn_python_block_runs_guard_082() SECURITY DEFINER",
     "fn_python_block_runs_guard_082", None),
    ("ALTER TABLE python_block_runs ENABLE ROW LEVEL SECURITY", "python_block_runs table kind/persistence", None),
], ids=["extra-index", "extra-unique-index", "extra-check", "extra-column-default", "changed-default",
        "changed-check", "check-not-valid", "trigger-disabled", "extra-trigger", "function-body",
        "function-security-definer", "row-level-security"])
def test_rollback_blocked_when_definitions_differ(applied, change, message, survivor):
    """082 최초 적용 정의와 다르면 DROP TABLE로 함께 지워질 수 있는 객체를 보호하기 위해 중단한다."""
    query(applied, change)
    before = owned_state(applied)
    script_fails(applied, ROLLBACK, f"082 rollback blocked: definition mismatch: {message}")
    assert owned_state(applied) == before
    if survivor is not None:
        assert query(applied, survivor)


def test_rollback_and_migration_share_identical_expected_definitions():
    """롤백의 기대 정의·함수 본문은 082와 글자 그대로 같아야 한다."""
    import re

    def blocks(text):
        found = {name: re.search(rf"{name} CONSTANT TEXT := (\$(?:exp|fn)\$.*?\$(?:exp|fn)\$);", text, re.S)
                 for name in ("c_function_src", "c_expected_columns", "c_expected_constraints",
                              "c_expected_indexes", "c_expected_triggers", "c_table_comment",
                              "c_function_comment")}
        return {name: match.group(1) for name, match in found.items() if match}

    forward = blocks(FORWARD.read_text(encoding="utf-8"))
    backward = blocks(ROLLBACK.read_text(encoding="utf-8"))
    assert set(forward) == {"c_function_src", "c_expected_columns", "c_expected_constraints",
                            "c_expected_indexes", "c_expected_triggers"}
    assert forward == {name: backward.get(name) for name in forward}
    for name in ("c_table_comment", "c_function_comment"):
        pattern = rf"{name} CONSTANT TEXT :=\s*'([^']*)';"
        assert re.search(pattern, FORWARD.read_text(encoding="utf-8")).group(1) \
            == re.search(pattern, ROLLBACK.read_text(encoding="utf-8")).group(1)


def test_rollback_waits_for_in_flight_match_insert_and_removes_nothing(applied):
    """확인~삭제 사이 경쟁: 진행 중인 경기 INSERT가 게임 행을 잡고 있으면 롤백은 잠금 시간 초과로 전체 취소된다."""
    member = new_member(applied)
    writer = psycopg2.connect(applied)
    try:
        with writer.cursor() as cursor:
            cursor.execute("""INSERT INTO game_matches (game_id, game_mode, host_member_id, status, max_players,
                                                        started_at)
                              VALUES ((SELECT game_id FROM games WHERE slug = 'python-block'), 'SOLO', %s,
                                      'RUNNING', 1, NOW())""", (member[0],))
        before = owned_state(applied)
        script_fails(applied, ROLLBACK, "lock timeout", code="55P03")
        assert owned_state(applied) == before
        writer.commit()
    finally:
        writer.close()
    script_fails(applied, ROLLBACK, "python-block game has 1 match/question/event rows")


def test_rollback_blocks_new_match_until_it_finishes(applied):
    """롤백이 게임 행을 잠근 동안 시작된 경기 INSERT는 대기했다가, 게임 행이 지워지면 FK 오류로 실패한다."""
    member = new_member(applied)
    holder = psycopg2.connect(applied)
    outcome: dict = {}
    try:
        with holder.cursor() as cursor:  # 롤백과 같은 첫 잠금(게임 행 FOR UPDATE)을 먼저 잡는다
            cursor.execute("SELECT game_id FROM games WHERE slug = 'python-block' FOR UPDATE")

        def start():
            try:
                start_match(applied, member)
                outcome["result"] = "inserted"
            except psycopg2.Error as exc:
                outcome["result"] = exc.pgcode

        worker = threading.Thread(target=start)
        worker.start()
        worker.join(timeout=1.5)
        assert worker.is_alive()  # 경기 INSERT는 게임 행 잠금 때문에 대기
        with holder.cursor() as cursor:
            cursor.execute("DELETE FROM xp_award_policies WHERE activity_type LIKE 'PYTHON\\_BLOCK\\_%%'")
            cursor.execute("DELETE FROM xp_limit_policies WHERE limit_key = 'PYTHON_BLOCK_DAILY_XP'")
            cursor.execute("DROP TABLE python_block_runs")
            cursor.execute("DROP FUNCTION fn_python_block_runs_guard_082()")
            cursor.execute("DELETE FROM games WHERE slug = 'python-block'")
        holder.commit()
        worker.join(timeout=10)
    finally:
        holder.close()
    assert outcome["result"] in ("23503", "23502")  # 게임 행이 사라져 경기 생성 실패
    assert scalar(applied, "SELECT COUNT(*) FROM game_matches WHERE host_member_id = %s", (member[0],)) == 0


@pytest.mark.parametrize("change", [
    "COMMENT ON TABLE python_block_runs IS 'someone else'",
    "UPDATE games SET rules = '{}'::jsonb WHERE slug = 'python-block'",
], ids=["table-marker", "game-marker"])
def test_rollback_aborts_when_ownership_unclear(applied, change):
    query(applied, change)
    script_fails(applied, ROLLBACK, "ownership marker missing")
    assert to_regclass(applied) == "python_block_runs"


def test_rollback_aborts_on_incomplete_state(applied):
    query(applied, "DELETE FROM xp_limit_policies WHERE limit_key = 'PYTHON_BLOCK_DAILY_XP'")
    script_fails(applied, ROLLBACK, "082 rollback: incomplete state")
    assert to_regclass(applied) == "python_block_runs"


# ================================================================ 잠금 시간 초과·DDL 오류 원자성

def test_lock_timeout_leaves_no_partial_change(full_url):
    holder = psycopg2.connect(full_url)
    try:
        with holder.cursor() as cursor:
            cursor.execute("LOCK TABLE game_match_players IN ACCESS EXCLUSIVE MODE")
        message = script_fails(full_url, FORWARD, "lock timeout", code="55P03")
        assert "canceling statement due to lock timeout" in message
    finally:
        holder.rollback()
        holder.close()
    assert_not_applied(full_url)


def test_ddl_error_rolls_back_everything(full_url):
    # 082가 만들 인덱스 이름을 다른 테이블이 이미 쓰고 있으면 CREATE INDEX가 실패한다
    query(full_url, "CREATE TABLE scratch_other (member_id BIGINT); "
                    "CREATE INDEX uq_python_block_runs_one_running ON scratch_other (member_id)")
    script_fails(full_url, FORWARD, "already exists", code="42P07")
    assert_not_applied(full_url)


# ================================================================ 080/081 호환·최소 전제 호환

def test_compatible_with_080_and_081(applied):
    assert game_table_count(applied) == 7
    triggers = {row["tgname"] for row in query(applied, "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")}
    assert {"trg_validate_coding_battle_match_271", "trg_validate_coding_battle_attempt_271",
            "trg_python_block_runs_guard_082"} <= triggers
    match_id, _ = new_run(applied)
    assert query(applied, "SELECT question_id, rules_snapshot FROM game_matches WHERE match_id = %s",
                 (match_id,)) == [{"question_id": None, "rules_snapshot": None}]
    run_script(applied, LINUX_QUEST)  # 081 재실행도 영향 없음
    assert scalar(applied, "SELECT COUNT(*) FROM python_block_runs") == 1
    assert scalar(applied, "SELECT status FROM games WHERE slug = 'linux-quest'") == "PUBLISHED"


def test_compatible_with_minimal_prerequisites_without_080_081(min_url):
    assert to_regclass(min_url) is None
    assert scalar(min_url, "SELECT to_regclass('public.linux_quest_runs')::TEXT") is None
    assert scalar(min_url, "SELECT COUNT(*) FROM information_schema.columns WHERE table_name = 'game_matches' "
                           "AND column_name = 'question_id'") == 0
    before_count = game_table_count(min_url)
    assert any("first apply completed" in n for n in run_script(min_url, FORWARD))
    assert any("verifying definitions only" in n for n in run_script(min_url, FORWARD))
    match_id, member = new_run(min_url)
    finish(min_url, match_id, "CLEARED")
    fails(min_url, INSERT_RUN, run_params(start_match(min_url, member), member[0]), code="23505",
          match="uq_python_block_runs_one_ranked")
    assert game_table_count(min_url) == before_count == 7
    query(min_url, "DELETE FROM game_matches WHERE game_id = (SELECT game_id FROM games WHERE slug = 'python-block')")
    run_script(min_url, ROLLBACK)
    assert_not_applied(min_url)
    run_script(min_url, FORWARD)


def test_game_table_count_unchanged(full_url):
    assert game_table_count(full_url) == 7
    run_script(full_url, FORWARD)
    assert game_table_count(full_url) == 7
    run_script(full_url, ROLLBACK)
    assert game_table_count(full_url) == 7
