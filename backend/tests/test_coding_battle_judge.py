import pytest
from pydantic import ValidationError

from app.services.coding_battle_judge import (
    BrowserJudgeReport,
    build_judge_inputs,
    evaluate_browser_results,
    normalize_output,
)


@pytest.fixture
def snapshot():
    cases = [
        {
            "input": f"{i} {i}",
            "output": str(i * 2),
        }
        for i in range(7)
    ]

    return {
        "problem": {
            "difficulty": 1,
            "public_payload": {
                "public_tests": cases[:2],
            },
            "answer_key": {
                "hidden_tests": cases[2:],
                "solution_code": "SECRET_CODE",
                "explanation": "SECRET_EXPLANATION",
            },
        },
    }


@pytest.fixture
def results():
    return [
        {
            "case_index": i,
            "status": "ok",
            "stdout": f"{i * 2}\n",
        }
        for i in range(7)
    ]


def evaluate(snapshot, results):
    return evaluate_browser_results(
        snapshot,
        BrowserJudgeReport(results=results),
    )


def test_inputs_only(snapshot):
    inputs = build_judge_inputs(snapshot)

    assert len(inputs) == 7

    for case in inputs:
        assert set(case) == {
            "case_index",
            "input",
        }

    assert "SECRET" not in str(inputs)


@pytest.mark.parametrize(
    "difficulty,public_count,hidden_count",
    [
        (1, 2, 5),
        (3, 3, 7),
        (5, 3, 10),
    ],
)
def test_difficulty_counts(
    difficulty,
    public_count,
    hidden_count,
):
    case = {
        "input": "1",
        "output": "1",
    }

    snapshot = {
        "problem": {
            "difficulty": difficulty,
            "public_payload": {
                "public_tests": [case] * public_count,
            },
            "answer_key": {
                "hidden_tests": [case] * hidden_count,
            },
        },
    }

    assert len(build_judge_inputs(snapshot)) == (
        public_count + hidden_count
    )


def test_accepted(snapshot, results):
    result = evaluate(snapshot, results)

    assert result["judge_status"] == "ACCEPTED"
    assert result["is_correct"] is True
    assert result["passed_count"] == 7
    assert result["charge_attempt"] is True


def test_wrong_answer(snapshot, results):
    results[3]["stdout"] = "999"

    result = evaluate(snapshot, results)

    assert result["judge_status"] == "WRONG_ANSWER"
    assert result["is_correct"] is False
    assert result["passed_count"] == 6


@pytest.mark.parametrize(
    "runner_status,judge_status",
    [
        ("syntax_error", "SYNTAX_ERROR"),
        ("runtime_error", "RUNTIME_ERROR"),
        ("timeout", "TIME_LIMIT"),
        ("output_limit", "OUTPUT_LIMIT"),
    ],
)
def test_execution_failure(
    snapshot,
    results,
    runner_status,
    judge_status,
):
    results[0]["status"] = runner_status

    result = evaluate(snapshot, results)

    assert result["judge_status"] == judge_status
    assert result["charge_attempt"] is True


@pytest.mark.parametrize(
    "status",
    [
        "init_timeout",
        "init_error",
        "worker_error",
        "invalid_input",
        "cancelled",
    ],
)
def test_system_failure_not_charged(
    snapshot,
    results,
    status,
):
    results[0]["status"] = status

    result = evaluate(snapshot, results)

    assert result["charge_attempt"] is False
    assert result["is_correct"] is None


def test_missing_case(snapshot, results):
    with pytest.raises(ValueError):
        evaluate(snapshot, results[:-1])


def test_duplicate_index(snapshot, results):
    results[1]["case_index"] = 0

    with pytest.raises(ValueError):
        evaluate(snapshot, results)


def test_wrong_order(snapshot, results):
    with pytest.raises(ValueError):
        evaluate(snapshot, results[::-1])


def test_fake_pass_field_rejected(results):
    results[0]["passed"] = True

    with pytest.raises(ValidationError):
        BrowserJudgeReport(results=results)


def test_invalid_status_rejected(results):
    results[0]["status"] = "ACCEPTED"

    with pytest.raises(ValidationError):
        BrowserJudgeReport(results=results)


def test_output_limit(results):
    results[0]["stdout"] = "a" * 32769

    with pytest.raises(ValidationError):
        BrowserJudgeReport(results=results)


def test_invalid_snapshot(snapshot):
    snapshot["problem"]["answer_key"][
        "hidden_tests"
    ] = []

    with pytest.raises(ValueError):
        build_judge_inputs(snapshot)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("8\n", "8"),
        ("8\r\n", "8"),
        ("8   \n", "8"),
        ("1\r\n2\n", "1\n2"),
        (" 8", " 8"),
        ("1  2", "1  2"),
    ],
)
def test_output_normalization(raw, expected):
    assert normalize_output(raw) == expected