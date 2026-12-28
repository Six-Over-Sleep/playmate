"""Request and problem contract tests; never connect to a shared DB."""
from collections import Counter

import pytest
from fastapi import HTTPException

from app.core import typing_bank as bank
from app.services import typing_service as service


def payload(problem=None, **changes):
    problem = problem or next(iter(bank.PROBLEMS.values()))
    return dict(problem_id=problem["id"], version=problem["version"],
                difficulty=problem["difficulty"], code=problem["code"], pasted=False) | changes


def test_all_30_shared_examples_have_unique_permanent_ids_and_valid_python():
    assert Counter(p["difficulty"] for p in bank.PROBLEMS.values()) == {d: 10 for d in bank.DIFFICULTIES}
    assert len(bank.PROBLEMS) == 30
    for problem in bank.PROBLEMS.values():
        compile(problem["code"], problem["id"], "exec")
        bank.validate_submission(problem["id"], problem["version"], problem["difficulty"], problem["code"])


@pytest.mark.parametrize("changes", [
    {"problem_id": "missing"}, {"difficulty": "HARD"}, {"code": "print('fake')"},
    {"code": next(iter(bank.PROBLEMS.values()))["code"][:-1]},
    {"code": next(iter(bank.PROBLEMS.values()))["code"] + "\n"},
    {"code": next(iter(bank.PROBLEMS.values()))["code"].replace("\n", "\r\n")},
])
def test_invalid_example_or_inexact_submission_is_rejected_without_db(client, monkeypatch, changes):
    monkeypatch.setattr(service, "db_cursor", lambda **kw: pytest.fail("invalid submission touched DB"))
    assert client.post("/api/gamezone/typing/complete", json=payload(**changes)).status_code == 422


@pytest.mark.parametrize("changes", [
    {"xp": 999}, {"accuracy": 100}, {"member_id": 2}, {"duration": 1},
    {"difficulty": "EXPERT"}, {"code": "x" * (bank.MAX_CODE_LENGTH + 1)},
    {"pasted": "false"}, {"pasted": 0}, {"version": True}, {"version": "1"},
    {"version": 0}, {"problem_id": "x" * 81},
])
def test_request_rejects_untrusted_fields_and_wrong_types(client, changes):
    assert client.post("/api/gamezone/typing/complete", json=payload(**changes)).status_code == 422


def test_paste_declaration_is_required(client):
    body = payload()
    del body["pasted"]
    assert client.post("/api/gamezone/typing/complete", json=body).status_code == 422


def test_stale_problem_version_requires_reload(client):
    assert client.post("/api/gamezone/typing/complete", json=payload(version=2)).status_code == 409


def test_pasted_round_never_touches_xp(client, monkeypatch):
    monkeypatch.setattr(service, "db_cursor", lambda **kw: pytest.fail("pasted round touched DB"))
    result = client.post("/api/gamezone/typing/complete", json=payload(pasted=True))
    assert result.status_code == 200
    assert result.json() == service.response("PASTED")


def test_non_logged_in_requests_are_rejected(client):
    from app.main import app
    app.dependency_overrides.clear()
    assert client.get("/api/gamezone/typing/progress").status_code == 401
    assert client.post("/api/gamezone/typing/complete", json=payload()).status_code == 401
