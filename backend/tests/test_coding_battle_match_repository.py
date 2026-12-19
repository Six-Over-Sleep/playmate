from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.repositories import (
    coding_battle_match_repository as repo,
)


@pytest.fixture
def reservation():
    return {
        "state": "reserved",
        "reservation_id": str(uuid4()),
        "difficulty": "easy",
        "players": [
            {"member_id": "10"},
            {"member_id": "20"},
        ],
    }


def test_valid_reservation(reservation):
    identifier, difficulty, members = repo.validate_reservation(
        reservation
    )

    assert identifier == reservation["reservation_id"]
    assert difficulty == "easy"
    assert members == [10, 20]


def test_duplicate_players_rejected(reservation):
    reservation["players"][1]["member_id"] = "10"

    with pytest.raises(ValueError):
        repo.validate_reservation(reservation)


@pytest.mark.parametrize("value", ["0", "-1", "abc", True])
def test_invalid_member_rejected(reservation, value):
    reservation["players"][0]["member_id"] = value

    with pytest.raises(ValueError):
        repo.validate_reservation(reservation)


def test_only_two_players_allowed(reservation):
    reservation["players"].append(
        {"member_id": "30"}
    )

    with pytest.raises(ValueError):
        repo.validate_reservation(reservation)


def active_accounts():
    return [
        {"member_id": 10, "member_status": "ACTIVE"},
        {"member_id": 20, "member_status": "ACTIVE"},
    ]


def test_create_match(reservation, monkeypatch):
    cursor = Mock()

    cursor.fetchall.side_effect = [
        active_accounts(),
        [],
        [
            {"member_id": 10, "cohort_id": 1},
            {"member_id": 20, "cohort_id": 2},
        ],
    ]

    cursor.fetchone.side_effect = [
        None,
        {"match_id": 500},
    ]

    problem = {
        "game_id": 7,
        "rules_snapshot": {
            "rules": {},
            "problem": {
                "question_id": 100,
                "difficulty": 1,
                "answer_key": {
                    "solution_code": "SECRET"
                },
            },
        },
    }

    select_problem = Mock(return_value=problem)

    monkeypatch.setattr(
        repo,
        "prepare_match_problem",
        select_problem,
    )

    result = repo.create_reserved_match(
        cursor,
        reservation,
    )

    assert result["match_id"] == "500"
    assert result["state"] == "matched"
    assert "SECRET" not in str(result)
    assert "rules_snapshot" not in result

    select_problem.assert_called_once_with(
        cursor,
        "easy",
    )

    assert cursor.executemany.call_args.args[1] == [
        (500, 10, 1),
        (500, 20, 2),
    ]

    assert "pg_advisory_xact_lock" in (
        cursor.execute.call_args_list[0].args[0]
    )

    assert "FOR UPDATE" in (
        cursor.execute.call_args_list[1].args[0]
    )

    sql, parameters = (
        cursor.execute.call_args_list[-1].args
    )

    assert "INSERT INTO public.game_matches" in sql

    assert parameters[-1].adapted[
        "matchmaking_reservation_id"
    ] == reservation["reservation_id"]


def test_existing_reservation_is_reused(reservation):
    cursor = Mock()

    cursor.fetchall.side_effect = [
        active_accounts(),
        [
            {
                "match_id": 500,
                "difficulty": "1",
                "member_ids": [10, 20],
            },
        ],
    ]

    result = repo.create_reserved_match(
        cursor,
        reservation,
    )

    assert result["match_id"] == "500"
    cursor.executemany.assert_not_called()


def test_existing_reservation_mismatch(reservation):
    cursor = Mock()

    cursor.fetchall.side_effect = [
        active_accounts(),
        [
            {
                "match_id": 500,
                "difficulty": "1",
                "member_ids": [10, 30],
            },
        ],
    ]

    with pytest.raises(repo.MatchCreationConflict):
        repo.create_reserved_match(
            cursor,
            reservation,
        )

    cursor.executemany.assert_not_called()


def test_inactive_member_rejected(reservation):
    cursor = Mock()

    accounts = active_accounts()
    accounts[1]["member_status"] = "SUSPENDED"

    cursor.fetchall.side_effect = [
        accounts,
        [],
    ]

    with pytest.raises(repo.MatchCreationConflict):
        repo.create_reserved_match(
            cursor,
            reservation,
        )

    cursor.executemany.assert_not_called()


def test_active_match_rejected(reservation):
    cursor = Mock()

    cursor.fetchall.side_effect = [
        active_accounts(),
        [],
    ]

    cursor.fetchone.return_value = {
        "match_id": 999,
    }

    with pytest.raises(repo.MatchCreationConflict):
        repo.create_reserved_match(
            cursor,
            reservation,
        )

    cursor.executemany.assert_not_called()


def test_missing_enrollment_rejected(reservation):
    cursor = Mock()

    cursor.fetchall.side_effect = [
        active_accounts(),
        [],
        [
            {"member_id": 10, "cohort_id": 1},
        ],
    ]

    cursor.fetchone.return_value = None

    with pytest.raises(repo.MatchCreationConflict):
        repo.create_reserved_match(
            cursor,
            reservation,
        )

    cursor.executemany.assert_not_called()
