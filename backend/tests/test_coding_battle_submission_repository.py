from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.repositories import (
    coding_battle_submission_repository as repo,
)


NOW = datetime.now(timezone.utc)


def match(**changes):
    return {
        "status": "RUNNING",
        "started_at": NOW - timedelta(seconds=10),
        "deadline_at": NOW + timedelta(seconds=170),
        **changes,
    }


def summary(**changes):
    return {
        "total": 0,
        "charged": 0,
        "pending": 0,
        "accepted": 0,
        "last_attempt_no": 0,
        "last_submitted_at": None,
        **changes,
    }


def test_valid_source_code():
    identifier = str(uuid4())

    request_id, payload = repo.validate_submission(
        identifier,
        "print(1)",
    )

    assert request_id == identifier

    assert payload == {
        "source_code": "print(1)",
        "language": "python",
    }


@pytest.mark.parametrize(
    "code",
    [
        "",
        "   ",
        None,
        True,
        "x" * 30001,
        "print(1)\x00",
        "가" * 25000,
    ],
)
def test_invalid_source_code(code):
    with pytest.raises(ValueError):
        repo.validate_submission(
            str(uuid4()),
            code,
        )


def test_invalid_request_id():
    with pytest.raises(ValueError):
        repo.validate_submission(
            "invalid",
            "print(1)",
        )


@pytest.mark.parametrize(
    "charged,pending,expected",
    [
        (0, 0, 3),
        (0, 1, 2),
        (1, 0, 2),
        (2, 0, 1),
        (2, 1, 0),
        (3, 0, 0),
    ],
)
def test_remaining_attempts(
    charged,
    pending,
    expected,
):
    assert repo.remaining_attempts(
        summary(
            charged=charged,
            pending=pending,
        )
    ) == expected


def test_new_submission_allowed():
    repo.validate_new_submission(
        match(),
        summary(),
        NOW,
    )


@pytest.mark.parametrize(
    "match_changes,summary_changes,error",
    [
        (
            {"status": "WAITING"},
            {},
            "MATCH_NOT_RUNNING",
        ),
        (
            {"started_at": NOW + timedelta(seconds=1)},
            {},
            "MATCH_NOT_STARTED",
        ),
        (
            {"deadline_at": NOW},
            {},
            "DEADLINE_EXCEEDED",
        ),
        (
            {},
            {"pending": 1},
            "SUBMISSION_PENDING",
        ),
        (
            {},
            {"charged": 3},
            "ATTEMPTS_EXHAUSTED",
        ),
        (
            {},
            {"accepted": 1},
            "ALREADY_ACCEPTED",
        ),
        (
            {},
            {"total": 9},
            "SUBMISSION_LIMIT_REACHED",
        ),
        (
            {},
            {"last_submitted_at": NOW},
            "SUBMISSION_TOO_FREQUENT",
        ),
    ],
)
def test_submission_rejected(
    match_changes,
    summary_changes,
    error,
):
    with pytest.raises(
        repo.SubmissionConflict,
        match=error,
    ):
        repo.validate_new_submission(
            match(**match_changes),
            summary(**summary_changes),
            NOW,
        )


def test_start_boundary():
    repo.validate_new_submission(
        match(started_at=NOW),
        summary(),
        NOW,
    )


def test_cooldown_boundary():
    repo.validate_new_submission(
        match(),
        summary(
            last_submitted_at=(
                NOW - timedelta(seconds=2)
            ),
        ),
        NOW,
    )


def test_system_errors_do_not_charge():
    assert "SYSTEM_ERROR" not in repo.CHARGED_STATUSES
    assert "CANCELLED" not in repo.CHARGED_STATUSES

    assert repo.remaining_attempts(
        summary(total=5)
    ) == 3


def test_existing_request_same_payload():
    repo.validate_existing_request(
        {
            "match_id": 500,
            "source_code": "print(1)",
            "accepted_seq": 1,
            "judge_status": "QUEUED",
        },
        500,
        "print(1)",
    )


def test_existing_request_changed_code():
    with pytest.raises(
        repo.SubmissionConflict,
        match="IDEMPOTENCY_CONFLICT",
    ):
        repo.validate_existing_request(
            {
                "match_id": 500,
                "source_code": "print(1)",
                "accepted_seq": 1,
                "judge_status": "QUEUED",
            },
            500,
            "print(2)",
        )


def test_existing_request_other_match():
    with pytest.raises(
        repo.SubmissionConflict,
        match="IDEMPOTENCY_CONFLICT",
    ):
        repo.validate_existing_request(
            {
                "match_id": 500,
                "source_code": "print(1)",
                "accepted_seq": 1,
                "judge_status": "QUEUED",
            },
            501,
            "print(1)",
        )


def test_pending_expiration():
    cursor = Mock()
    cursor.rowcount = 2

    assert repo.expire_pending(
        cursor,
        500,
        NOW,
    ) == 2

    query, parameters = cursor.execute.call_args.args

    assert "SYSTEM_ERROR" in query

    assert parameters == (
        500,
        NOW - timedelta(seconds=210),
    )


def test_submission_response_inputs_only(monkeypatch):
    build_inputs = Mock(return_value=[
        {"case_index": 0, "input": "1"},
    ])

    monkeypatch.setattr(
        repo,
        "build_judge_inputs",
        build_inputs,
    )

    result = repo.build_submission_response(
        {
            "attempt_id": 10,
            "request_id": uuid4(),
            "match_id": 500,
            "accepted_seq": 1,
            "attempt_no": 1,
            "judge_status": "QUEUED",
            "submitted_at": NOW,
            "source_code": "PRIVATE CODE",
        },
        summary(pending=1),
        {"answer_key": "SECRET"},
    )

    assert result["submission_id"] == "10"
    assert result["remaining_attempts"] == 2
    assert result["pending"] is True

    assert result["cases"] == [
        {"case_index": 0, "input": "1"},
    ]

    assert "source_code" not in result
    assert "answer_key" not in result
    assert "output" not in result["cases"][0]


def test_finalized_submission_has_no_cases(monkeypatch):
    build_inputs = Mock()

    monkeypatch.setattr(
        repo,
        "build_judge_inputs",
        build_inputs,
    )

    result = repo.build_submission_response(
        {
            "attempt_id": 10,
            "request_id": uuid4(),
            "match_id": 500,
            "accepted_seq": 1,
            "attempt_no": 1,
            "judge_status": "WRONG_ANSWER",
            "submitted_at": NOW,
        },
        summary(charged=1),
        {},
    )

    assert result["pending"] is False
    assert result["remaining_attempts"] == 2
    assert result["cases"] == []

    build_inputs.assert_not_called()
