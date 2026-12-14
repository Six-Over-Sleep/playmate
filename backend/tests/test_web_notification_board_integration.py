"""Board/web notification transaction wiring; no shared DB access."""
from contextlib import contextmanager
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from app.services import board_service as service


@pytest.fixture
def wiring(monkeypatch):
    events = []
    cursor = object()
    @contextmanager
    def transaction(**kwargs):
        assert kwargs == {"commit": True}
        events.append("begin")
        try:
            yield cursor
        except Exception:
            events.append("rollback")
            raise
        else:
            events.append("commit")
    monkeypatch.setattr(service, "db_cursor", transaction)
    monkeypatch.setattr(service, "_require_board_reader", Mock())
    monkeypatch.setattr(service, "_require_post", Mock())
    monkeypatch.setattr(service, "_require_likeable_comment", Mock(return_value={"author_member_id": 9}))
    monkeypatch.setattr(service.repository, "get_post_author_id", Mock(return_value=9))
    for name in ("get_post_like", "get_comment_like"):
        monkeypatch.setattr(service.repository, name, Mock(side_effect=lambda *a: (events.append("response"), {"ok": True})[1]))
    monkeypatch.setattr(service, "grant_post_like_xp", Mock(side_effect=lambda *a: events.append("xp")))
    return events, cursor


CASES = [
    ("like_post", "create_post_like_notification", (1, 5, 7), True),
    ("unlike_post", "delete_post_like_notification", (1, 5, 7), False),
    ("like_comment", "create_comment_like_notification", (5, 7), False),
    ("unlike_comment", "delete_comment_like_notification", (5, 7), False),
]


@pytest.mark.parametrize("method,notify,args,xp", CASES)
@pytest.mark.parametrize("changed", [True, False])
def test_only_changed_activity_notifies_in_transaction(wiring, monkeypatch, method, notify, args, xp, changed):
    events, cursor = wiring
    mutation = Mock(side_effect=lambda *a: (events.append("mutation"), changed)[1])
    notification = Mock(side_effect=lambda *a: events.append("web"))
    monkeypatch.setattr(service.repository, method, mutation)
    monkeypatch.setattr(service.web_notifications, notify, notification)
    assert getattr(service, method)(*args) == {"ok": True}
    mutation.assert_called_once_with(cursor, 5, 7)
    expected = ["begin", "mutation"]
    if changed:
        if xp:
            expected.append("xp")
        expected.append("web")
        notification.assert_called_once_with(cursor, 5, 7)
    else:
        notification.assert_not_called()
    assert events == expected + ["response", "commit"]


@pytest.mark.parametrize("method,notify,args,xp", CASES)
def test_notification_failure_aborts_activity_transaction(wiring, monkeypatch, method, notify, args, xp):
    events, cursor = wiring
    monkeypatch.setattr(service.repository, method, Mock(return_value=True))
    monkeypatch.setattr(service.web_notifications, notify, Mock(side_effect=RuntimeError("web write failed")))
    with pytest.raises(RuntimeError, match="web write failed"):
        getattr(service, method)(*args)
    assert events[-1] == "rollback"
    assert "commit" not in events and "response" not in events


@pytest.mark.parametrize("method,notify,args,xp", CASES)
def test_activity_failure_never_calls_notification(wiring, monkeypatch, method, notify, args, xp):
    events, cursor = wiring
    monkeypatch.setattr(service.repository, method, Mock(side_effect=RuntimeError("activity failed")))
    notification = Mock()
    monkeypatch.setattr(service.web_notifications, notify, notification)
    with pytest.raises(RuntimeError, match="activity failed"):
        getattr(service, method)(*args)
    notification.assert_not_called()
    assert events == ["begin", "rollback"]


@pytest.mark.parametrize("method,notify,args,xp", [CASES[0], CASES[2]])
def test_self_like_never_creates_notification(wiring, monkeypatch, method, notify, args, xp):
    events, cursor = wiring
    monkeypatch.setattr(service.repository, "get_post_author_id", Mock(return_value=7))
    monkeypatch.setattr(service, "_require_likeable_comment", Mock(return_value={"author_member_id": 7}))
    mutation = Mock()
    notification = Mock()
    monkeypatch.setattr(service.repository, method, mutation)
    monkeypatch.setattr(service.web_notifications, notify, notification)
    with pytest.raises(HTTPException) as exc:
        getattr(service, method)(*args)
    assert exc.value.status_code == 403
    mutation.assert_not_called()
    notification.assert_not_called()
