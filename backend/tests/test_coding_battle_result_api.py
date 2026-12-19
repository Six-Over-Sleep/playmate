from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routers import coding_battle_result as api
from app.repositories import (
    coding_battle_history_repository as repo,
)


BASE = "/api/coding-battle"

NOW = datetime(
    2026, 1, 1, tzinfo=timezone.utc
)


@pytest.fixture
def client():
    app = FastAPI()

    app.include_router(api.router)

    app.dependency_overrides[
        api.get_current_member_id
    ] = lambda: 10

    app.dependency_overrides[
        api.get_service
    ] = lambda: Mock()

    with TestClient(app) as test_client:
        yield test_client


@pytest.mark.parametrize(
    "winner,expected",
    [
        (10, "win"),
        (20, "loss"),
        (None, "draw"),
    ],
)
def test_outcome_for(winner, expected):
    assert repo.outcome_for(10, winner) == expected


def test_result_api(client, monkeypatch):
    operation = Mock(return_value={
        "match_id": "500",
        "outcome": "win",
        "used_attempts": 1,
    })

    monkeypatch.setattr(
        api.history, "read_result", operation
    )

    response = client.get(
        BASE + "/matches/500/result"
    )

    assert response.status_code == 200
    assert response.json()["outcome"] == "win"

    operation.assert_called_once_with(500, 10)


def test_running_result_blocked(client, monkeypatch):
    monkeypatch.setattr(
        api.history,
        "read_result",
        Mock(side_effect=api.LobbyConflict()),
    )

    response = client.get(
        BASE + "/matches/500/result"
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "RESULT_NOT_READY"


def test_nonparticipant_blocked(client, monkeypatch):
    monkeypatch.setattr(
        api.history,
        "read_result",
        Mock(side_effect=api.LobbyNotFound()),
    )

    assert client.get(
        BASE + "/matches/500/result"
    ).status_code == 404


def test_stats_api(client, monkeypatch):
    operation = Mock(return_value={
        "total": 4,
        "wins": 2,
        "losses": 1,
        "draws": 1,
        "win_rate": 50.0,
        "recent_matches": [],
    })

    monkeypatch.setattr(
        api.history, "read_stats", operation
    )

    response = client.get(
        BASE + "/stats?limit=10"
    )

    assert response.status_code == 200
    assert response.json()["win_rate"] == 50.0

    operation.assert_called_once_with(10, 10)


@pytest.mark.parametrize("limit", [0, 51, -1, "x"])
def test_history_limit(client, limit):
    assert client.get(
        BASE + f"/stats?limit={limit}"
    ).status_code == 422


def test_zero_match_stats():
    cursor = Mock()

    cursor.fetchone.return_value = {
        "total": 0,
        "wins": 0,
        "losses": 0,
        "draws": 0,
    }

    cursor.fetchall.return_value = []

    result = repo.get_personal_stats(cursor, 10)

    assert result["win_rate"] == 0.0
    assert result["recent_matches"] == []


def test_attempt_allowlist():
    result = repo.serialize_attempt({
        "attempt_id": 100,
        "attempt_no": 1,
        "accepted_seq": 1,
        "submitted_at": NOW,
        "judge_status": "ACCEPTED",
        "source_code": "print(1)",
        "verdict": {
            "passed_count": 7,
            "total_count": 7,
            "hidden_tests": ["SECRET"],
        },
        "stdout": "PRIVATE OUTPUT",
        "answer_key": "SECRET",
    })

    assert result["passed_count"] == 7
    assert result["code"] == "print(1)"
    assert result["charge_attempt"] is True

    assert "stdout" not in result
    assert "answer_key" not in result
    assert "hidden_tests" not in result


def test_cancelled_match_does_not_expose_answer(
    monkeypatch,
):
    cursor = Mock()

    monkeypatch.setattr(
        repo,
        "load_match",
        Mock(return_value={
            "status": "CANCELLED",
            "winner_member_id": None,
            "finish_reason": "CANCELLED",
            "started_at": None,
            "finished_at": None,
            "rules_snapshot": {
                "problem": {
                    "difficulty": 1,
                    "answer_key": {
                        "solution_code": "SECRET",
                    },
                },
            },
        }),
    )

    monkeypatch.setattr(
        repo,
        "load_players",
        Mock(return_value=[
            {"member_id": 10},
            {
                "member_id": 20,
                "nickname": "Opponent",
                "profile_image_url": None,
            },
        ]),
    )

    attempts = Mock()

    monkeypatch.setattr(
        repo, "load_review_attempts", attempts
    )

    result = repo.get_match_result(
        cursor, 500, 10
    )

    assert result["outcome"] == "cancelled"
    assert result["solution_code"] is None
    assert result["problem"] is None
    assert result["submissions"] == []

    attempts.assert_not_called()


def test_elapsed_seconds():
    assert repo.elapsed_seconds(
        NOW,
        NOW + timedelta(seconds=15.8),
    ) == 15

    assert repo.elapsed_seconds(None, NOW) is None


def test_database_error_is_hidden(client, monkeypatch):
    monkeypatch.setattr(
        api.history,
        "read_result",
        Mock(side_effect=RuntimeError("PRIVATE DB INFO")),
    )

    response = client.get(
        BASE + "/matches/500/result"
    )

    assert response.status_code == 503

    assert "PRIVATE DB INFO" not in response.text
