"""FastAPI contract checks using the project's isolated client fixture."""
from unittest.mock import Mock
from uuid import uuid4

from app.main import app
from app.services import solo_record_service as service

BASE = "/api/gamezone/solo-records"


def test_disabled_endpoint_does_not_touch_db(client, monkeypatch):
    monkeypatch.delenv("PLAYMATE_SOLO_RECORDS_ENABLED", raising=False)
    res = client.post(f"{BASE}/maze/runs", json={"request_id": str(uuid4()), "difficulty": "BEGINNER"})
    assert res.status_code == 503 and res.json()["detail"] == "SOLO_RECORDS_DISABLED"
    assert res.headers["cache-control"] == "no-store"


def test_typing_start_passes_only_authenticated_member(client, monkeypatch):
    start = Mock(return_value={"match_id": "11", "status": "RUNNING"})
    monkeypatch.setattr(service, "start_typing", start)
    key = uuid4()
    body = {"request_id": str(key), "difficulty": "EASY", "problem_id": "T01", "version": 1}
    res = client.post(f"{BASE}/typing/runs", json=body)
    assert res.status_code == 200 and res.json()["match_id"] == "11"
    start.assert_called_once_with(1, key, "EASY", "T01", 1)
    assert client.post(f"{BASE}/typing/runs", json=body | {"member_id": 9}).status_code == 422


def test_maze_finish_converts_event_list(client, monkeypatch):
    finish = Mock(return_value={"status": "FINISHED", "outcome": "SUCCESS"})
    monkeypatch.setattr(service, "finish_maze", finish)
    key = uuid4()
    body = {"request_id": str(key), "events": [{"problem_id": "B01", "answer": "+"}]}
    res = client.post(f"{BASE}/maze/runs/12/finish", json=body)
    assert res.status_code == 200
    finish.assert_called_once_with(1, 12, key, [("B01", "+")])
    assert client.post(f"{BASE}/maze/runs/0/finish", json=body).status_code == 422


def test_unauthenticated_user_cannot_start_or_finish(client):
    app.dependency_overrides.clear()
    assert client.post(f"{BASE}/maze/runs", json={"request_id": str(uuid4()), "difficulty": "BEGINNER"}).status_code == 401
    assert client.post(f"{BASE}/typing/runs/1/finish", json={"request_id": str(uuid4()), "code": "x", "pasted": False}).status_code == 401
