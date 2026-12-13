"""HTTP contract tests; services are mocked and shared DB is never accessed."""
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from app.core.auth import get_current_member_id
from app.main import app
from backend.app.routers import notification as routes

BASE = "/api/notifications"


@pytest.fixture
def svc(monkeypatch):
    functions = {
        "list_notifications": Mock(return_value={"items": [], "next_cursor": None}),
        "unread_counts": Mock(return_value={"total": 5, "comment": 3, "like": 2}),
        "mark_read": Mock(return_value={"notification_id": 9, "is_read": True}),
        "mark_all_read": Mock(return_value={"updated_count": 5}),
    }
    for name, mock in functions.items():
        monkeypatch.setattr(routes.service, name, mock)
    return functions


def test_list_defaults(client, svc):
    res = client.get(BASE)
    assert res.status_code == 200
    assert res.json() == {"items": [], "next_cursor": None}
    assert res.headers["cache-control"] == "private, no-store"
    svc["list_notifications"].assert_called_once_with(1, "all", 20, None)


@pytest.mark.parametrize("category", ["comment", "like"])
def test_list_filters_session_owner(client, svc, category):
    res = client.get(BASE, params={"category": category, "limit": 50, "cursor": "abc", "member_id": 999})
    assert res.status_code == 200
    svc["list_notifications"].assert_called_once_with(1, category, 50, "abc")


@pytest.mark.parametrize("params", [{"category": "dm"}, {"limit": 0}, {"limit": 51}, {"limit": "abc"}, {"cursor": "a"*161}])
def test_invalid_list_request(client, svc, params):
    assert client.get(BASE, params=params).status_code == 422
    svc["list_notifications"].assert_not_called()


def test_cursor_error_propagates(client, svc):
    svc["list_notifications"].side_effect = HTTPException(422, "bad cursor")
    assert client.get(BASE, params={"cursor": "invalid"}).status_code == 422


def test_response_model_strips_internal_fields(client, svc):
    svc["list_notifications"].return_value = {"items": [{
        "notification_id": 9, "type": "POST_COMMENT", "category": "comment",
        "message": "익명", "preview_text": "댓글", "board_id": 1, "post_id": 2,
        "comment_id": 3, "post_title": "제목", "created_at": "2026-12-10T01:00:00Z",
        "read_at": None, "is_read": False, "actor_member_id": 999,
        "event_key": "private", "receiver_member_id": 1, "nickname": "secret",
    }], "next_cursor": None}
    res = client.get(BASE)
    assert res.status_code == 200
    item = res.json()["items"][0]
    assert item["message"] == "익명"
    assert set(item) == {"notification_id", "type", "category", "message", "preview_text", "board_id", "post_id", "comment_id", "post_title", "created_at", "read_at", "is_read"}


def test_counts(client, svc):
    res = client.get(BASE + "/unread-count")
    assert res.status_code == 200 and res.json() == {"total": 5, "comment": 3, "like": 2}
    assert res.headers["cache-control"] == "private, no-store"
    svc["unread_counts"].assert_called_once_with(1)


def test_read(client, svc):
    res = client.patch(BASE + "/9/read", json={"member_id": 999})
    assert res.status_code == 200 and res.json() == {"notification_id": 9, "is_read": True}
    svc["mark_read"].assert_called_once_with(1, 9)


@pytest.mark.parametrize("ident", ["0", "-1", "abc", str(2**63)])
def test_invalid_id(client, svc, ident):
    assert client.patch(BASE + f"/{ident}/read").status_code == 422
    svc["mark_read"].assert_not_called()


def test_missing_or_foreign_notification(client, svc):
    svc["mark_read"].side_effect = HTTPException(404, "not found")
    assert client.patch(BASE + "/9/read").status_code == 404
    svc["mark_read"].assert_called_once_with(1, 9)


def test_read_all(client, svc):
    res = client.patch(BASE + "/read-all")
    assert res.status_code == 200 and res.json() == {"updated_count": 5}
    svc["mark_all_read"].assert_called_once_with(1)


@pytest.mark.parametrize("method,path", [("GET", ""), ("GET", "/unread-count"), ("PATCH", "/9/read"), ("PATCH", "/read-all")])
def test_auth_required(client, svc, method, path):
    # Restore the real session dependency: no session cookie means 401 before DB access.
    app.dependency_overrides.pop(get_current_member_id, None)
    res = client.request(method, BASE + path)
    assert res.status_code == 401
    for mock in svc.values():
        mock.assert_not_called()


def test_openapi_contains_all_routes():
    paths = app.openapi()["paths"]
    for path, method in [(BASE, "get"), (BASE+"/unread-count", "get"), (BASE+"/{notification_id}/read", "patch"), (BASE+"/read-all", "patch")]:
        assert method in paths[path]
