from unittest.mock import Mock

import pytest

from app.repositories import coding_battle_repository as repo
from app.services import coding_battle_service as service


@pytest.fixture
def snapshot():
    return {
        "rules": {
            "max_submissions": 3,
        },
        "problem": {
            "question_id": 100,
            "difficulty": 1,
            "prompt": "두 정수의 합을 출력하세요.",
            "public_payload": {
                "title": "두 정수의 합",
                "input_description": "두 정수",
                "output_description": "정수의 합",
                "constraints": "-1000 <= A, B <= 1000",
                "starter_code": "# write code",
                "public_tests": [
                    {
                        "input": "3 5",
                        "output": "8",
                    }
                ],
            },
            "answer_key": {
                "solution_code": "SECRET_SOLUTION",
                "explanation": "SECRET_EXPLANATION",
                "hidden_tests": [
                    {
                        "input": "SECRET_INPUT",
                        "output": "SECRET_OUTPUT",
                    }
                ],
            },
            "judge_config": {
                "language": "python",
                "memory_limit_kb": 131072,
            },
        },
    }


@pytest.mark.parametrize(
    ("difficulty", "expected"),
    [
        ("easy", 1),
        ("normal", 3),
        ("hard", 5),
    ],
)
def test_difficulty_mapping(difficulty, expected):
    cursor = Mock()
    cursor.fetchone.return_value = None

    repo.select_random_problem(cursor, difficulty)

    sql, parameters = cursor.execute.call_args.args

    assert parameters == (expected,)
    assert "ORDER BY RANDOM()" in sql
    assert "LIMIT 1" in sql


@pytest.mark.parametrize(
    "difficulty",
    ["invalid", "", None, 1, True, []],
)
def test_invalid_difficulty(difficulty):
    cursor = Mock()

    with pytest.raises(ValueError):
        repo.select_random_problem(cursor, difficulty)

    cursor.execute.assert_not_called()


def test_published_questions_only():
    cursor = Mock()
    cursor.fetchone.return_value = None

    repo.select_random_problem(cursor, "easy")

    sql = cursor.execute.call_args.args[0]

    assert "g.status = 'PUBLISHED'" in sql
    assert "q.status = 'PUBLISHED'" in sql
    assert "g.slug = 'code-challenge'" in sql
    assert "'DUEL' = ANY(g.supported_modes)" in sql


def test_random_problem_returns_snapshot(snapshot):
    cursor = Mock()
    cursor.fetchone.return_value = {
        "game_id": 7,
        "rules_snapshot": snapshot,
    }

    result = repo.select_random_problem(cursor, "easy")

    assert result["game_id"] == 7
    assert result["rules_snapshot"] == snapshot


def test_no_available_problem():
    cursor = Mock()
    cursor.fetchone.return_value = None

    assert repo.select_random_problem(cursor, "easy") is None

    with pytest.raises(LookupError):
        service.prepare_match_problem(cursor, "easy")


def test_public_problem_fields(snapshot):
    result = service.build_public_problem(snapshot).model_dump()

    assert result["question_id"] == 100
    assert result["difficulty"] == "easy"
    assert result["title"] == "두 정수의 합"
    assert result["public_tests"] == [
        {"input": "3 5", "output": "8"}
    ]


def test_private_fields_not_exposed(snapshot):
    result = service.build_public_problem(snapshot)

    data = result.model_dump()
    serialized = result.model_dump_json()

    for key in (
        "answer_key",
        "solution_code",
        "explanation",
        "hidden_tests",
        "judge_config",
        "rules_snapshot",
        "rules",
    ):
        assert key not in data

    assert "SECRET_" not in serialized


def test_unexpected_payload_fields_not_exposed(snapshot):
    payload = snapshot["problem"]["public_payload"]

    payload["hidden_tests"] = "SECRET_HIDDEN"
    payload["solution_code"] = "SECRET_CODE"

    payload["public_tests"][0]["answer_key"] = "SECRET_NESTED"

    result = service.build_public_problem(snapshot)

    assert "SECRET_" not in result.model_dump_json()


def test_public_conversion_preserves_private_snapshot(snapshot):
    service.build_public_problem(snapshot)

    assert (
        snapshot["problem"]["answer_key"]["solution_code"]
        == "SECRET_SOLUTION"
    )