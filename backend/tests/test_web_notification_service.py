"""Service-level tests with an isolated cursor double; no PostgreSQL connection."""
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from backend.app.services import web_notification_service as service

NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)


def row(kind='POST_COMMENT', ident=10, name='개발자', read_at=None):
    return {'notification_id': ident, 'type': kind, 'display_name': name,
            'preview_text': '댓글 내용', 'board_id': 1, 'post_id': 2,
            'comment_id': None if kind == 'POST_LIKE' else 3, 'post_title': '글',
            'created_at': NOW, 'read_at': read_at,
            'actor_member_id': 999, 'event_key': 'private'}


@pytest.fixture
def db(monkeypatch):
    cursor, modes = Mock(), []

    @contextmanager
    def fake_cursor(**kwargs):
        modes.append(kwargs)
        yield cursor

    monkeypatch.setattr(service, 'db_cursor', fake_cursor)
    return cursor, modes


@pytest.mark.parametrize('kind,name,expected', [
    ('POST_COMMENT', '개발자', '내 게시물에 개발자님이 댓글을 달았습니다.'),
    ('COMMENT_REPLY', '익명', '내 댓글에 익명님이 답글을 달았습니다.'),
    ('POST_LIKE', 'hidden', '내 게시물에 익명님이 좋아요를 눌렀습니다.'),
    ('COMMENT_LIKE', 'hidden', '내 댓글에 익명님이 좋아요를 눌렀습니다.'),
])
def test_display_has_no_actor_id_or_event_key(kind, name, expected):
    item = service._present(row(kind, name=name))
    assert item['message'] == expected and not item['is_read']
    assert 'actor_member_id' not in item and 'event_key' not in item
    assert item['preview_text'] == (None if kind.endswith('LIKE') else '댓글 내용')


def test_list_keyset_roundtrip(db, monkeypatch):
    cursor, modes = db
    query = Mock(return_value=[row(ident=12), row(ident=11, read_at=NOW), row(ident=10)])
    monkeypatch.setattr(service.repository, 'list_notifications', query)
    result = service.list_notifications(7, 'comment', 2)
    assert [i['notification_id'] for i in result['items']] == [12, 11]
    assert result['items'][1]['is_read']
    token = result['next_cursor']
    assert service._decode_cursor(token) == (NOW, 11)
    query.assert_called_once_with(cursor, 7, 'comment', 2, None)
    query.return_value = [row(ident=10)]
    assert service.list_notifications(7, 'comment', 2, token)['next_cursor'] is None
    query.assert_called_with(cursor, 7, 'comment', 2, (NOW, 11))
    assert modes == [{'read_only': True}, {'read_only': True}]


@pytest.mark.parametrize('token', ['', '!', 'a'*161, 'YWJj', '____'])
def test_invalid_cursor_rejected_before_db(db, token):
    with pytest.raises(HTTPException) as exc:
        service.list_notifications(7, cursor_token=token)
    assert exc.value.status_code == 422 and not db[1]


@pytest.mark.parametrize('category,limit', [('other', 20), ('all', 0), ('all', 51)])
def test_invalid_query(db, category, limit):
    with pytest.raises(HTTPException) as exc:
        service.list_notifications(7, category, limit)
    assert exc.value.status_code == 422 and not db[1]


def test_count(db, monkeypatch):
    cursor, modes = db
    query = Mock(return_value={'total': 3, 'comment': 1, 'like': 2})
    monkeypatch.setattr(service.repository, 'unread_counts', query)
    assert service.unread_counts(7) == {'total': 3, 'comment': 1, 'like': 2}
    query.assert_called_once_with(cursor, 7)
    assert modes == [{'read_only': True}]


@pytest.mark.parametrize('found', [True, False])
def test_mark_read(db, monkeypatch, found):
    cursor, modes = db
    update = Mock(return_value=found)
    monkeypatch.setattr(service.repository, 'mark_read', update)
    if found:
        assert service.mark_read(7, 42) == {'notification_id': 42, 'is_read': True}
    else:
        with pytest.raises(HTTPException) as exc:
            service.mark_read(7, 42)
        assert exc.value.status_code == 404
    update.assert_called_once_with(cursor, 7, 42)
    assert modes == [{'commit': True}]


def test_mark_all(db, monkeypatch):
    cursor, modes = db
    update = Mock(return_value=2)
    monkeypatch.setattr(service.repository, 'mark_all_read', update)
    assert service.mark_all_read(7) == {'updated_count': 2}
    update.assert_called_once_with(cursor, 7)
    assert modes == [{'commit': True}]
