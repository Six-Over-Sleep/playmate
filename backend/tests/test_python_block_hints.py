import json
from collections import Counter
import shutil
from datetime import datetime, timedelta, timezone

import pytest

from app.main import app
from app.python_block import hint_bank as hints
from app.python_block.bank import get_bank
from app.python_block.grader import issue_problem, to_snapshot
from app.services import python_block_service as service


URL = "/api/gamezone/python-block/runs/1/hints"


@pytest.fixture(autouse=True)
def reset():
    hints.clear_cache()
    service.LIMITER.reset()
    yield
    hints.clear_cache()
    service.LIMITER.reset()


def test_active_bank_and_full_gate():
    index = hints.load_hints(require_all=True)
    active = [p for p in get_bank().problems.values() if p.active]
    assert Counter(p.difficulty for p in active) == {"EASY": 400, "NORMAL": 350, "HARD": 250}
    assert set(index.entries) == {(p.id, p.version, p.content_hash) for p in active}
    assert len(index.entries) == 1000
    assert sum(len(h.texts) for h in index.entries.values()) == 2000
    assert hints.load_hints() == index
    assert hints.get_hints() is hints.get_hints()
    first = hints.get_hints()
    hints.clear_cache()
    assert hints.get_hints() is not first


@pytest.fixture
def files(tmp_path):
    root = tmp_path / "hints"
    shutil.copytree(hints.ROOT, root)
    path = sorted((root / "easy").glob("*.json"))[0]
    return root, path, json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("field,value", [
    ("problem_id", "pb-9999"), ("problem_id", []), ("problem_version", True),
    ("problem_version", 2), ("problem_hash", "0" * 64), ("hint_version", 0),
    ("hint_version", True), ("levels", []), ("levels", None), ("unknown", 1),
    ("level", True), ("level", 2), ("text", " "), ("text", 4), ("text", "가" * 121),
    ("text", "a\nb"), ("text", "<script>"), ("missing", None),
])
def test_isolate_bad_record(files, field, value):
    root, path, doc = files
    row = doc["hints"][0]
    if field == "missing":
        del row["problem_hash"]
    elif field in ("level", "text"):
        row["levels"][0][field] = value
    else:
        row[field] = value
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError):
        hints.load_hints(root)
    result = hints.load_hints(root, strict=False)
    assert result.errors and len(result.entries) == 999


@pytest.mark.parametrize("bad", ['{"schema_version":1,"schema_version":1}', '{', 'null', None, False])
def test_document_failure(files, bad):
    root, path, doc = files
    if bad is None:
        path.unlink()
    elif bad is False:
        doc["schema_version"] = True
        path.write_text(json.dumps(doc), encoding="utf-8")
    else:
        path.write_text(bad, encoding="utf-8")
    remaining = hints.load_hints(root, strict=False)
    lost = {row["problem_id"] for row in doc["hints"]}
    assert {key[0] for key in remaining.entries} == {key[0] for key in hints.get_hints().entries} - lost
    with pytest.raises(ValueError):
        hints.load_hints(root)


def test_missing_record(files):
    root, path, doc = files
    removed = doc["hints"].pop()
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match="missing 1:"):
        hints.load_hints(root, require_all=True)
    partial = hints.load_hints(root, strict=False)
    assert len(partial.entries) == 999
    assert removed["problem_id"] not in {key[0] for key in partial.entries}


def test_duplicate_disables_both(files):
    root, path, doc = files
    doc["hints"] = doc["hints"][:1]
    doc["hints"][0]["hint_version"] += 1
    path.with_name("duplicate.json").write_text(json.dumps(doc), encoding="utf-8")
    result = hints.load_hints(root, strict=False)
    assert len(result.entries) == 999
    assert "duplicate" in str(result.errors)


def test_failed_load_cached_without_sensitive_log(monkeypatch, caplog):
    def broken(**kwargs):
        raise OSError("private text")

    monkeypatch.setattr(hints, "load_hints", broken)
    result = hints.get_hints()
    assert not result.entries and result is hints.get_hints()
    assert "OSError" in caplog.text and "private text" not in caplog.text


def test_hint_window_and_capacity(monkeypatch):
    now = [10.0]
    monkeypatch.setattr(service.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(service, "HINT_MEMBER_LIMIT", 2)
    for _ in range(20):
        service._limit("hint", 1)
    with pytest.raises(service.PythonBlockError, match="요청"):
        service._limit("hint", 1)
    service._limit("hint", 2)
    for bucket in ("read", "start", "submit", "abandon"):
        service._limit(bucket, 1)
    with pytest.raises(service.PythonBlockError):
        service._limit("hint", 3)
    now[0] += 60
    service._limit("hint", 3)
    service._limit("hint", 1)
    assert len(service.LIMITER._hint_hits) == 2


def test_auth_and_invalid_query_no_cache(client, monkeypatch):
    monkeypatch.setattr(service, "get_hint", lambda *args: pytest.fail("unexpected service call"))
    for query in ("", "?level=0", "?level=3", "?level=01", "?level=true", "?level=1&level=2"):
        response = client.get(URL + query)
        assert response.status_code == 422
        assert response.headers["cache-control"] == "no-store"
    app.dependency_overrides.clear()
    response = client.get(URL + "?level=1")
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"


def test_only_selected_fields_and_server_identity(client, monkeypatch):
    def handler(member_id, run_id, level):
        assert (member_id, run_id, level) == (1, 1, 2)
        return {"run_id": 1, "level": 2, "text": "개념", "answers": ["hidden"], "snapshot": {}}

    monkeypatch.setattr(service, "get_hint", handler)
    response = client.get(URL + "?level=2&member_id=2&mode=PRACTICE&problem_id=pb-0001")
    assert response.json() == {"run_id": 1, "level": 2, "text": "개념"}
    assert response.headers["pragma"] == "no-cache"


@pytest.mark.parametrize("column", ["problem_hash", "problem_version", "problem_id"])
def test_snapshot_corruption(monkeypatch, column):
    p = get_bank().get("pb-0103")
    row = dict(match_id=1, run_status="RUNNING", is_ranked=False, difficulty=p.difficulty,
               deadline_at=datetime.now(timezone.utc) + timedelta(seconds=60),
               problem_id=p.id, problem_hash=p.content_hash, problem_version=p.version,
               snapshot=to_snapshot(issue_problem(p)))
    row[column] = None
    monkeypatch.setattr(service.repo, "lock_run", lambda *args: row)
    monkeypatch.setattr(service.repo, "db_now", lambda cursor: datetime.now(timezone.utc))
    with pytest.raises(service.PythonBlockError) as exc:
        service._hint_tx(None, 1, 1, 1, hints.get_hints())
    assert exc.value.code == "RUN_DATA_INVALID"
