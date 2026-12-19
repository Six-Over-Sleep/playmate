import pytest

from unittest.mock import Mock

from app.repositories import (
    coding_battle_submission_repository as repo,
)


def progress(**changes):
    return {
        "total": 0,
        "charged": 0,
        "pending": 0,
        "accepted": 0,
        "latest_status": None,
        "pending_id": None,
        **changes,
    }


def test_initial_progress():
    result = repo.public_player_progress(
        None,
        is_me=True,
        phase="playing",
    )

    assert result["remaining_attempts"] == 3
    assert result["used_attempts"] == 0
    assert result["can_submit"] is True
    assert result["submission_pending"] is False


def test_pending_reservation():
    result = repo.public_player_progress(
        progress(
            total=1,
            pending=1,
            latest_status="QUEUED",
            pending_id=123,
        ),
        is_me=True,
        phase="playing",
    )

    assert result["remaining_attempts"] == 2
    assert result["used_attempts"] == 0
    assert result["can_submit"] is False
    assert result["submission_pending"] is True
    assert result["pending_submission_id"] == "123"


def test_opponent_submission_is_private():
    result = repo.public_player_progress(
        progress(
            total=1,
            pending=1,
            pending_id=123,
            latest_status="RUNNING",
            source_code="PRIVATE CODE",
            answer_key="PRIVATE ANSWER",
            stdout="PRIVATE OUTPUT",
        ),
        is_me=False,
        phase="playing",
    )

    assert "pending_submission_id" not in result
    assert "source_code" not in result
    assert "answer_key" not in result
    assert "stdout" not in result

    assert result["submission_pending"] is True
    assert result["submission_status"] == "RUNNING"


def test_wrong_answer_charges_attempt():
    result = repo.public_player_progress(
        progress(
            total=1,
            charged=1,
            latest_status="WRONG_ANSWER",
        ),
        is_me=True,
        phase="playing",
    )

    assert result["remaining_attempts"] == 2
    assert result["can_submit"] is True


def test_system_error_restores_attempt():
    result = repo.public_player_progress(
        progress(
            total=1,
            latest_status="SYSTEM_ERROR",
        ),
        is_me=True,
        phase="playing",
    )

    assert result["remaining_attempts"] == 3
    assert result["can_submit"] is True


def test_accepted_blocks_new_submission():
    result = repo.public_player_progress(
        progress(
            total=1,
            charged=1,
            accepted=1,
            latest_status="ACCEPTED",
        ),
        is_me=True,
        phase="playing",
    )

    assert result["accepted"] is True
    assert result["can_submit"] is False


def test_attempts_exhausted():
    result = repo.public_player_progress(
        progress(total=3, charged=3),
        is_me=True,
        phase="playing",
    )

    assert result["remaining_attempts"] == 0
    assert result["can_submit"] is False


def test_physical_attempt_limit():
    result = repo.public_player_progress(
        progress(total=9),
        is_me=True,
        phase="playing",
    )

    assert result["remaining_attempts"] == 3
    assert result["can_submit"] is False


@pytest.mark.parametrize(
    "phase",
    [
        "waiting",
        "countdown",
        "finishing",
        "finished",
        "cancelled",
    ],
)
def test_inactive_phase_blocks_submission(phase):
    result = repo.public_player_progress(
        None,
        is_me=True,
        phase=phase,
    )

    assert result["can_submit"] is False


def test_grouped_progress_query():
    cursor = Mock()

    cursor.fetchall.return_value = [
        {"member_id": 10, "charged": 1},
        {"member_id": 20, "charged": 2},
    ]

    result = repo.get_player_progress(cursor, 500)

    assert result[10]["charged"] == 1
    assert result[20]["charged"] == 2

    cursor.execute.assert_called_once()


def test_expired_reservation_lookup():
    cursor = Mock()

    cursor.fetchone.return_value = {"expired": True}

    assert repo.has_expired_pending(
        cursor, 500, 10
    ) is True

    query, params = cursor.execute.call_args.args

    assert "game_match_players" in query
    assert params == (500, 210, 10)
