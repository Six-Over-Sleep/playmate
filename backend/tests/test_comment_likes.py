"""게시판 댓글 좋아요(070) 검증 (#215).

- Repository SQL은 메모리 SQLite에서 그대로 실행한다.
- Service 규칙(본인 댓글 금지, 게시판 댓글만 허용)은 커서 대역으로 확인한다.
공유 DB에는 접근하지 않는다.
"""

from copy import deepcopy
import sqlite3
from unittest.mock import Mock

from fastapi import HTTPException
import pytest

from app.core import db_connect
from app.services import board_service as service
from backend.app.repositories import board_repository


class SqliteCursor:
    """%s 자리표시자만 ?로 바꿔 실행하는 격리 커서."""

    def __init__(self, connection):
        self.cursor = connection.cursor()

    def execute(self, sql, params=None):
        self.cursor.execute(sql.replace("%s", "?"), params or ())

    @property
    def rowcount(self):
        return self.cursor.rowcount

    def fetchall(self):
        return [dict(row) for row in self.cursor.fetchall()]

    def fetchone(self):
        row = self.cursor.fetchone()
        return dict(row) if row else None


@pytest.fixture
def like_db():
    """게시글 10의 댓글 101(회원 1), 102(회원 2), 103(회원 3, 삭제됨 — 답글 104가 있어 목록에 남는다)."""
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.executescript(
        """
        CREATE TABLE posts (post_id INTEGER PRIMARY KEY, author_member_id INTEGER);
        CREATE TABLE comment_likes (comment_id INTEGER, member_id INTEGER, PRIMARY KEY (comment_id, member_id));
        CREATE TABLE members (member_id INTEGER PRIMARY KEY, nickname TEXT, profile_image_url TEXT, member_status TEXT);
        CREATE TABLE comments (
            comment_id INTEGER PRIMARY KEY, post_id INTEGER, parent_comment_id INTEGER, reply_to_comment_id INTEGER,
            body TEXT, author_member_id INTEGER, is_anonymous BOOLEAN, deleted_at TEXT, created_at TEXT, updated_at TEXT
        );
        INSERT INTO posts VALUES (10, 1);
        INSERT INTO members VALUES (1, '일', NULL, 'ACTIVE'), (2, '이', NULL, 'ACTIVE'), (3, '삼', NULL, 'ACTIVE');
        INSERT INTO comments VALUES
            (101, 10, NULL, NULL, '첫 댓글', 1, 0, NULL, '2026-12-01 10:00', NULL),
            (102, 10, NULL, NULL, '두 번째', 2, 0, NULL, '2026-12-01 10:01', NULL),
            (103, 10, NULL, NULL, '삭제됨', 3, 0, '2026-12-02 09:00', '2026-12-01 10:02', NULL),
            (104, 10, 103, 103, '삭제된 댓글의 답글', 2, 0, NULL, '2026-12-01 10:03', NULL);
        INSERT INTO comment_likes VALUES (101, 2), (101, 3), (102, 1), (103, 1);
        """
    )
    yield connection
    connection.close()


def listed(connection, member_id):
    rows = board_repository.list_comments(SqliteCursor(connection), 10, member_id)
    return {row["id"]: row for row in rows}


def test_list_comments_includes_like_count_and_my_like(like_db):
    rows = listed(like_db, 2)
    assert rows[101]["like_count"] == 2 and bool(rows[101]["liked_by_me"]) is True
    assert rows[102]["like_count"] == 1 and bool(rows[102]["liked_by_me"]) is False


def test_deleted_comment_hides_likes(like_db):
    row = listed(like_db, 1)[103]
    assert row["like_count"] == 0 and bool(row["liked_by_me"]) is False


