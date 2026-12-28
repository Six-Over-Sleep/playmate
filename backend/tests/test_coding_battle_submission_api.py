from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routers import coding_battle_submission as api


BASE = "/api/coding-battle/matches/500/submissions"
ORIGIN = {"Origin": "http://localhost:5173"}

REPORT = {
    "results": [
        {
            "case_index": 0,
            "status": "ok",
            "stdout": "123",
        }
    ]
}


@pytest.fixture
def environment(monkeypatch):
    monkeypatch.setenv(
        "FRONTEND_ORIGINS",
        "http://localhost:5173",
    )

    app = FastAPI()
    app.include_router(api.router)

    service = Mock()
    service.notify_members = AsyncMock()

    app.dependency_overrides[
        api.get_current_member_id
    ] = lambda: 10

    app.dependency_overrides[
        api.get_service
    ] = lambda: service

    with TestClient(app) as client:
        yield client, service


def test_submit(environment, monkeypatch):
    client, service = environment

    identifier = str(uuid4())

    operation = Mock(return_value=(
        {
            "submission_id": "100",
            "judge_status": "QUEUED",
            "remaining_attempts": 2,
            "cases": [
                {"case_index": 0, "input": "123"},
            ],
        },
        ["10", "20"],
    ))

    monkeypatch.setattr(
        api.repo, "submit_code", operation
    )

    response = client.post(
        BASE,
        headers=ORIGIN,
        json={
            "request_id": identifier,
            "code": "print(123)",
        },
    )

    assert response.status_code == 200
    assert response.json()["remaining_attempts"] == 2

    operation.assert_called_once_with(
        500, 10, identifier, "print(123)"
    )

    service.notify_members.assert_awaited_once_with(
        ["10", "20"]
    )


def test_get_submission(environment, monkeypatch):
    client, service = environment

    operation = Mock(return_value=(
        {"judge_status": "QUEUED"},
        [],
    ))

    monkeypatch.setattr(
        api.repo, "read_submission", operation
    )

    response = client.get(BASE + "/100")

    assert response.status_code == 200

    operation.assert_called_once_with(
        500, 10, 100
    )

    service.notify_members.assert_not_awaited()


def test_report(environment, monkeypatch):
    client, service = environment

    operation = Mock(return_value=(
        {
            "judge_status": "ACCEPTED",
            "remaining_attempts": 2,
        },
        ["10", "20"],
    ))

    monkeypatch.setattr(
        api.repo, "save_judge_report", operation
    )

    response = client.post(
        BASE + "/100/report",
        headers=ORIGIN,
        json=REPORT,
    )

    assert response.status_code == 200
    assert response.json()["judge_status"] == "ACCEPTED"

    args = operation.call_args.args

    assert args[:3] == (500, 10, 100)
    assert args[3].results[0].stdout == "123"

    service.notify_members.assert_awaited_once()


def test_invalid_origin(environment):
    client, _ = environment

    response = client.post(
        BASE + "/100/report",
        json=REPORT,
    )

    assert response.status_code == 403


@pytest.mark.parametrize(
    "payload",
    [
        {"code": "print(1)"},
        {
            "request_id": "invalid",
            "code": "print(1)",
        },
        {
            "request_id": str(uuid4()),
            "code": "print(1)",
            "member_id": 999,
        },
        {
            "request_id": str(uuid4()),
            "code": "   ",
        },
    ],
)
def test_invalid_submission(environment, payload):
    client, _ = environment

    response = client.post(
        BASE,
        headers=ORIGIN,
        json=payload,
    )

    assert response.status_code == 422


def test_client_cannot_choose_verdict(environment):
    client, _ = environment

    response = client.post(
        BASE + "/100/report",
        headers=ORIGIN,
        json={
            **REPORT,
            "judge_status": "ACCEPTED",
        },
    )

    assert response.status_code == 422


def test_nonparticipant(environment, monkeypatch):
    client, _ = environment

    monkeypatch.setattr(
        api.repo,
        "read_submission",
        Mock(
            side_effect=api.repo.SubmissionNotFound()
        ),
    )

    assert client.get(BASE + "/100").status_code == 404


@pytest.mark.parametrize(
    "error,status",
    [
        ("ATTEMPTS_EXHAUSTED", 409),
        ("DEADLINE_EXCEEDED", 409),
        ("SUBMISSION_PENDING", 409),
        ("SUBMISSION_TOO_FREQUENT", 429),
    ],
)
def test_policy_rejection(
    environment,
    monkeypatch,
    error,
    status,
):
    client, service = environment

    monkeypatch.setattr(
        api.repo,
        "submit_code",
        Mock(
            side_effect=api.repo.SubmissionConflict(error)
        ),
    )

    response = client.post(
        BASE,
        headers=ORIGIN,
        json={
            "request_id": str(uuid4()),
            "code": "print(1)",
        },
    )

    assert response.status_code == status
    assert response.json()["detail"] == error

    service.notify_members.assert_not_awaited()


def test_oversized_body(environment):
    client, _ = environment

    response = client.post(
        BASE,
        headers={
            **ORIGIN,
            "Content-Type": "application/json",
        },
        content=b"x" * (api.MAX_SUBMISSION_BODY + 1),
    )

    assert response.status_code == 413


def test_stdout_byte_limit(environment):
    client, _ = environment

    response = client.post(
        BASE + "/100/report",
        headers=ORIGIN,
        json={
            "results": [
                {
                    "case_index": 0,
                    "status": "ok",
                    "stdout": "가" * 20000,
                }
            ]
        },
    )

    assert response.status_code == 422


def test_internal_error_is_hidden(
    environment,
    monkeypatch,
):
    client, _ = environment

    monkeypatch.setattr(
        api.repo,
        "read_submission",
        Mock(
            side_effect=RuntimeError(
                "PRIVATE DATABASE ERROR"
            )
        ),
    )

    response = client.get(BASE + "/100")

    assert response.status_code == 503
    assert "PRIVATE" not in response.text
