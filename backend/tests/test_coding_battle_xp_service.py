from datetime import date, datetime, timedelta, timezone
from unittest.mock import Mock, PropertyMock

import pytest
import psycopg2.errors as pg_errors
from fastapi import HTTPException

from app.services import coding_battle_xp_service as xp
from app.repositories import coding_battle_result_repository as result_repo
from app.repositories import coding_battle_history_repository as history_repo


NOW = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)

AWARD_ARGS = {
    "member_id": 10,
    "match_id": 500,
    "difficulty": 5,
    "at": NOW,
}


@pytest.mark.parametrize(
    "amount,earned,expected",
    [
        (10, 0, 10),
        (20, 0, 20),
        (30, 0, 30),
        (30, 140, 10),
        (30, 149, 1),
        (30, 150, 0),
        (30, 160, 0),
    ],
)
def test_daily_cap(amount, earned, expected):
    assert xp.capped_award(amount, 150, earned) == expected


def test_kst_midnight():
    before = datetime(
        2026, 12, 26, 14, 59, 59,
        tzinfo=timezone.utc,
    )
    after = before + timedelta(seconds=1)

    assert xp.activity_date(before) == date(2026, 12, 26)
    assert xp.activity_date(after) == date(2026, 12, 27)


def test_naive_timestamp():
    with pytest.raises(ValueError):
        xp.activity_date(datetime(2026, 12, 26))


@pytest.mark.parametrize("value", [0, -1, True, "500", None])
def test_invalid_match_id(value):
    with pytest.raises(ValueError):
        xp.event_key(value)


def test_event_key():
    assert xp.event_key(500) == "CODING_BATTLE:MATCH:500"


@pytest.mark.parametrize(
    "difficulty,policy,amount",
    [
        (1, "CODING_BATTLE_EASY", 10),
        (3, "CODING_BATTLE_NORMAL", 20),
        (5, "CODING_BATTLE_HARD", 30),
    ],
)
def test_award_difficulty(monkeypatch, difficulty, policy, amount):
    cursor = Mock()

    cursor.fetchone.side_effect = [
        {"xp_amount": amount},
        {"limit_value": 150},
        {"total_xp": 100},
        None,
        {"earned": 0},
        {"history_id": 1},
    ]

    calculate = Mock(return_value=2)
    monkeypatch.setattr(xp, "calculate_level", calculate)

    result = xp.award(
        cursor,
        **{**AWARD_ARGS, "difficulty": difficulty},
    )

    assert result.status == "AWARDED"
    assert result.amount == amount
    assert result.level == 2

    calculate.assert_called_once_with(cursor, 100 + amount)

    calls = cursor.execute.call_args_list

    assert any(
        "FOR UPDATE" in call.args[0]
        for call in calls
    )

    inserts = [
        call.args for call in calls
        if "INSERT INTO public.member_xp_history" in call.args[0]
    ]

    assert len(inserts) == 1

    assert inserts[0][1] == (
        10,
        policy,
        "CODING_BATTLE",
        500,
        "CODING_BATTLE:MATCH:500",
        amount,
        date(2026, 12, 26),
    )


def test_duplicate_award():
    cursor = Mock()

    cursor.fetchone.side_effect = [
        {"xp_amount": 30},
        {"limit_value": 150},
        {"total_xp": 100},
        {"exists": 1},
    ]

    result = xp.award(cursor, **AWARD_ARGS)

    assert result.status == "ALREADY"
    assert result.amount == 0

    assert not any(
        "INSERT INTO public.member_xp_history" in call.args[0]
        for call in cursor.execute.call_args_list
    )


def test_insert_conflict(monkeypatch):
    cursor = Mock()

    cursor.fetchone.side_effect = [
        {"xp_amount": 30},
        {"limit_value": 150},
        {"total_xp": 100},
        None,
        {"earned": 0},
        None,
    ]

    calculate = Mock()
    monkeypatch.setattr(xp, "calculate_level", calculate)

    result = xp.award(cursor, **AWARD_ARGS)

    assert result.status == "ALREADY"
    assert result.amount == 0

    calculate.assert_not_called()


@pytest.mark.parametrize(
    "earned,expected,status",
    [
        (140, 10, "AWARDED"),
        (149, 1, "AWARDED"),
        (150, 0, "DAILY_LIMIT"),
    ],
)
def test_remaining_limit(monkeypatch, earned, expected, status):
    cursor = Mock()

    rows = [
        {"xp_amount": 30},
        {"limit_value": 150},
        {"total_xp": 200},
        None,
        {"earned": earned},
    ]

    if expected:
        rows.append({"history_id": 1})

    cursor.fetchone.side_effect = rows

    monkeypatch.setattr(
        xp, "calculate_level", Mock(return_value=2)
    )

    result = xp.award(cursor, **AWARD_ARGS)

    assert result.status == status
    assert result.amount == expected


