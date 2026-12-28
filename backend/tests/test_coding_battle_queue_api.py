from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError

from app.routers import coding_battle as api


ORIGIN = {
    "Origin": "http://localhost:5173",
}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv(
        "FRONTEND_ORIGINS",
        "http://localhost:5173",
    )

    application = FastAPI()

    application.include_router(api.router)

    application.dependency_overrides[
        api.get_current_member_id
    ] = lambda: 1

    application.dependency_overrides[
        api.get_service
    ] = lambda: None

    with TestClient(application) as test_client:
        yield test_client


def test_join(client, monkeypatch):
    operation = AsyncMock(
        return_value={"state": "waiting"}
    )

    monkeypatch.setattr(
        api.queue,
        "advance_queue",
        operation,
    )

    response = client.post(
        "/api/coding-battle/queue",
        json={"difficulty": "easy"},
        headers=ORIGIN,
    )

    assert response.status_code == 200
    assert response.json()["state"] == "waiting"

    operation.assert_awaited_once_with(
        None,
        1,
        "easy",
    )


def test_missing_origin(client):
    response = client.post(
        "/api/coding-battle/queue",
        json={"difficulty": "easy"},
    )

    assert response.status_code == 403


def test_invalid_origin(client):
    response = client.post(
        "/api/coding-battle/queue",
        json={"difficulty": "easy"},
        headers={"Origin": "https://invalid.example"},
    )

    assert response.status_code == 403


def test_invalid_difficulty(client):
    response = client.post(
        "/api/coding-battle/queue",
        json={"difficulty": "invalid"},
        headers=ORIGIN,
    )

    assert response.status_code == 422


def test_client_cannot_choose_member(client):
    response = client.post(
        "/api/coding-battle/queue",
        json={
            "difficulty": "easy",
            "member_id": 99,
        },
        headers=ORIGIN,
    )

    assert response.status_code == 422


def test_status(client, monkeypatch):
    monkeypatch.setattr(
        api.queue,
        "get_queue_state",
        AsyncMock(return_value={"state": "idle"}),
    )

    response = client.get(
        "/api/coding-battle/queue"
    )

    assert response.status_code == 200
    assert response.json() == {"state": "idle"}


def test_reconcile(client, monkeypatch):
    operation = AsyncMock(
        return_value={
            "state": "matched",
            "match_id": "500",
        }
    )

    monkeypatch.setattr(
        api.queue,
        "advance_queue",
        operation,
    )

    response = client.post(
        "/api/coding-battle/queue/reconcile",
        headers=ORIGIN,
    )

    assert response.status_code == 200

    operation.assert_awaited_once_with(
        None,
        1,
    )


def test_cancel(client, monkeypatch):
    ticket = str(uuid4())

    operation = AsyncMock(
        return_value={"state": "cancelled"}
    )

    monkeypatch.setattr(
        api.queue,
        "cancel_queue",
        operation,
    )

    response = client.delete(
        f"/api/coding-battle/queue/{ticket}",
        headers=ORIGIN,
    )

    assert response.status_code == 200

    operation.assert_awaited_once_with(
        None,
        1,
        ticket,
    )


def test_redis_failure(client, monkeypatch):
    monkeypatch.setattr(
        api.queue,
        "get_queue_state",
        AsyncMock(
            side_effect=ConnectionError(
                "PRIVATE CONNECTION ERROR"
            )
        ),
    )

    response = client.get(
        "/api/coding-battle/queue"
    )

    assert response.status_code == 503
    assert "PRIVATE" not in response.text


def test_disabled_service():
    application = FastAPI()

    application.include_router(api.router)

    application.dependency_overrides[
        api.get_current_member_id
    ] = lambda: 1

    with TestClient(application) as client:
        response = client.get(
            "/api/coding-battle/queue"
        )

    assert response.status_code == 503
