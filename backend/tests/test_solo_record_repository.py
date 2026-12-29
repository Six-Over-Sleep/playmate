"""Unit contract tests; no shared database connection."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.repositories import solo_record_repository as repo


def run(**changes):
    start = datetime(2026, 12, 29, tzinfo=timezone.utc)
    return {"match_id": 10, "status": "RUNNING", "started_at": start,
            "deadline_at": start + timedelta(minutes=30),
            "db_now": start + timedelta(seconds=12)} | changes


def test_start_rejects_unknown_game_without_db():
    cur = Mock()
    with pytest.raises(repo.SoloRecordError, match="GAME_NOT_SUPPORTED"):
        repo.start(cur, slug="other", member_id=1, request_id=uuid4(),
                   difficulty="EASY", selection_key="a", challenge={})
    cur.execute.assert_not_called()


def test_start_replay_uses_stored_snapshot_without_creating():
    cur = Mock()
    stored = run(rules_snapshot={"difficulty": "EASY", "selection_key": "a"})
    cur.fetchone.side_effect = [{"game_id": 9}, stored]
    result = repo.start(cur, slug="typing-race", member_id=1, request_id=uuid4(),
                        difficulty="EASY", selection_key="a", challenge={"id": "different"})
    assert result["created"] is False
    assert result["rules_snapshot"] == stored["rules_snapshot"]
    assert cur.execute.call_count == 3


def test_reused_start_key_with_changed_selection_is_rejected():
    cur = Mock()
    cur.fetchone.side_effect = [{"game_id": 9}, run(rules_snapshot={"difficulty": "EASY", "selection_key": "a"})]
    with pytest.raises(repo.SoloRecordError, match="START_REQUEST_CONFLICT"):
        repo.start(cur, slug="typing-race", member_id=1, request_id=uuid4(),
                   difficulty="HARD", selection_key="b", challenge={})


def test_lock_denies_unknown_or_other_members_run():
    cur = Mock()
    cur.fetchone.return_value = None
    with pytest.raises(repo.SoloRecordError, match="RUN_NOT_FOUND") as exc:
        repo.lock_run(cur, slug="maze", member_id=2, match_id=10)
    assert exc.value.status == 404
    assert cur.execute.call_args.args[1] == (2, 10, 2, "maze")


def test_finish_uses_server_duration_and_excludes_legacy_rank():
    cur = Mock(rowcount=1)
    result = repo.finalize(cur, run=run(), member_id=1, request_id=uuid4(),
                           result=repo.JudgedResult("SUCCESS", Decimal("100")), xp_awarded=0)
    assert result["duration_ms"] == 12000
    assert result["outcome"] == "SUCCESS"
    assert result["xp_awarded"] == 0
    assert "is_valid = FALSE" in cur.execute.call_args_list[1].args[0]
    assert cur.execute.call_count == 3


def test_finish_replay_returns_same_award():
    cur = Mock()
    cur.fetchone.return_value = {"submission": {"outcome": "SUCCESS", "xp_awarded": 10},
                                 "duration_ms": 12000, "accuracy_pct": Decimal("100")}
    result = repo.finish_replay(cur, run=run(status="FINISHED"), member_id=1, request_id=uuid4())
    assert result["xp_awarded"] == 10
    assert result["match_id"] == "10"


def test_expiration_is_explicit_and_does_not_finalize_as_success():
    cur = Mock()
    expired = run(db_now=run()["deadline_at"])
    assert repo.expire_if_due(cur, run=expired, member_id=1)
    with pytest.raises(repo.SoloRecordError, match="RUN_NOT_ACTIVE"):
        repo.finalize(cur, run=expired, member_id=1, request_id=uuid4(),
                      result=repo.JudgedResult("SUCCESS"))
    assert cur.execute.call_count == 2


@pytest.mark.parametrize("accuracy", [Decimal("NaN"), Decimal("Infinity"), Decimal("-1"), Decimal("101")])
def test_invalid_accuracy_is_rejected(accuracy):
    with pytest.raises(ValueError, match="Invalid accuracy"):
        repo.JudgedResult("SUCCESS", accuracy)


def test_failure_cannot_award_xp():
    cur = Mock()
    with pytest.raises(ValueError, match="Invalid XP award"):
        repo.finalize(cur, run=run(), member_id=1, request_id=uuid4(),
                      result=repo.JudgedResult("FAILURE"), xp_awarded=10)
    cur.execute.assert_not_called()


def test_new_run_replaces_previous_run_and_preserves_affiliation():
    cur = Mock()
    cur.fetchone.side_effect = [{"game_id": 9}, None, {"cohort_id": 4}, run()]
    cur.fetchall.return_value = [{"match_id": 8}]
    result = repo.start(cur, slug="typing-race", member_id=1, request_id=uuid4(),
                        difficulty="EASY", selection_key="a", challenge={"id": "a"})
    assert result["created"] is True
    assert cur.execute.call_args.args[1] == (10, 1, 4)
    assert "player_status = 'LEFT'" in cur.execute.call_args_list[5].args[0]


def test_already_finished_different_request_cannot_create_second_result():
    cur = Mock()
    cur.fetchone.return_value = None
    with pytest.raises(repo.SoloRecordError, match="RUN_ALREADY_FINISHED"):
        repo.finish_replay(cur, run=run(status="FINISHED"), member_id=1, request_id=uuid4())


def test_finalize_conflict_must_rollback():
    from unittest.mock import PropertyMock

    cur = Mock()
    type(cur).rowcount = PropertyMock(side_effect=[1, 0])
    with pytest.raises(repo.SoloRecordError, match="PLAYER_FINALIZATION_CONFLICT"):
        repo.finalize(cur, run=run(), member_id=1, request_id=uuid4(),
                      result=repo.JudgedResult("SUCCESS"))
    assert cur.execute.call_count == 2


def test_finish_request_reused_in_other_match_must_rollback():
    cur = Mock(rowcount=0)
    with pytest.raises(repo.SoloRecordError, match="FINISH_REQUEST_CONFLICT"):
        repo.finalize(cur, run=run(), member_id=1, request_id=uuid4(),
                      result=repo.JudgedResult("SUCCESS"))
    assert cur.execute.call_count == 1
