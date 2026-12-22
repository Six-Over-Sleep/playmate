"""Code Shuffle(python-block) XP 확정.

계약(082 헤더와 동일)
- 대상: 공식 도전(is_ranked) CLEARED 경기만. 그 외 종료 경기는 INELIGIBLE.
- 지급량: xp_award_policies PYTHON_BLOCK_EASY / NORMAL / HARD, 하루 상한: xp_limit_policies PYTHON_BLOCK_DAILY_XP.
  값은 매번 같은 트랜잭션에서 정책 표로 읽는다(코드에 지급량을 두지 않는다).
- 원장: member_xp_history
    event_key     = PYTHON_BLOCK:PROBLEM:{problem_id}   (문제 버전과 무관하게 문제당 1회)
    activity_type = PYTHON_BLOCK_{EASY|NORMAL|HARD}
    source_type   = PYTHON_BLOCK, source_id = match_id
    activity_date = 경기 확정 시각(DB 시각)의 Asia/Seoul 날짜
- 하루 상한은 같은 KST 날짜의 PYTHON_BLOCK_% 원장 합계 기준. 남은 한도만큼 부분 지급(AWARDED), 0이면 DAILY_LIMIT.
- 같은 event_key가 이미 있으면 ALREADY(UNIQUE(member_id, event_key) + ON CONFLICT DO NOTHING으로 경쟁도 차단).

트랜잭션 규칙
- 호출자는 같은 트랜잭션에서 경기 종료 UPDATE를 끝내고 경기 행을 잠근 상태여야 한다.
- 원장 INSERT·레벨 UPDATE는 SAVEPOINT 안에서 실행한다. 아래 '복구 가능한 오류'만 SAVEPOINT로 되돌리고
  UNAVAILABLE로 확정한다(게임 결과는 유지). 그 밖의 오류(연결 종료·교착·직렬화 실패·잠금/문장 시간 초과·
  알 수 없는 오류)는 전파해 트랜잭션 전체를 롤백한다.
- XP 상태 UPDATE(python_block_runs.xp_status/xp_awarded)는 SAVEPOINT 밖에서 한 번만 실행한다.
- 잠금 순서: python_block_runs(호출자) → member_levels FOR UPDATE → member_xp_history INSERT.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import psycopg2.errors as pg_errors
from fastapi import HTTPException

from backend.app.services.xp_service import calculate_level, read_xp_amount, read_xp_limit

logger = logging.getLogger(__name__)

KST = ZoneInfo("Asia/Seoul")
SOURCE_TYPE = "PYTHON_BLOCK"
ACTIVITY_PREFIX = "PYTHON_BLOCK_"
DAILY_LIMIT_KEY = "PYTHON_BLOCK_DAILY_XP"
SAVEPOINT = "python_block_xp"
DIFFICULTIES = ("EASY", "NORMAL", "HARD")

# 복구 가능한 오류: 정책·레벨 기준 누락/손상(xp_service의 HTTPException), XP 관련 테이블·컬럼 없음,
# 권한 없음, XP 값 범위·제약 위반. 모두 'XP를 지급할 수 없는 상태'이며 게임 결과와 무관하다.
RECOVERABLE_DB_ERRORS = (
    pg_errors.UndefinedTable,
    pg_errors.UndefinedColumn,
    pg_errors.InsufficientPrivilege,
    pg_errors.CheckViolation,
    pg_errors.NumericValueOutOfRange,
)


@dataclass(frozen=True)
class XpResult:
    status: str
    amount: int
    level: int | None = None


def event_key(problem_id: str) -> str:
    return f"PYTHON_BLOCK:PROBLEM:{problem_id}"


def activity_date(at: datetime):
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("시간대가 있는 시각이 필요합니다")
    return at.astimezone(KST).date()


def capped_award(amount: int, daily_limit: int, earned_today: int) -> int:
    return max(0, min(amount, daily_limit - earned_today))


def eligible(run: dict) -> bool:
    return bool(run["is_ranked"]) and run["run_status"] == "CLEARED"


def _award(cursor, *, member_id: int, match_id: int, problem_id: str, difficulty: str, at: datetime) -> XpResult:
    if difficulty not in DIFFICULTIES:
        raise ValueError(f"알 수 없는 난이도: {difficulty!r}")
    amount = read_xp_amount(cursor, ACTIVITY_PREFIX + difficulty)
    daily_limit = read_xp_limit(cursor, DAILY_LIMIT_KEY)
    key = event_key(problem_id)
    today = activity_date(at)
    cursor.execute(
        "INSERT INTO public.member_levels (member_id) VALUES (%s) ON CONFLICT (member_id) DO NOTHING",
        (member_id,),
    )
    cursor.execute("SELECT total_xp FROM public.member_levels WHERE member_id = %s FOR UPDATE", (member_id,))
    total = int(cursor.fetchone()["total_xp"])
    cursor.execute("SELECT 1 FROM public.member_xp_history WHERE member_id = %s AND event_key = %s", (member_id, key))
    if cursor.fetchone() is not None:
        return XpResult("ALREADY", 0)
    cursor.execute(
        """
        SELECT COALESCE(SUM(xp_change), 0) AS earned
        FROM public.member_xp_history
        WHERE member_id = %s AND activity_date = %s AND activity_type LIKE 'PYTHON\\_BLOCK\\_%%'
        """,
        (member_id, today),
    )
    xp = capped_award(amount, daily_limit, int(cursor.fetchone()["earned"]))
    if xp <= 0:
        return XpResult("DAILY_LIMIT", 0)
    cursor.execute(
        """
        INSERT INTO public.member_xp_history
            (member_id, activity_type, source_type, source_id, event_key, xp_change, activity_date)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (member_id, event_key) DO NOTHING
        RETURNING history_id
        """,
        (member_id, ACTIVITY_PREFIX + difficulty, SOURCE_TYPE, match_id, key, xp, today),
    )
    if cursor.fetchone() is None:
        return XpResult("ALREADY", 0)
    new_total = total + xp
    level = calculate_level(cursor, new_total)
    cursor.execute(
        "UPDATE public.member_levels SET total_xp = %s, level = %s, updated_at = CURRENT_TIMESTAMP WHERE member_id = %s",
        (new_total, level, member_id),
    )
    return XpResult("AWARDED", xp, level)


def award(cursor, run: dict, at: datetime) -> XpResult:
    """SAVEPOINT 안에서 지급을 시도한다. 복구 가능한 오류만 UNAVAILABLE로 바꾼다."""
    cursor.execute(f"SAVEPOINT {SAVEPOINT}")
    try:
        result = _award(cursor, member_id=run["member_id"], match_id=run["match_id"], problem_id=run["problem_id"],
                        difficulty=run["difficulty"], at=at)
    except (HTTPException, *RECOVERABLE_DB_ERRORS) as exc:
        cursor.execute(f"ROLLBACK TO SAVEPOINT {SAVEPOINT}")
        cursor.execute(f"RELEASE SAVEPOINT {SAVEPOINT}")
        logger.warning("python-block XP 미지급(UNAVAILABLE) match_id=%s: %s", run["match_id"], type(exc).__name__)
        return XpResult("UNAVAILABLE", 0)
    cursor.execute(f"RELEASE SAVEPOINT {SAVEPOINT}")
    return result


def finalize(cursor, run: dict, at: datetime, set_xp) -> XpResult:
    """종료된 경기의 XP 상태를 1회 확정한다. set_xp(cursor, match_id, status, amount)는 저장소 함수."""
    result = award(cursor, run, at) if eligible(run) else XpResult("INELIGIBLE", 0)
    set_xp(cursor, run["match_id"], result.status, result.amount)
    return result
