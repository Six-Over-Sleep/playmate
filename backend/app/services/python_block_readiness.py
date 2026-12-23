"""Code Shuffle(python-block) 실행 시점 준비 상태 확인.

기동 시 strict 검사(core/schema_check.py)는 변경하지 않는다. 082가 적용되지 않은 DB에서도 앱은 정상 기동하고,
이 모듈이 API 호출 시점에 카탈로그(pg_catalog)·정책 행만 SELECT로 읽어 사용 가능 여부와 사유를 알려 준다.
DDL·쓰기 권한이 필요 없다. DB 연결 실패는 준비 안 됨으로 바꾸지 않고 그대로 전파한다(503).

구분
- 핵심(core): 테이블·필수 컬럼·전용 트리거·request_id UNIQUE·게임 행. 없으면 모든 경기 API가 503.
- 시작 가능: 핵심 + 문제 은행 정상(난이도별 활성 문제 존재) + games.status = 'PUBLISHED'.
  DRAFT/ARCHIVED·문제 은행 오류는 새 경기만 막고 기존 경기 조회·제출·포기는 허용(스냅샷으로 진행).
- XP: XP 원장·레벨·정책의 테이블·컬럼·조회 권한·정책 행. 없으면 게임은 진행하고 공식 클리어 XP만 UNAVAILABLE로 확정한다.
  예상 가능한 스키마·권한 오류(XP_ISOLATED_ERRORS)만 격리한다. 연결 종료·교착·시간 초과·버그는 그대로 전파한다.
  evaluate는 autocommit 읽기 커서를 쓰므로 실패한 SELECT가 트랜잭션을 오류 상태로 남기지 않는다(SAVEPOINT 불필요).

결과는 프로세스별로 CACHE_TTL 초 동안 재사용한다(요청마다 카탈로그 조회 방지).
게임 상태(PUBLISHED 여부)는 시작 트랜잭션 안에서 다시 확인하므로 캐시가 오래돼도 공개 전 경기가 시작되지 않는다.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field

import psycopg2.errors as pg_errors

from app.core.db_connect import db_cursor
from app.python_block.bank import DIFFICULTIES, ProblemBankError, get_bank

logger = logging.getLogger(__name__)

CACHE_TTL = 30.0
GAME_SLUG = "python-block"
AWARD_KEYS = {"EASY": "PYTHON_BLOCK_EASY", "NORMAL": "PYTHON_BLOCK_NORMAL", "HARD": "PYTHON_BLOCK_HARD"}
DAILY_LIMIT_KEY = "PYTHON_BLOCK_DAILY_XP"

CORE_TABLES = ("games", "game_matches", "game_match_players", "game_attempts", "members", "member_enrollments",
               "cohorts", "python_block_runs")
XP_TABLES = ("member_xp_history", "member_levels", "level_policies", "xp_award_policies", "xp_limit_policies")
XP_COLUMNS = {
    "member_xp_history": ("member_id", "activity_type", "source_type", "source_id", "event_key", "xp_change",
                          "activity_date"),
    "member_levels": ("member_id", "level", "total_xp", "updated_at"),
    "level_policies": ("level_type", "level", "min_xp"),
    "xp_award_policies": ("activity_type", "xp_amount"),
    "xp_limit_policies": ("limit_key", "limit_value"),
}
# XP 확인에서만 격리하는 오류와 사유(그 밖의 오류는 전파)
XP_ISOLATED_ERRORS = {
    pg_errors.UndefinedTable: "XP_SCHEMA_MISSING",
    pg_errors.UndefinedColumn: "XP_SCHEMA_MISSING",
    pg_errors.InsufficientPrivilege: "XP_PERMISSION_DENIED",
}
RUN_COLUMNS = ("match_id", "member_id", "difficulty", "problem_id", "problem_version", "problem_hash", "is_ranked",
               "run_status", "time_limit_ms", "deadline_at", "max_attempts", "attempts_used", "remaining_ms_at_clear",
               "score_policy_version", "xp_status", "xp_awarded", "snapshot", "created_at", "finished_at")
PLAYER_COLUMNS = ("score", "duration_ms", "is_valid", "finalized_at", "player_status", "cohort_id")
ATTEMPT_COLUMNS = ("match_id", "member_id", "question_id", "attempt_no", "request_id", "submission", "is_correct",
                   "points_awarded", "elapsed_ms", "submitted_at")
TRIGGER_NAME = "trg_python_block_runs_guard_082"

REASON_MESSAGES = {
    "SCHEMA_MISSING": "게임 데이터 구조가 준비되지 않았습니다.",
    "GAME_MISSING": "게임이 등록되지 않았습니다.",
    "GAME_NOT_PUBLISHED": "게임이 아직 공개되지 않았습니다.",
    "BANK_INVALID": "문제 데이터를 불러오지 못했습니다.",
    "NO_PROBLEMS": "출제할 수 있는 문제가 없습니다.",
    "XP_SCHEMA_MISSING": "XP 데이터 구조가 준비되지 않았습니다.",
    "XP_PERMISSION_DENIED": "XP 데이터에 접근할 수 없습니다.",
    "XP_POLICY_MISSING": "XP 정책이 준비되지 않았습니다.",
}


@dataclass(frozen=True)
class Readiness:
    core_ready: bool
    core_reason: str | None
    can_start: bool
    start_reason: str | None
    game_status: str | None
    xp_ready: bool
    xp_reason: str | None
    xp_amounts: dict = field(default_factory=dict)
    daily_xp_limit: int | None = None
    problem_counts: dict = field(default_factory=dict)
    missing: tuple = ()


def _missing_tables(cursor, tables) -> list[str]:
    cursor.execute(
        "SELECT t FROM unnest(%s::text[]) AS t WHERE to_regclass('public.' || t) IS NULL ORDER BY t",
        (list(tables),),
    )
    return [row["t"] for row in cursor.fetchall()]


def _missing_columns(cursor, table: str, columns) -> list[str]:
    cursor.execute(
        """
        SELECT c FROM unnest(%s::text[]) AS c
        WHERE NOT EXISTS (
            SELECT 1 FROM pg_catalog.pg_attribute AS a
            WHERE a.attrelid = to_regclass('public.' || %s) AND a.attname = c AND a.attnum > 0 AND NOT a.attisdropped)
        ORDER BY c
        """,
        (list(columns), table),
    )
    return [f"{table}.{row['c']}" for row in cursor.fetchall()]


def _has_unique(cursor, table: str, columns) -> bool:
    """조건 없는 UNIQUE 인덱스가 정확히 그 컬럼 순서로 있는지(ON CONFLICT 대상)."""
    cursor.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM pg_catalog.pg_index AS i
            WHERE i.indrelid = to_regclass('public.' || %s) AND i.indisunique AND i.indisvalid AND i.indpred IS NULL
              AND (SELECT array_agg(a.attname::text ORDER BY k.ord)
                   FROM unnest(i.indkey::int2[]) WITH ORDINALITY AS k(attnum, ord)
                   JOIN pg_catalog.pg_attribute AS a ON a.attrelid = i.indrelid AND a.attnum = k.attnum)
                  = %s::text[]
        ) AS ok
        """,
        (table, list(columns)),
    )
    return bool(cursor.fetchone()["ok"])


