"""Use the existing disposable PB082 template, never the application database."""
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from app.python_block import hint_bank
from app.services import python_block_service as service
from backend.tests.integration.test_postgres_python_block_api import (
    Api, answer_order, connect, full_template, insert_started_run, member, new_member, pb,
    query, run_row, wrong_order, xp_rows,
)


def practice(db, owner, seconds=1, problem="pb-0103"):
    return insert_started_run(db, owner, seconds_ago=seconds, problem_id=problem, is_ranked=False)


def hint(api, rid, level=1):
    response = api.get(f"/runs/{rid}/hints?level={level}")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"
    return response


def error(response, status, code):
    assert response.status_code == status
    assert set(response.json()) == {"detail", "code"}
    assert response.json()["code"] == code


def test_scope_and_rate(pb, member):
    api = Api(member)
    rid = insert_started_run(pb, member, seconds_ago=1, problem_id="pb-0103")
    error(api.get(f"/runs/{rid}/hints?level=1&mode=PRACTICE&is_ranked=false"), 403, "HINT_PRACTICE_ONLY")
    error(hint(Api(new_member(pb)), rid), 404, "RUN_NOT_FOUND")
    error(hint(api, rid + 1000), 404, "RUN_NOT_FOUND")
    assert api.request("POST", f"/runs/{rid}/abandon").status_code == 200
    error(hint(api, rid), 409, "RUN_FINISHED")
    retry = api.start(retry_of=rid).json()["run"]
    assert not retry["is_ranked"]
    rid = retry["run_id"]
    service.LIMITER.reset()
    for n in range(20):
        response = hint(api, rid, 2 if n % 2 == 0 else 1)
        assert response.status_code == 200
        assert set(response.json()) == {"run_id", "level", "text"}
    error(hint(api, rid), 429, "RATE_LIMITED")
    assert api.get("/runs/current").status_code == 200
    assert api.submit(rid, answer_order(pb, rid)).json()["correct"]


def test_read_only_and_equivalent_grading(pb, member):
    api = Api(member)
    rid = practice(pb, member)

    def state():
        return (run_row(pb, rid), xp_rows(pb, member),
                query(pb, "SELECT * FROM game_attempts WHERE match_id=%s", (rid,)),
                api.get("/me/records").json()["summary"], api.get("/rankings").json())

    before = state()
    row = before[0]
    record = hint_bank.get_hints().entries[(row["problem_id"], row["problem_version"], row["problem_hash"])]
    for level in (2, 1, 2):
        assert hint(api, rid, level).json() == {
            "run_id": rid, "level": level, "text": record.texts[level - 1],
        }
    assert state() == before
    assert api.submit(rid, answer_order(pb, rid)).json()["correct"]
    error(hint(api, rid), 409, "RUN_FINISHED")
    control = practice(pb, member)
    assert api.submit(control, answer_order(pb, control)).json()["correct"]
    for run in (rid, control):
        row = run_row(pb, run)
        assert (row["run_status"], row["attempts_used"], row["xp_awarded"]) == ("CLEARED", 1, 0)
        assert row["score"] == service.scoring.clear_score(
            remaining_ms=row["remaining_ms_at_clear"], time_limit_ms=row["time_limit_ms"], previous_wrong=0)


def test_missing_failed_and_expired(pb, member, monkeypatch):
    api = Api(member)
    entries = {k: v for k, v in hint_bank.get_hints().entries.items() if k[0] != "pb-0001"}
    assert len(entries) == 999
    monkeypatch.setattr(hint_bank, "_cache", hint_bank.HintBank(entries, ("missing pb-0001",)))
    rid = practice(pb, member, problem="pb-0001")
    before = run_row(pb, rid)
    error(hint(api, rid), 503, "HINT_UNAVAILABLE")
    assert run_row(pb, rid) == before
    order = wrong_order(pb, rid)
    for _ in range(3):
        assert not api.submit(rid, order).json()["correct"]
    assert run_row(pb, rid)["run_status"] == "FAILED"
    error(hint(api, rid), 409, "RUN_FINISHED")
    expired = practice(pb, member, seconds=65)
    error(hint(api, expired), 409, "RUN_EXPIRED")
    error(hint(api, expired), 409, "RUN_FINISHED")
    row = run_row(pb, expired)
    assert (row["run_status"], row["attempts_used"], row["xp_awarded"]) == ("EXPIRED", 0, 0)