def test_missing_policy():
    cursor = Mock()
    cursor.fetchone.return_value = None

    result = xp.award(cursor, **AWARD_ARGS)

    assert result.status == "UNAVAILABLE"
    assert result.amount == 0

    cursor.execute.assert_any_call(
        "ROLLBACK TO SAVEPOINT coding_battle_xp"
    )
    cursor.execute.assert_any_call(
        "RELEASE SAVEPOINT coding_battle_xp"
    )


def test_level_failure(monkeypatch):
    cursor = Mock()

    cursor.fetchone.side_effect = [
        {"xp_amount": 30},
        {"limit_value": 150},
        {"total_xp": 100},
        None,
        {"earned": 0},
        {"history_id": 1},
    ]

    monkeypatch.setattr(
        xp,
        "calculate_level",
        Mock(side_effect=HTTPException(503, "Unavailable")),
    )

    result = xp.award(cursor, **AWARD_ARGS)

    assert result.status == "UNAVAILABLE"

    cursor.execute.assert_any_call(
        "ROLLBACK TO SAVEPOINT coding_battle_xp"
    )


@pytest.mark.parametrize(
    "error",
    [
        pg_errors.UndefinedTable,
        pg_errors.UndefinedColumn,
        pg_errors.InsufficientPrivilege,
        pg_errors.CheckViolation,
    ],
)
def test_recoverable_database_error(monkeypatch, error):
    cursor = Mock()

    monkeypatch.setattr(
        xp, "_award", Mock(side_effect=error())
    )

    result = xp.award(cursor, **AWARD_ARGS)

    assert result.status == "UNAVAILABLE"
    assert result.amount == 0

    cursor.execute.assert_any_call(
        "ROLLBACK TO SAVEPOINT coding_battle_xp"
    )


def test_unexpected_error_propagates(monkeypatch):
    cursor = Mock()

    monkeypatch.setattr(
        xp,
        "_award",
        Mock(side_effect=RuntimeError("Unexpected failure")),
    )

    with pytest.raises(RuntimeError):
        xp.award(cursor, **AWARD_ARGS)


@pytest.mark.parametrize(
    "reason,winner,expected",
    [
        ("ACCEPTED", 10, True),
        ("TIMEOUT", None, False),
        ("BOTH_EXHAUSTED", None, False),
        ("FORFEIT", 10, False),
        ("DISCONNECT", 10, False),
        ("VOID", None, False),
    ],
)
def test_finish_award_eligibility(
    monkeypatch, reason, winner, expected
):
    cursor = Mock()

    type(cursor).rowcount = PropertyMock(
        side_effect=[1, 2]
    )

    match = {
        "match_id": 500,
        "status": "RUNNING",
        "started_at": NOW - timedelta(seconds=60),
        "rules_snapshot": {
            "problem": {"difficulty": 5},
        },
    }

    award = Mock(
        return_value=xp.XpResult("AWARDED", 30, 2)
    )

    monkeypatch.setattr(result_repo, "award", award)

    result_repo.finish_locked_match(
        cursor,
        match,
        winner_member_id=winner,
        finish_reason=reason,
        now=NOW,
    )

    if expected:
        award.assert_called_once_with(
            cursor, **AWARD_ARGS
        )
    else:
        award.assert_not_called()


def test_finished_match_no_duplicate(monkeypatch):
    cursor = Mock()
    award = Mock()

    monkeypatch.setattr(result_repo, "award", award)

    result_repo.finish_locked_match(
        cursor,
        {"match_id": 500, "status": "FINISHED"},
        winner_member_id=10,
        finish_reason="ACCEPTED",
        now=NOW,
    )

    award.assert_not_called()
    cursor.execute.assert_not_called()


@pytest.mark.parametrize(
    "row,expected",
    [
        ({"xp_change": 10}, 10),
        ({"xp_change": 30}, 30),
        (None, 0),
    ],
)
def test_read_actual_award(row, expected):
    cursor = Mock()
    cursor.fetchone.return_value = row

    match = {
        "status": "FINISHED",
        "finish_reason": "ACCEPTED",
        "winner_member_id": 10,
    }

    assert history_repo.get_awarded_xp(
        cursor, match, 500, 10
    ) == expected


def test_loser_cannot_read_winner_award():
    cursor = Mock()

    match = {
        "status": "FINISHED",
        "finish_reason": "ACCEPTED",
        "winner_member_id": 20,
    }

    assert history_repo.get_awarded_xp(
        cursor, match, 500, 10
    ) == 0

    cursor.execute.assert_not_called()


def test_activity_labels():
    rows = [
        {
            "activity_type": "CODING_BATTLE_HARD",
            "activity_label": None,
        },
        {
            "activity_type": "QUIZ_COMPLETE",
            "activity_label": "Existing label",
        },
        {
            "activity_type": "ATTEND",
            "activity_label": None,
        },
    ]

    result = xp.with_activity_labels(rows)

    assert result[0]["activity_label"] == "코딩 배틀 상 난이도 승리"
    assert result[1]["activity_label"] == "Existing label"
    assert result[2]["activity_label"] is None