def _has_trigger(cursor) -> bool:
    cursor.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM pg_catalog.pg_trigger
            WHERE tgrelid = to_regclass('public.python_block_runs') AND tgname = %s AND tgenabled IN ('O', 'A')
        ) AS ok
        """,
        (TRIGGER_NAME,),
    )
    return bool(cursor.fetchone()["ok"])


def _core(cursor) -> tuple[str | None, list[str], str | None]:
    missing = _missing_tables(cursor, CORE_TABLES)
    if missing:
        return "SCHEMA_MISSING", missing, None
    missing = (_missing_columns(cursor, "python_block_runs", RUN_COLUMNS)
               + _missing_columns(cursor, "game_match_players", PLAYER_COLUMNS)
               + _missing_columns(cursor, "game_attempts", ATTEMPT_COLUMNS))
    if not _has_trigger(cursor):
        missing.append(f"trigger {TRIGGER_NAME}")
    if not _has_unique(cursor, "game_attempts", ("member_id", "request_id")):
        missing.append("game_attempts UNIQUE(member_id, request_id)")
    if missing:
        return "SCHEMA_MISSING", missing, None
    cursor.execute("SELECT status FROM public.games WHERE slug = %s", (GAME_SLUG,))
    row = cursor.fetchone()
    if row is None:
        return "GAME_MISSING", [], None
    return None, [], row["status"]


def _xp(cursor) -> tuple[str | None, dict, int | None]:
    """XP 준비 상태. 예상 가능한 스키마·권한 오류만 사유로 바꾸고 나머지는 전파한다."""
    try:
        return _read_xp(cursor)
    except tuple(XP_ISOLATED_ERRORS) as exc:
        logger.warning("python-block XP 준비 안 됨: %s", type(exc).__name__)
        return XP_ISOLATED_ERRORS[type(exc)], {}, None


def _read_xp(cursor) -> tuple[str | None, dict, int | None]:
    if (_missing_tables(cursor, XP_TABLES)
            or any(_missing_columns(cursor, table, columns) for table, columns in XP_COLUMNS.items())
            or not _has_unique(cursor, "member_xp_history", ("member_id", "event_key"))):
        return "XP_SCHEMA_MISSING", {}, None
    # 행을 읽지 않는 조회 권한 확인
    cursor.execute("SELECT 1 FROM public.member_xp_history, public.member_levels, public.level_policies LIMIT 0")
    cursor.execute(
        "SELECT activity_type, xp_amount FROM public.xp_award_policies WHERE activity_type = ANY(%s)",
        (list(AWARD_KEYS.values()),),
    )
    found = {row["activity_type"]: row["xp_amount"] for row in cursor.fetchall()}
    amounts = {difficulty: found.get(key) for difficulty, key in AWARD_KEYS.items()}
    cursor.execute("SELECT limit_value FROM public.xp_limit_policies WHERE limit_key = %s", (DAILY_LIMIT_KEY,))
    row = cursor.fetchone()
    limit = row["limit_value"] if row else None
    if None in amounts.values() or limit is None:
        return "XP_POLICY_MISSING", amounts, limit
    return None, amounts, limit


def _bank_state() -> tuple[str | None, dict]:
    try:
        counts = get_bank().counts()
    except ProblemBankError:
        return "BANK_INVALID", {}
    if not all(counts.get(difficulty) for difficulty in DIFFICULTIES):
        return "NO_PROBLEMS", counts
    return None, counts


def evaluate() -> Readiness:
    """캐시 없이 지금 상태를 계산한다. 읽기 전용 커서(SELECT만)."""
    with db_cursor(read_only=True) as cursor:
        core_reason, missing, game_status = _core(cursor)
        xp_reason, amounts, limit = _xp(cursor)
    bank_reason, counts = _bank_state()
    # 문제 은행 오류는 새 출제만 막는다. 진행 중·종료 경기는 저장된 스냅샷만으로 계속할 수 있다.
    if core_reason is not None:
        start_reason = core_reason
    elif bank_reason is not None:
        start_reason = bank_reason
    elif game_status != "PUBLISHED":
        start_reason = "GAME_NOT_PUBLISHED"
    else:
        start_reason = None
    return Readiness(
        core_ready=core_reason is None, core_reason=core_reason,
        can_start=start_reason is None, start_reason=start_reason, game_status=game_status,
        xp_ready=xp_reason is None, xp_reason=xp_reason, xp_amounts=amounts, daily_xp_limit=limit,
        problem_counts=counts, missing=tuple(missing),
    )


class _Cache:
    def __init__(self):
        self._lock = threading.Lock()
        self._value: Readiness | None = None
        self._at = 0.0

    def get(self) -> Readiness:
        now = time.monotonic()
        with self._lock:
            if self._value is not None and now - self._at < CACHE_TTL:
                return self._value
        value = evaluate()  # DB 오류는 캐시하지 않고 전파
        with self._lock:
            self._value, self._at = value, time.monotonic()
        return value

    def clear(self) -> None:
        with self._lock:
            self._value = None


CACHE = _Cache()


def current() -> Readiness:
    return CACHE.get()


def clear_cache() -> None:
    CACHE.clear()