def test_deadline_between_checks(pb, member, monkeypatch):
    rid = practice(pb, member)
    deadline = run_row(pb, rid)["deadline_at"]
    clock = iter((deadline - timedelta(microseconds=1), deadline))
    monkeypatch.setattr(service.repo, "db_now", lambda cursor: next(clock))
    error(hint(Api(member), rid), 409, "RUN_EXPIRED")
    assert run_row(pb, rid)["run_status"] == "EXPIRED"


def test_waiting_for_lock_passes_db_deadline(pb, member, monkeypatch):
    rid = practice(pb, member, seconds=56)
    blocker = connect(pb)
    blocker.autocommit = False
    entered = threading.Event()
    lock = service.repo.lock_run

    def track(*args):
        entered.set()
        return lock(*args)

    monkeypatch.setattr(service.repo, "lock_run", track)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            with blocker.cursor() as cursor:
                cursor.execute("SELECT match_id FROM python_block_runs WHERE match_id=%s FOR UPDATE", (rid,))
                pending = pool.submit(service.get_hint, member, rid, 1)
                assert entered.wait(10)
                cursor.execute("SELECT extract(epoch FROM deadline_at-clock_timestamp()) AS left_s "
                               "FROM python_block_runs WHERE match_id=%s", (rid,))
                remaining = float(cursor.fetchone()["left_s"])
                assert 0 < remaining < 5
                time.sleep(remaining + 0.05)
                assert not pending.done()
        finally:
            blocker.close()
        with pytest.raises(service.PythonBlockError) as exc:
            pending.result()
        assert exc.value.code == "RUN_EXPIRED"
    assert run_row(pb, rid)["run_status"] == "EXPIRED"


def test_stale_hint_and_invalid_bank_do_not_stop_play(pb, member, monkeypatch):
    rid = practice(pb, member)
    api = Api(member)
    row = run_row(pb, rid)
    valid = (row["problem_id"], row["problem_version"], row["problem_hash"])
    entry = hint_bank.get_hints().entries[valid]
    for key in ((valid[0], valid[1] + 1, valid[2]), (valid[0], valid[1], "0" * 64)):
        monkeypatch.setattr(hint_bank, "_cache", hint_bank.HintBank({key: entry}, ()))
        error(hint(api, rid), 503, "HINT_UNAVAILABLE")
    monkeypatch.setattr(hint_bank, "_cache", hint_bank.HintBank({}, ("invalid",)))
    error(hint(api, rid), 503, "HINT_UNAVAILABLE")
    assert run_row(pb, rid) == row
    assert api.get("/config").status_code == 200
    assert api.get("/runs/current").json()["run"]["run_id"] == rid
    assert api.submit(rid, answer_order(pb, rid)).json()["correct"]


@pytest.mark.parametrize("finish", ["submit", "abandon"])
@pytest.mark.parametrize("hint_first", [False, True])
def test_serialized_finish(pb, member, monkeypatch, finish, hint_first):
    rid = practice(pb, member)
    order = answer_order(pb, rid)
    lock = service.repo.lock_run
    locked, waiting, release = threading.Event(), threading.Event(), threading.Event()

    def controlled_lock(*args):
        first = not locked.is_set()
        if not first:
            waiting.set()
        row = lock(*args)
        if first:
            locked.set()
            assert release.wait(10)
        return row

    def close():
        if finish == "submit":
            return service.submit(member, rid, str(uuid.uuid4()), order)
        return service.abandon(member, rid)

    monkeypatch.setattr(service.repo, "lock_run", controlled_lock)
    def read():
        return service.get_hint(member, rid, 1)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(read if hint_first else close)
        try:
            assert locked.wait(10)
            second = pool.submit(close if hint_first else read)
            assert waiting.wait(10)
            assert not second.done()
        finally:
            release.set()
        first.result()
        if hint_first:
            second.result()
        else:
            with pytest.raises(service.PythonBlockError) as exc:
                second.result()
            assert exc.value.code == "RUN_FINISHED"
    error(hint(Api(member), rid), 409, "RUN_FINISHED")
    assert run_row(pb, rid)["run_status"] == ("CLEARED" if finish == "submit" else "ABANDONED")
