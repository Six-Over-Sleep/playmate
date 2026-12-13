"""익명 댓글 번호(익명1, 익명2 …)와 "글쓴이" 표시 규칙 검증 (#212).

repository가 만든 SQL을 메모리 SQLite에서 그대로 실행한다. 실제 DB에는 접속하지 않는다.
"""

import sqlite3

import pytest

from backend.app.repositories import board_repository


class SqliteCursor:
    """%s 자리표시자만 ?로 바꿔 실행하는 격리 커서."""

    def __init__(self, connection):
        self.cursor = connection.cursor()

    def execute(self, sql, params=None):
        self.cursor.execute(sql.replace("%s", "?"), params or ())

    def fetchall(self):
        return [dict(row) for row in self.cursor.fetchall()]

    def fetchone(self):
        row = self.cursor.fetchone()
        return dict(row) if row else None


@pytest.fixture
def anon_db():
    """게시글 10(글쓴이 1)과 게시글 20(글쓴이 9)의 댓글.

    게시글 10 작성 순서: 글쓴이 익명 → A(2) 익명 → B(3) 익명 → A 익명 대댓글 → 글쓴이 익명 대댓글
    → C(4) 실명 → 글쓴이 실명 → B 익명(삭제됨) → D(5) 익명(B의 삭제 댓글에 답글).
    게시글 20에서는 B(3)가 처음 익명 댓글을 단다.
    """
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
        INSERT INTO posts VALUES (10, 1), (20, 9);
        INSERT INTO members VALUES
            (1, '본인닉네임', 'https://img/1.png', 'ACTIVE'), (2, '에이', 'https://img/2.png', 'ACTIVE'),
            (3, '비', 'https://img/3.png', 'ACTIVE'), (4, '씨', NULL, 'ACTIVE'),
            (5, '디', NULL, 'ACTIVE'), (9, '다른글쓴이', NULL, 'ACTIVE');
        INSERT INTO comments VALUES
            (101, 10, NULL, NULL, '글쓴이 익명', 1, 1, NULL, '2026-12-01 10:00', NULL),
            (102, 10, NULL, NULL, 'A 익명', 2, 1, NULL, '2026-12-01 10:01', NULL),
            (103, 10, NULL, NULL, 'B 익명', 3, 1, NULL, '2026-12-01 10:02', NULL),
            (104, 10, 102,  102,  'A 익명 대댓글', 2, 1, NULL, '2026-12-01 10:03', NULL),
            (105, 10, 102,  104,  '글쓴이 익명 대댓글', 1, 1, NULL, '2026-12-01 10:04', NULL),
            (106, 10, NULL, NULL, 'C 실명', 4, 0, NULL, '2026-12-01 10:05', NULL),
            (107, 10, 106,  105,  '글쓴이 실명', 1, 0, NULL, '2026-12-01 10:06', NULL),
            (108, 10, 106,  106,  'B 익명 삭제됨', 3, 1, '2026-12-02 09:00', '2026-12-01 10:07', NULL),
            (109, 10, 106,  103,  'D 익명', 5, 1, NULL, '2026-12-01 10:08', NULL),
            (201, 20, NULL, NULL, 'B 다른 글 익명', 3, 1, NULL, '2026-12-01 11:00', NULL),
            (202, 20, NULL, NULL, 'A 다른 글 익명', 2, 1, NULL, '2026-12-01 11:01', NULL);
        """
    )
    yield connection
    connection.close()


def listed(connection, post_id):
    return {row["id"]: row for row in board_repository.list_comments(SqliteCursor(connection), post_id, 2)}


def test_anonymous_authors_are_numbered_in_first_comment_order(anon_db):
    rows = listed(anon_db, 10)
    assert rows[102]["author_name"] == "익명1"
    assert rows[103]["author_name"] == "익명2"
    assert rows[104]["author_name"] == "익명1"   # 같은 사람은 대댓글도 같은 번호
    assert rows[109]["author_name"] == "익명3"   # 번호는 글쓴이를 건너뛴다


def test_post_author_anonymous_comments_are_marked(anon_db):
    rows = listed(anon_db, 10)
    for comment_id in (101, 105):
        assert rows[comment_id]["author_name"] == "글쓴이"
        assert bool(rows[comment_id]["is_post_author"]) is True
    for comment_id in (102, 103, 104, 106, 107, 109):
        assert bool(rows[comment_id]["is_post_author"]) is False


def test_post_author_named_comment_keeps_nickname(anon_db):
    row = listed(anon_db, 10)[107]
    assert row["author_name"] == "본인닉네임"
    assert row["author_id"] == 1
    assert bool(row["is_post_author"]) is False


def test_reply_target_names_use_same_labels(anon_db):
    rows = listed(anon_db, 10)
    assert rows[104]["reply_to_author_name"] == "익명1"
    assert rows[105]["reply_to_author_name"] == "익명1"
    assert rows[107]["reply_to_author_name"] == "글쓴이"
    assert rows[107]["reply_to_author_name"] != "본인닉네임"
    assert rows[109]["reply_to_author_name"] == "익명2"


def test_deleted_comment_does_not_shift_numbers(anon_db):
    anon_db.execute("UPDATE comments SET deleted_at = '2026-12-03 09:00' WHERE comment_id = 102")
    rows = listed(anon_db, 10)
    assert rows[103]["author_name"] == "익명2"
    assert rows[104]["author_name"] == "익명1"
    assert rows[109]["author_name"] == "익명3"


def test_numbering_restarts_per_post(anon_db):
    rows = listed(anon_db, 20)
    assert rows[201]["author_name"] == "익명1"
    assert rows[202]["author_name"] == "익명2"


def test_anonymous_identity_is_not_exposed(anon_db):
    rows = listed(anon_db, 10)
    for comment_id in (101, 102, 103, 104, 105, 109):
        assert rows[comment_id]["author_id"] is None
        assert rows[comment_id]["author_avatar_url"] is None
        assert rows[comment_id]["author_name"] not in {"본인닉네임", "에이", "비", "디"}


def test_comment_detail_uses_same_labels(anon_db):
    def detail(comment_id):
        return board_repository.get_comment(SqliteCursor(anon_db), comment_id, 2)

    assert detail(103)["author_name"] == "익명2"
    assert detail(105)["author_name"] == "글쓴이"
    assert bool(detail(105)["is_post_author"]) is True
    assert detail(105)["reply_to_author_name"] == "익명1"
    assert detail(202)["author_name"] == "익명2"
