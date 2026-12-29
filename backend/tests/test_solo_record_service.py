"""Server judgment, strict payload and transaction orchestration (no external DB)."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core import solo_record_rules as rules
from app.repositories import solo_record_repository as repo
from app.schemas.solo_records import MazeFinish, MazeStart, TypingFinish, TypingStart
from app.services import solo_record_service as service


PROBLEM = {"id": "T01", "difficulty": "EASY", "version": 1, "code": "print(1)\n"}
LEVEL = {
    "segments": [["right", 2], ["down", 2]],
    "problems": [
        {"id": "M01", "steps": 2, "accepted": ["+"], "outcomes": {"+": {"int": 2}, "-": {"int": 0}}},
        {"id": "M02", "steps": 2, "accepted": ["+"], "outcomes": {"+": {"int": 2}, "-": {"err": "ValueError"}}},
    ],
}


def challenge():
    return rules.maze_challenge(LEVEL, 1, 3)


def maze_events(c, answers):
    return [(c["problem_ids"][index], answer) for index, answer in answers]


def test_typing_success_exact_including_newline():
    c = rules.typing_challenge(PROBLEM, "EASY", 1)
    result, details = rules.grade_typing(c, "EASY", PROBLEM, PROBLEM["code"], False)
    assert result.outcome == "SUCCESS" and result.accuracy_pct == Decimal(100)
    assert details == {"practice": False, "correct_chars": len(PROBLEM["code"])}


@pytest.mark.parametrize("code", ["", "print(1)", "print(2)\n"])
def test_typing_wrong_submission_is_failure(code):
    c = rules.typing_challenge(PROBLEM, "EASY", 1)
    result, details = rules.grade_typing(c, "EASY", PROBLEM, code, False)
    assert result.outcome == "FAILURE" and result.accuracy_pct is None
    assert details["correct_chars"] is None


def test_pasted_round_is_practice():
    result, details = rules.grade_typing(rules.typing_challenge(PROBLEM, "EASY", 1), "EASY",
                                        PROBLEM, PROBLEM["code"], True)
    assert result.outcome == "SUCCESS" and details["practice"]


@pytest.mark.parametrize("problem,difficulty,version,error", [
    (None, "EASY", 1, "TYPING_PROBLEM_INVALID"), (PROBLEM, "HARD", 1, "TYPING_PROBLEM_INVALID"),
    (PROBLEM, "EASY", 2, "BANK_CHANGED"),
])
def test_invalid_typing_start(problem, difficulty, version, error):
    with pytest.raises(repo.SoloRecordError, match=error):
        rules.typing_challenge(problem, difficulty, version)


def test_typing_bank_changed_mid_run():
    c = rules.typing_challenge(PROBLEM, "EASY", 1)
    with pytest.raises(repo.SoloRecordError, match="BANK_CHANGED"):
        rules.grade_typing(c, "EASY", PROBLEM | {"code": "new"}, "new", False)


def test_maze_unique_challenges_and_success_after_wrong_answer():
    c = challenge()
    assert len(set(c["problem_ids"])) == 2
    result, details = rules.grade_maze(c, LEVEL, 1, 3, maze_events(c, [(0, "-"), (0, "+"), (1, "+")]))
    assert result.outcome == "SUCCESS"
    assert details == {"practice": False, "wrong_count": 1, "cleared_segments": 2}


def test_maze_failure_only_after_all_hearts_lost():
    c = challenge()
    result, details = rules.grade_maze(c, LEVEL, 1, 3, maze_events(c, [(0, "-")] * 3))
    assert result.outcome == "FAILURE" and details["wrong_count"] == 3


@pytest.mark.parametrize("events,error", [
    ([(0, "+")], "MAZE_NOT_FINISHED"), ([(0, "-")], "MAZE_NOT_FINISHED"),
    ([(1, "+")], "MAZE_SEQUENCE_INVALID"), ([(0, "bad")], "MAZE_ANSWER_INVALID"),
    ([(0, "+"), (1, "+"), (1, "+")], "MAZE_SEQUENCE_INVALID"),
    ([(0, "-")] * 3 + [(0, "+")], "MAZE_SEQUENCE_INVALID"),
])
def test_maze_rejects_invalid_or_nonterminal_history(events, error):
    c = challenge()
    with pytest.raises(repo.SoloRecordError, match=error):
        rules.grade_maze(c, LEVEL, 1, 3, maze_events(c, events))


def test_maze_rejects_version_change():
    c = challenge()
    with pytest.raises(repo.SoloRecordError, match="BANK_CHANGED"):
        rules.grade_maze(c, LEVEL, 2, 3, [])


@pytest.mark.parametrize("schema,payload", [
    (TypingStart, {"difficulty": "EASY", "problem_id": "T01", "version": 1, "member_id": 1}),
    (TypingStart, {"difficulty": "EASY", "problem_id": "T01", "version": True}),
    (TypingFinish, {"code": "x", "pasted": False, "duration_ms": 1}),
    (TypingFinish, {"code": "x", "pasted": "false"}),
    (MazeStart, {"difficulty": "UNKNOWN"}),
    (MazeFinish, {"events": [{"problem_id": "M01", "answer": "+", "success": True}]}),
    (MazeFinish, {"events": [], "xp": 10}),
])
def test_public_schema_rejects_untrusted_input(schema, payload):
    with pytest.raises(ValidationError):
        schema.model_validate({"request_id": str(uuid4()), **payload})


def test_gate_defaults_off(monkeypatch):
    monkeypatch.delenv("PLAYMATE_SOLO_RECORDS_ENABLED", raising=False)
    with pytest.raises(repo.SoloRecordError, match="SOLO_RECORDS_DISABLED"):
        service.require_enabled()
    monkeypatch.setenv("PLAYMATE_SOLO_RECORDS_ENABLED", "1")
    service.require_enabled()


def test_missing_migration_prevents_start():
    cursor = Mock()
    cursor.fetchone.return_value = {"ready": False}
    with pytest.raises(repo.SoloRecordError, match="SOLO_MIGRATION_REQUIRED"):
        service._require_migration(cursor)


def test_start_response_does_not_expose_bank_hash(monkeypatch):
    now = datetime.now(timezone.utc)
    c = challenge()
    cur = Mock()
    cur.fetchone.return_value = {"ready": True}
    monkeypatch.setattr(repo, "start", Mock(return_value={"match_id": 10, "status": "RUNNING", "created": True,
                                                          "rules_snapshot": {"challenge": c, "difficulty": "BEGINNER"},
                                                          "started_at": now, "deadline_at": now + timedelta(minutes=30)}))
    result = service._start_tx(cur, slug="maze", member_id=1, request_id=uuid4(), difficulty="BEGINNER",
                               selection_key="BEGINNER", challenge=c)
    assert result["challenge"]["problem_ids"] == c["problem_ids"]
    assert "bank_hash" not in result["challenge"] and "rules_snapshot" not in result
    assert result["match_id"] == "10"


def orchestration(monkeypatch, outcome="SUCCESS", practice=False, replay=None, expired=False):
    run = {"match_id": 10, "rules_snapshot": {"difficulty": "EASY"}}
    mock_lock = Mock(return_value=run)
    mock_replay = Mock(return_value=replay)
    mock_expire = Mock(return_value=expired)
    finalize = Mock(return_value={"status": "FINISHED"})
    monkeypatch.setattr(repo, "lock_run", mock_lock)
    monkeypatch.setattr(repo, "finish_replay", mock_replay)
    monkeypatch.setattr(repo, "expire_if_due", mock_expire)
    monkeypatch.setattr(repo, "finalize", finalize)
    judge = Mock(return_value=(repo.JudgedResult(outcome), {"practice": practice}))
    award = Mock(return_value={"status": "AWARDED", "earned_xp": 10})
    cursor = Mock()
    result = service._finish_tx(cursor, slug="typing-race", member_id=1, match_id=10, request_id=uuid4(),
                                payload={"code": "x"}, judge=judge, award=award)
    return result, judge, award, finalize, mock_replay, cursor


def test_success_awards_and_finalizes_in_same_cursor(monkeypatch):
    result, judge, award, finalize, replay, cur = orchestration(monkeypatch)
    assert result["status"] == "FINISHED"
    assert award.call_args.args[0] is cur and finalize.call_args.args[0] is cur
    assert finalize.call_args.kwargs["xp_awarded"] == 10
    assert finalize.call_args.kwargs["details"]["reward_status"] == "AWARDED"
    assert replay.call_args.kwargs["request_hash"] == finalize.call_args.kwargs["request_hash"]


@pytest.mark.parametrize("outcome,practice", [("FAILURE", False), ("SUCCESS", True)])
def test_failure_and_practice_do_not_award(monkeypatch, outcome, practice):
    _, judge, award, finalize, _, _ = orchestration(monkeypatch, outcome, practice)
    judge.assert_called_once()
    award.assert_not_called()
    assert finalize.call_args.kwargs["xp_awarded"] == 0


def test_duplicate_finish_skips_grade_and_award(monkeypatch):
    result, judge, award, finalize, _, _ = orchestration(monkeypatch, replay={"status": "FINISHED", "xp_awarded": 10})
    assert result["xp_awarded"] == 10
    for call in (judge, award, finalize): call.assert_not_called()


def test_expiration_skips_grade_and_award(monkeypatch):
    result, judge, award, finalize, _, _ = orchestration(monkeypatch, expired=True)
    assert result == {"status": "EXPIRED", "match_id": "10"}
    for call in (judge, award, finalize): call.assert_not_called()


def test_same_finish_id_different_payload_conflicts():
    cur = Mock()
    cur.fetchone.return_value = {"submission": {"request_hash": "old"}}
    with pytest.raises(repo.SoloRecordError, match="FINISH_REQUEST_CONFLICT"):
        repo.finish_replay(cur, run={"match_id": 10, "status": "FINISHED"}, member_id=1,
                           request_id=uuid4(), request_hash="new")