def test_like_and_unlike_comment_are_idempotent(like_db):
    cursor = SqliteCursor(like_db)
    assert board_repository.like_comment(cursor, 102, 3) is True
    assert board_repository.like_comment(cursor, 102, 3) is False
    state = board_repository.get_comment_like(cursor, 102, 3)
    assert state["comment_id"] == 102 and state["like_count"] == 2 and bool(state["liked_by_me"]) is True
    assert board_repository.unlike_comment(cursor, 102, 3) is True
    assert board_repository.unlike_comment(cursor, 102, 3) is False
    state = board_repository.get_comment_like(cursor, 102, 3)
    assert state["like_count"] == 1 and bool(state["liked_by_me"]) is False


class Cursor:
    """예정된 결과를 순서대로 돌려주고 실행 SQL·바인딩을 기록한다."""

    def __init__(self, results):
        self.results = iter(deepcopy(results))
        self.queries = []
        self.rowcount = 1

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execute(self, sql, params=None):
        self.queries.append((" ".join(sql.split()), params))
        self.result = next(self.results)

    def fetchone(self):
        return self.result

    def fetchall(self):
        return self.result


@pytest.fixture
def database(monkeypatch):
    monkeypatch.setattr(service, "_require_board_reader", lambda *_args: None)

    def install(results):
        cursor = Cursor(results)
        connection = Mock()
        connection.cursor.return_value = cursor
        monkeypatch.setattr(
            db_connect,
            "_acquire_connection",
            lambda: db_connect._ConnectionLease(connection, None),
        )
        return cursor, connection

    return install


TARGET = {"comment_id": 5, "author_member_id": 9, "board_id": 1}
STATE = {"comment_id": 5, "like_count": 1, "liked_by_me": True}


def test_like_comment_saves_and_returns_state(database):
    cursor, connection = database([TARGET, None, None, STATE])
    assert service.like_comment(5, 1) == STATE
    lookup, params = cursor.queries[0]
    assert "p.post_type = 'BOARD'" in lookup and "FOR SHARE OF c" in lookup and params == (5,)
    assert "INSERT INTO comment_likes" in cursor.queries[1][0] and cursor.queries[1][1] == (5, 1)
    assert "INSERT INTO public.user_notifications" in cursor.queries[2][0]
    assert cursor.queries[2][1] == {"target_id": 5, "actor_id": 1}
    connection.commit.assert_called_once()


def test_like_own_comment_is_forbidden(database):
    cursor, connection = database([dict(TARGET, author_member_id=1)])
    with pytest.raises(HTTPException) as error:
        service.like_comment(5, 1)
    assert error.value.status_code == 403
    assert error.value.detail == "내가 쓴 댓글은 공감할 수 없습니다."
    assert len(cursor.queries) == 1
    connection.commit.assert_not_called()


@pytest.mark.parametrize("method", [service.like_comment, service.unlike_comment])
def test_non_board_or_deleted_comment_is_404(database, method):
    """모임·취업 댓글이나 삭제된 댓글은 대상 조회에서 걸러져 404이다."""
    cursor, connection = database([None])
    with pytest.raises(HTTPException) as error:
        method(5, 1)
    assert error.value.status_code == 404
    assert len(cursor.queries) == 1
    connection.commit.assert_not_called()


def test_unlike_own_comment_is_allowed(database):
    """예전에 눌러 둔 좋아요는 본인 댓글이어도 취소할 수 있다."""
    cursor, _ = database([dict(TARGET, author_member_id=1), None, None, dict(STATE, like_count=0, liked_by_me=False)])
    assert service.unlike_comment(5, 1)["liked_by_me"] is False
    assert "DELETE FROM comment_likes" in cursor.queries[1][0]
    assert "DELETE FROM public.user_notifications" in cursor.queries[2][0]
    assert cursor.queries[2][1]["event_key"] == "board:comment-like:5:1"


def test_board_reader_permission_is_checked(database, monkeypatch):
    calls = []
    monkeypatch.setattr(service, "_require_board_reader", lambda _c, board_id, member_id: calls.append((board_id, member_id)))
    database([TARGET, None, None, STATE])
    service.like_comment(5, 1)
    assert calls == [(1, 1)]
