"""Code Shuffle 점수 정책 v1 테스트 (시스템 시각·DB 없음)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.python_block.scoring import (
    MAX_TIME_LIMIT_MS,
    MIN_TIME_LIMIT_MS,
    SCORE_POLICY_VERSION,
    TIME_LIMIT_MS,
    ScoreInputError,
    clear_score,
    final_score,
    is_expired,
    remaining_ms,
    time_bonus,
    time_limit_ms,
)

DEADLINE = datetime(2026, 12, 21, 3, 0, 0, tzinfo=timezone.utc)
EASY = 60_000


def test_policy_constants():
    assert SCORE_POLICY_VERSION == 1
    assert TIME_LIMIT_MS == {"EASY": 60_000, "NORMAL": 120_000, "HARD": 180_000}
    assert [time_limit_ms(d) for d in ("EASY", "NORMAL", "HARD")] == [60_000, 120_000, 180_000]


def test_maximum_clear_score():
    assert clear_score(remaining_ms=EASY, time_limit_ms=EASY, previous_wrong=0) == 150
    assert clear_score(remaining_ms=180_000, time_limit_ms=180_000, previous_wrong=0) == 150


@pytest.mark.parametrize(
    ("remaining", "bonus"),
    [(0, 0), (1, 0), (1_199, 0), (1_200, 1), (30_000, 25), (59_999, 49), (60_000, 50)],
)
def test_time_bonus_boundaries_use_floor(remaining, bonus):
    assert time_bonus(remaining, EASY) == bonus
    assert clear_score(remaining_ms=remaining, time_limit_ms=EASY, previous_wrong=0) == 100 + bonus


def test_time_bonus_for_other_limits():
    assert time_bonus(2_399, 120_000) == 0 and time_bonus(2_400, 120_000) == 1
    assert time_bonus(179_999, 180_000) == 49


def test_one_and_two_previous_wrong_attempts():
    assert clear_score(remaining_ms=30_000, time_limit_ms=EASY, previous_wrong=1) == 115
    assert clear_score(remaining_ms=30_000, time_limit_ms=EASY, previous_wrong=2) == 105
    assert clear_score(remaining_ms=0, time_limit_ms=EASY, previous_wrong=2) == 80  # 정답 최저점


def test_deadline_boundary():
    assert is_expired(DEADLINE, DEADLINE) is True
    assert is_expired(DEADLINE + timedelta(microseconds=1), DEADLINE) is True
    assert is_expired(DEADLINE - timedelta(microseconds=1), DEADLINE) is False
    assert remaining_ms(DEADLINE, DEADLINE) == 0
    assert remaining_ms(DEADLINE + timedelta(seconds=5), DEADLINE) == 0
    # 마감 1ms 미만 전: 시간 초과는 아니지만 남은 ms는 버림으로 0 → 보너스 0
    assert remaining_ms(DEADLINE - timedelta(microseconds=999), DEADLINE) == 0
    assert remaining_ms(DEADLINE - timedelta(milliseconds=1), DEADLINE) == 1
    assert remaining_ms(DEADLINE - timedelta(seconds=60), DEADLINE) == 60_000
    # 다른 시간대 표기도 같은 순간이면 같다
    kst = timezone(timedelta(hours=9))
    assert is_expired(DEADLINE.astimezone(kst), DEADLINE) is True


@pytest.mark.parametrize("status", ["FAILED", "ABANDONED", "EXPIRED"])
def test_non_clear_terminal_states_score_zero(status):
    assert final_score(status) == 0
    assert final_score(status, remaining_ms=EASY, time_limit_ms=EASY, previous_wrong=0) == 0


def test_final_score_for_cleared():
    assert final_score("CLEARED", remaining_ms=30_000, time_limit_ms=EASY, previous_wrong=1) == 115
    with pytest.raises(ScoreInputError):
        final_score("CLEARED", remaining_ms=30_000, time_limit_ms=EASY)


@pytest.mark.parametrize("status", ["RUNNING", "cleared", "", None])
def test_unknown_or_running_status_is_rejected(status):
    with pytest.raises(ScoreInputError):
        final_score(status)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"remaining_ms": -1, "time_limit_ms": EASY, "previous_wrong": 0},
        {"remaining_ms": EASY + 1, "time_limit_ms": EASY, "previous_wrong": 0},
        {"remaining_ms": 1.5, "time_limit_ms": EASY, "previous_wrong": 0},
        {"remaining_ms": True, "time_limit_ms": EASY, "previous_wrong": 0},
        {"remaining_ms": "100", "time_limit_ms": EASY, "previous_wrong": 0},
        {"remaining_ms": 0, "time_limit_ms": 0, "previous_wrong": 0},
        {"remaining_ms": 0, "time_limit_ms": MIN_TIME_LIMIT_MS - 1, "previous_wrong": 0},
        {"remaining_ms": 0, "time_limit_ms": MAX_TIME_LIMIT_MS + 1, "previous_wrong": 0},
        {"remaining_ms": 0, "time_limit_ms": float(EASY), "previous_wrong": 0},
        {"remaining_ms": 0, "time_limit_ms": EASY, "previous_wrong": -1},
        {"remaining_ms": 0, "time_limit_ms": EASY, "previous_wrong": 3},
        {"remaining_ms": 0, "time_limit_ms": EASY, "previous_wrong": False},
        {"remaining_ms": 0, "time_limit_ms": EASY, "previous_wrong": None},
    ],
)
def test_invalid_score_inputs_are_rejected_not_clamped(kwargs):
    with pytest.raises(ScoreInputError):
        clear_score(**kwargs)


def test_invalid_time_inputs_are_rejected():
    naive = datetime(2026, 12, 21, 3, 0, 0)
    with pytest.raises(ScoreInputError):
        is_expired(naive, DEADLINE)
    with pytest.raises(ScoreInputError):
        remaining_ms(DEADLINE, naive)
    with pytest.raises(ScoreInputError):
        is_expired("2026-12-21", DEADLINE)
    with pytest.raises(ScoreInputError):
        time_limit_ms("EXPERT")


def test_score_is_reproducible_and_independent_of_clock():
    import app.python_block.scoring as scoring

    assert not hasattr(scoring, "time")  # 모듈이 시스템 시각을 직접 읽지 않는다
    results = {clear_score(remaining_ms=12_345, time_limit_ms=120_000, previous_wrong=1) for _ in range(100)}
    assert results == {95}
    assert ScoreInputError.__mro__[1] is ValueError
