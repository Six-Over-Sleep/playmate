"""관리자 게시판 삭제(논리 삭제, 069) 검증 (#212).

DB 커서 대역으로 Service·Repository SQL을 확인한다. 공유 DB에는 접근하지 않는다.
"""

from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import Mock

from fastapi import HTTPException
import pytest

from app.core import db_connect
from app.services import board_service as service

NOW = datetime(2026, 12, 7, tzinfo=timezone.utc)
ADMIN = {"course": None, "cohort": None, "role_code": "ADMIN"}
USER = {"course": None, "cohort": None, "role_code": "USER"}


class Cursor:
    """예정된 결과를 순서대로 돌려주고 실행 SQL·바인딩을 기록한다."""

    def __init__(self, results, rowcount=3):
        self.results = iter(deepcopy(results))
        self.queries = []
        self.rowcount = rowcount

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


def test_admin_soft_deletes_board_and_its_posts(database):
    cursor, connection = database([ADMIN, {"id": 5, "name": "잡담", "deletable": True}, None, None])

    service.delete_board(5, 1)

    sqls = [sql for sql, _ in cursor.queries]
    assert "FOR UPDATE" in sqls[1]
    assert sqls[2].startswith("UPDATE boards SET deleted_at = CURRENT_TIMESTAMP, deleted_by = %s")
    assert cursor.queries[2][1] == (1, 5)
    assert sqls[3].startswith("UPDATE posts SET deleted_at = CURRENT_TIMESTAMP")
    assert cursor.queries[3][1] == (5,)
    connection.commit.assert_called_once()


def test_non_admin_cannot_delete_board(database):
    cursor, connection = database([USER])

    with pytest.raises(HTTPException) as error:
        service.delete_board(5, 2)

    assert error.value.status_code == 403
    assert len(cursor.queries) == 1
    connection.commit.assert_not_called()


def test_missing_or_deleted_board_is_404(database):
    cursor, connection = database([ADMIN, None])

    with pytest.raises(HTTPException) as error:
        service.delete_board(99, 1)

    assert error.value.status_code == 404
    assert not any(sql.startswith("UPDATE") for sql, _ in cursor.queries)
    connection.commit.assert_not_called()


def test_operation_board_cannot_be_deleted(database):
    cursor, connection = database([ADMIN, {"id": 1, "name": "공지사항", "deletable": False}])

    with pytest.raises(HTTPException) as error:
        service.delete_board(1, 1)

    assert error.value.status_code == 409
    assert not any(sql.startswith("UPDATE") for sql, _ in cursor.queries)
    connection.commit.assert_not_called()


def test_deletable_rule_excludes_operation_boards(database):
    cursor, _ = database([ADMIN, None])
    with pytest.raises(HTTPException):
        service.delete_board(1, 1)
    sql = cursor.queries[1][0]
    assert "created_by IS NOT NULL" in sql
    assert "NOT COALESCE(is_default, FALSE)" in sql
    assert "course_code IS NULL" in sql
    assert "scope_type = 'LEGACY'" in sql
    assert "board_name <> '공지사항'" in sql
    assert "deleted_at IS NULL" in sql


def board(board_id, deletable):
    return {
        "id": board_id, "name": f"게시판{board_id}", "description": None,
        "course_code": None, "cohort": None, "scope_type": "LEGACY",
        "institution_id": None, "program_id": None, "cohort_id": None,
        "read_policy": "SCOPE_ONLY", "write_policy": "SCOPE_ONLY",
        "deletable": deletable, "created_at": NOW,
    }


@pytest.mark.parametrize("member, expected", [(ADMIN, [True, False]), (USER, [False, False])])
def test_list_boards_marks_can_delete_only_for_admin(database, member, expected):
    cursor, _ = database([[board(5, True), board(1, False)], member])

    boards = service.list_boards(1)

    assert [item["can_delete"] for item in boards] == expected
    assert all("deletable" not in item for item in boards)
    assert "WHERE b.deleted_at IS NULL" in cursor.queries[0][0]


def test_get_board_hides_deleted_board(database):
    cursor, _ = database([None])

    with pytest.raises(HTTPException) as error:
        service.get_board(5, None)

    assert error.value.status_code == 404
    assert "AND deleted_at IS NULL" in cursor.queries[0][0]
