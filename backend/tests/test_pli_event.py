from contextlib import contextmanager
from unittest.mock import Mock

from app.main import app
from app.routers import pli_event

BASE = "/api/events/pli/home-insight"
HEADERS = {"X-Playmate-Event": "1"}


def mock_cursor(monkeypatch, rows):
    cursor = Mock()
    cursor.fetchone.side_effect = rows

    @contextmanager
    def db_cursor(**kwargs):
        yield cursor

    monkeypatch.setattr(pli_event, "db_cursor", db_cursor)
    changed = Mock()
    monkeypatch.setattr(pli_event, "mark_changed", changed)
    return changed


def test_status(client, monkeypatch):
    mock_cursor(monkeypatch, [{"enabled": True, "claimed": False}])
    response = client.get(BASE)
    assert response.status_code == 200
    assert response.json() == {"enabled": True, "claimed": False}
    assert response.headers["cache-control"] == "no-store"


def test_claim_and_retry(client, monkeypatch):
    changed = mock_cursor(monkeypatch, [{"enabled": True}, {"spot_id": "home-insight"}])
    assert client.post(BASE + "/claim", headers=HEADERS).json() == {"form_url": pli_event.FORM_URL}
    changed.assert_called_once()
    changed = mock_cursor(monkeypatch, [{"enabled": True}, None, {"member_id": 1}])
    assert client.post(BASE + "/claim", headers=HEADERS).status_code == 200
    changed.assert_not_called()


def test_conflicts(client, monkeypatch):
    changed = mock_cursor(monkeypatch, [{"enabled": True}, None, {"member_id": 2}])
    response = client.post(BASE + "/claim", headers=HEADERS)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "ALREADY_FOUND"
    changed.assert_not_called()
    mock_cursor(monkeypatch, [{"enabled": True}, None, None])
    response = client.post(BASE + "/claim", headers=HEADERS)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "MEMBER_LIMIT"


def test_disabled_invalid_and_unauthenticated(client, monkeypatch):
    mock_cursor(monkeypatch, [{"enabled": False}])
    assert client.post(BASE + "/claim", headers=HEADERS).status_code == 409
    assert client.post(BASE + "/claim").status_code == 403
    assert client.get("/api/events/pli/invalid").status_code == 422
    app.dependency_overrides.clear()
    assert client.get(BASE).status_code == 401
