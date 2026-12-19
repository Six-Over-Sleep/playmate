from unittest.mock import AsyncMock, Mock

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routers import coding_battle_lobby as api


ORIGIN = {"Origin": "http://localhost:5173"}

BASE = "/api/coding-battle/matches/500"


@pytest.fixture
def environment(monkeypatch):
    monkeypatch.setenv(
        "FRONTEND_ORIGINS",
        "http://localhost:5173",
    )

    application = FastAPI()
    application.include_router(api.router)

    service = Mock()
    service.notify_members = AsyncMock()

    presence = Mock()
    presence.snapshot = AsyncMock(return_value={
        10: {"state": "connected"},
        20: {
            "state": "reconnecting",
            "grace_until_ms": 200000,
        },
    })

    monkeypatch.setattr(
        api, "BattlePresence", Mock(return_value=presence)
    )

    application.dependency_overrides[
        api.get_current_member_id
    ] = lambda: 10

    application.dependency_overrides[
        api.get_service
    ] = lambda: service

    snapshot = {
        "match_id": "500",
        "state": "waiting",
        "players": [
            {"member_id": "10", "ready": True},
            {"member_id": "20", "ready": False},
        ],
        "problem": None,
    }

    with TestClient(application) as client:
        yield client, service, snapshot


def test_read_lobby(environment, monkeypatch):
    client, service, snapshot = environment

    operation = Mock(return_value=snapshot)

    monkeypatch.setattr(
        api.lobby, "read_lobby", operation
    )

    response = client.get(BASE)

    assert response.status_code == 200
    assert response.json()["problem"] is None

    operation.assert_called_once_with(500, 10)
    service.notify_members.assert_not_awaited()


def test_ready_lobby(environment, monkeypatch):
    client, service, snapshot = environment

    operation = Mock(return_value=snapshot)

    monkeypatch.setattr(
        api.lobby, "ready_lobby", operation
    )

    response = client.post(
        BASE + "/ready",
        headers=ORIGIN,
        json={"runtime_ready": True},
    )

    assert response.status_code == 200

    operation.assert_called_once_with(500, 10)

    service.notify_members.assert_awaited_once_with(
        ["10", "20"]
    )


def test_runtime_not_ready(environment):
    client, *_ = environment

    response = client.post(
        BASE + "/ready",
        headers=ORIGIN,
        json={"runtime_ready": False},
    )

    assert response.status_code == 409


@pytest.mark.parametrize(
    "payload",
    [
        {"runtime_ready": "true"},
        {"runtime_ready": True, "member_id": 20},
        {},
    ],
)
def test_invalid_payload(environment, payload):
    client, *_ = environment

    response = client.post(
        BASE + "/ready",
        headers=ORIGIN,
        json=payload,
    )

    assert response.status_code == 422


def test_missing_origin(environment):
    client, *_ = environment

    response = client.post(
        BASE + "/ready",
        json={"runtime_ready": True},
    )

    assert response.status_code == 403


def test_nonparticipant_blocked(environment, monkeypatch):
    client, *_ = environment

    monkeypatch.setattr(
        api.lobby,
        "read_lobby",
        Mock(side_effect=api.lobby.LobbyNotFound()),
    )

    assert client.get(BASE).status_code == 404


def test_cancel_waiting(environment, monkeypatch):
    client, service, snapshot = environment

    snapshot["state"] = "cancelled"

    monkeypatch.setattr(
        api.lobby,
        "cancel_lobby",
        Mock(return_value=snapshot),
    )

    response = client.post(
        BASE + "/cancel",
        headers=ORIGIN,
    )

    assert response.status_code == 200
    assert response.json()["state"] == "cancelled"

    service.notify_members.assert_awaited_once()


def test_cancel_running_blocked(environment, monkeypatch):
    client, service, _ = environment

    monkeypatch.setattr(
        api.lobby,
        "cancel_lobby",
        Mock(side_effect=api.lobby.LobbyConflict()),
    )

    response = client.post(
        BASE + "/cancel",
        headers=ORIGIN,
    )

    assert response.status_code == 409
    service.notify_members.assert_not_awaited()


def test_invalid_match_id(environment):
    client, *_ = environment

    response = client.get(
        "/api/coding-battle/matches/0"
    )

    assert response.status_code == 422


def test_forfeit_match(environment, monkeypatch):
    client, service, snapshot = environment

    snapshot.update({
        "state": "finished",
        "winner_member_id": "20",
        "finish_reason": "FORFEIT",
    })

    operation = Mock(return_value=snapshot)

    monkeypatch.setattr(
        api.result, "forfeit", operation
    )

    response = client.post(
        BASE + "/forfeit",
        headers=ORIGIN,
    )

    assert response.status_code == 200

    assert response.json()["winner_member_id"] == "20"

    operation.assert_called_once_with(500, 10)

    service.notify_members.assert_awaited_once_with(
        ["10", "20"]
    )


def test_forfeit_missing_origin(environment):
    client, *_ = environment

    assert client.post(
        BASE + "/forfeit"
    ).status_code == 403


def test_forfeit_nonparticipant(environment, monkeypatch):
    client, service, _ = environment

    monkeypatch.setattr(
        api.result,
        "forfeit",
        Mock(side_effect=api.lobby.LobbyNotFound()),
    )

    assert client.post(
        BASE + "/forfeit",
        headers=ORIGIN,
    ).status_code == 404

    service.notify_members.assert_not_awaited()


def test_forfeit_invalid_state(environment, monkeypatch):
    client, service, _ = environment

    monkeypatch.setattr(
        api.result,
        "forfeit",
        Mock(side_effect=api.lobby.LobbyConflict()),
    )

    assert client.post(
        BASE + "/forfeit",
        headers=ORIGIN,
    ).status_code == 409

    service.notify_members.assert_not_awaited()


def test_lobby_connection_states(environment, monkeypatch):
    client, service, snapshot = environment

    monkeypatch.setattr(
        api.lobby,
        "read_lobby",
        Mock(return_value=snapshot),
    )

    response = client.get(BASE)

    assert response.status_code == 200

    players = response.json()["players"]

    assert players[0]["connection_state"] == "connected"
    assert players[1]["connection_state"] == "reconnecting"
    assert players[1]["reconnect_until_ms"] == 200000

    assert "connection_id" not in players[0]


def test_lobby_presence_failure(environment, monkeypatch):
    client, service, snapshot = environment

    monkeypatch.setattr(
        api.lobby,
        "read_lobby",
        Mock(return_value=snapshot),
    )

    api.BattlePresence.return_value.snapshot.side_effect = (
        api.RedisError("Unavailable")
    )

    response = client.get(BASE)

    assert response.status_code == 200

    assert all(
        p["connection_state"] == "unknown"
        for p in response.json()["players"]
    )
