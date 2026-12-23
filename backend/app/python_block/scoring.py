"""Code Shuffle 점수 정책 v1 (순수 함수, 시스템 시각·DB를 직접 쓰지 않는다).

정답 점수 = 100 + floor(50 × remaining_ms / time_limit_ms) − 10 × 이전 정상 오답 수(0~2)
실패(FAILED)·포기(ABANDONED)·시간 초과(EXPIRED) = 0

시간 규칙
- 공식 시각은 후속 서비스가 DB 시각으로 구해 전달한다.
- ``now >= deadline`` 이면 시간 초과다. 마감 시각과 정확히 같아도 시간 초과이며 정답 점수를 계산하지 않는다.
- 마감 전이면 ``remaining_ms = floor((deadline - now) / 1ms)`` 이다. 마감 1ms 미만 전에는 0이 될 수 있고,
  이때는 시간 보너스 0으로 정답 점수를 계산한다(시간 초과 여부는 ``is_expired`` 로만 판단).

잘못된 입력(bool·실수·범위 밖·naive datetime·알 수 없는 상태)은 보정하지 않고 ``ScoreInputError`` 로 거부한다.
다른 정책 버전의 점수는 같은 기준으로 비교하지 않도록 ``SCORE_POLICY_VERSION`` 을 결과와 함께 저장한다.
"""
from __future__ import annotations

from datetime import datetime, timedelta

SCORE_POLICY_VERSION = 1
BASE_SCORE = 100
TIME_BONUS_MAX = 50
WRONG_PENALTY = 10
MAX_ATTEMPTS = 3
MAX_PREVIOUS_WRONG = MAX_ATTEMPTS - 1

TIME_LIMIT_MS = {"EASY": 60_000, "NORMAL": 120_000, "HARD": 180_000}
MIN_TIME_LIMIT_MS = 10_000
MAX_TIME_LIMIT_MS = 600_000

CLEARED = "CLEARED"
ZERO_SCORE_STATUSES = frozenset({"FAILED", "ABANDONED", "EXPIRED"})


class ScoreInputError(ValueError):
    """점수 계산 입력값이 정책 범위를 벗어났다(호출 측 버그 또는 손상된 기록)."""


def _require_int(name: str, value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ScoreInputError(f"{name}는 정수여야 합니다")
    return value


def time_limit_ms(difficulty: str) -> int:
    try:
        return TIME_LIMIT_MS[difficulty]
    except KeyError:
        raise ScoreInputError(f"알 수 없는 난이도: {difficulty!r}") from None


def _require_aware(name: str, value: object) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ScoreInputError(f"{name}는 시간대가 있는 datetime이어야 합니다")
    return value


def is_expired(now: datetime, deadline: datetime) -> bool:
    """마감 시각과 같거나 지났으면 시간 초과."""
    return _require_aware("now", now) >= _require_aware("deadline", deadline)


def remaining_ms(now: datetime, deadline: datetime) -> int:
    """마감까지 남은 시간(ms, 버림). 시간 초과면 0."""
    if is_expired(now, deadline):
        return 0
    return (deadline - now) // timedelta(milliseconds=1)


def time_bonus(remaining: int, limit: int) -> int:
    remaining = _require_int("remaining_ms", remaining)
    limit = _require_int("time_limit_ms", limit)
    if not MIN_TIME_LIMIT_MS <= limit <= MAX_TIME_LIMIT_MS:
        raise ScoreInputError(f"time_limit_ms는 {MIN_TIME_LIMIT_MS}~{MAX_TIME_LIMIT_MS} 범위여야 합니다")
    if not 0 <= remaining <= limit:
        raise ScoreInputError("remaining_ms는 0 이상 time_limit_ms 이하여야 합니다")
    return (TIME_BONUS_MAX * remaining) // limit


def clear_score(*, remaining_ms: int, time_limit_ms: int, previous_wrong: int) -> int:
    """정답 점수. 시간 초과 여부는 호출 전에 ``is_expired`` 로 확인해야 한다."""
    previous_wrong = _require_int("previous_wrong", previous_wrong)
    if not 0 <= previous_wrong <= MAX_PREVIOUS_WRONG:
        raise ScoreInputError(f"previous_wrong는 0~{MAX_PREVIOUS_WRONG} 범위여야 합니다")
    return BASE_SCORE + time_bonus(remaining_ms, time_limit_ms) - WRONG_PENALTY * previous_wrong


def final_score(status: str, *, remaining_ms: int | None = None, time_limit_ms: int | None = None,
                previous_wrong: int | None = None) -> int:
    """종료 상태별 점수. CLEARED만 시간·오답 값을 쓰고 나머지 종료 상태는 0점."""
    if status == CLEARED:
        if remaining_ms is None or time_limit_ms is None or previous_wrong is None:
            raise ScoreInputError("CLEARED 점수에는 remaining_ms, time_limit_ms, previous_wrong가 필요합니다")
        return clear_score(remaining_ms=remaining_ms, time_limit_ms=time_limit_ms, previous_wrong=previous_wrong)
    if status in ZERO_SCORE_STATUSES:
        return 0
    raise ScoreInputError(f"점수를 계산할 수 없는 상태: {status!r}")
