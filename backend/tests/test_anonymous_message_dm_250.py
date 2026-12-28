"""익명 쪽지 DM 알림 후보 등록(#250, 2단계) 단위 테스트. DB에 접속하지 않는다.

실제 PostgreSQL에서의 SAVEPOINT·시간 제한·중복 방지 검증은
tests/integration/test_postgres_anonymous_message_dm_250.py(로컬 일회용 테스트 DB 필요)에 있다.
"""
import logging
import re

import psycopg2
import pytest
from app.core import anonymous_message_dm as dm_config
from app.services import message_service, notification_writer
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from backend.app.core import schema_check
from backend.app.models.notification import Notification

BODY = "비밀 본문 내용 7d1f"
SENDER_ID = 424242
RECEIVER_ID = 535353
MESSAGE_ID = 9001
SOURCE = {"source_type": "POST", "post_id": 77, "comment_id": None}
TIMEOUTS_DEFAULT = {"lock_text": "0", "statement_text": "0", "lock_ms": 0, "statement_ms": 0}


def sql_error(pgcode, base=psycopg2.OperationalError):
    """서버가 SQLSTATE로 거부한 오류를 흉내 낸다(pgcode는 인스턴스에서 바꿀 수 없어 하위 클래스로 만든다)."""
    return type(f"Fake{pgcode}", (base,), {"pgcode": pgcode})("원문 오류 DETAIL: receiver=535353 body=" + BODY)


class FakeCursor:
    """SQL 기록 + 시간 제한 상태를 흉내 낸다. SET LOCAL은 SAVEPOINT 롤백 시 되돌린다."""

    def __init__(self, timeouts=None, ready=True, fail_on=None, rollback_error=None, keep_after_rollback=False):
        self.sql = []
        self.params = []
        self.timeouts = dict(timeouts or TIMEOUTS_DEFAULT)
        self.ready = ready
        self.fail_on = fail_on or {}
        self.rollback_error = rollback_error
        self.keep_after_rollback = keep_after_rollback
        self.result = None
        self.rowcount = -1
        self._snapshot = None

    def execute(self, sql, params=None):
        text = " ".join(sql.split())
        self.sql.append(text)
        self.params.append(params)
        for marker, error in self.fail_on.items():
            if marker in text:
                raise error
        if text.startswith("SAVEPOINT"):
            self._snapshot = dict(self.timeouts)
        elif text.startswith("ROLLBACK TO SAVEPOINT"):
            if self.rollback_error is not None:
                raise self.rollback_error
            if not self.keep_after_rollback:
                self.timeouts = dict(self._snapshot)
        elif "current_setting('lock_timeout') AS lock_text" in text:
            self.result = dict(self.timeouts)
        elif "set_config('lock_timeout'" in text:
            lock, statement = params
            self.timeouts.update(lock_text=lock, statement_text=statement)
            self.result = (lock, statement)
        elif "AS ready" in text:
            self.result = {"ready": self.ready}
        elif "INSERT INTO public.notifications" in text:
            self.rowcount = 1

    def note(self, name):
        self.sql.append(name)
        self.params.append(None)

    def fetchone(self):
        return self.result


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    monkeypatch.delenv(dm_config.FLAG_ENV, raising=False)
    dm_config.reset_for_tests()
    yield
    dm_config.reset_for_tests()


@pytest.fixture
def repo(monkeypatch):
    """_save가 쓰는 저장소 함수만 흉내 낸다. 호출 순서를 cursor.sql에 함께 남긴다."""
    calls = {"saved": {"id": MESSAGE_ID, "created_at": "now", "conversation_id": 5}, "hidden": False}

    def insert_message(cursor, **kwargs):
        cursor.note("repo:insert_message")
        return calls["saved"]

    def touch_conversation(cursor, *args):
        cursor.note("repo:touch_conversation")

    monkeypatch.setattr(message_service.repository, "is_blocked_between", lambda cursor, a, b: calls["hidden"])
    monkeypatch.setattr(message_service.repository, "insert_message", insert_message)
    monkeypatch.setattr(message_service.repository, "touch_conversation", touch_conversation)
    monkeypatch.setattr(message_service.repository, "find_by_client_id",
                        lambda cursor, sender, key: {"id": 1, "created_at": "old", "conversation_id": 5, "body": BODY})
    return calls


def run_save(cursor):
    return message_service._save(
        cursor, conversation_id=5, sender_member_id=SENDER_ID, receiver_member_id=RECEIVER_ID,
        source=SOURCE, body=BODY, client_message_id="c0ffee00-0000-4000-8000-000000000001",
    )


def enable(monkeypatch, value="true"):
    monkeypatch.setenv(dm_config.FLAG_ENV, value)


def spy_writer(monkeypatch):
    calls = []
    original = notification_writer.save_anonymous_message_notification

    def spy(cursor, message_id):
        calls.append((cursor, message_id))
        return original(cursor, message_id)

    monkeypatch.setattr(message_service.notification_writer, "save_anonymous_message_notification", spy)
    return calls


def assert_no_sensitive_log(caplog):
    text = caplog.text
    for secret in (BODY, str(SENDER_ID), str(RECEIVER_ID), str(MESSAGE_ID), "DETAIL", "원문 오류", "discord"):
        assert secret not in text


# ---------------------------------------------------------------- 기능 플래그
@pytest.mark.parametrize("value", [None, "false", "FALSE", " 0 ", "no", "off", ""])
def test_flag_missing_or_false_is_off(monkeypatch, value, caplog):
    if value is not None:
        enable(monkeypatch, value)
    with caplog.at_level(logging.WARNING):
        assert dm_config.anonymous_message_dm_enabled() is False
    assert caplog.text == ""


@pytest.mark.parametrize("value", ["true", "TRUE", " True ", "1", "yes", "on"])
def test_flag_true_is_on(monkeypatch, value):
    enable(monkeypatch, value)
    assert dm_config.anonymous_message_dm_enabled() is True


@pytest.mark.parametrize("value", ["enabled", "2", "tru e", "secret-value-123"])
def test_invalid_flag_is_off_with_single_safe_warning(monkeypatch, value, caplog):
    enable(monkeypatch, value)
    with caplog.at_level(logging.WARNING):
        assert dm_config.anonymous_message_dm_enabled() is False
        assert dm_config.anonymous_message_dm_enabled() is False
    warnings = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert value not in caplog.text and dm_config.FLAG_ENV in caplog.text


def test_invalid_flag_does_not_break_app_import(monkeypatch):
    enable(monkeypatch, "not-a-bool")
    from app import main

    assert dm_config.anonymous_message_dm_enabled() is False
    assert main.app is not None


def test_module_is_shared_between_import_paths():
    import app.core.anonymous_message_dm as short

    import backend.app.core.anonymous_message_dm as long

    assert short is long


# ---------------------------------------------------------------- OFF: 기존 동작 그대로
def test_off_does_not_call_writer_or_create_savepoint(monkeypatch, repo):
    monkeypatch.setattr(message_service.notification_writer, "save_anonymous_message_notification",
                        lambda *a: pytest.fail("OFF인데 writer 호출"))
    monkeypatch.setattr(dm_config, "query_schema_ready", lambda *a: pytest.fail("OFF인데 준비 확인"))
    cursor = FakeCursor()
    assert run_save(cursor) == repo["saved"]
    assert cursor.sql == ["repo:insert_message", "repo:touch_conversation"]


def test_off_opens_no_extra_connection(monkeypatch, repo):
    monkeypatch.setattr(notification_writer, "db_cursor", lambda **k: pytest.fail("새 연결"))
    monkeypatch.setattr(message_service, "db_cursor", lambda **k: pytest.fail("새 연결"))
    cursor = FakeCursor()
    run_save(cursor)
    assert not any("SAVEPOINT" in sql for sql in cursor.sql)


# ---------------------------------------------------------------- ON: 정상 등록
def test_on_registers_with_caller_cursor_in_order(monkeypatch, repo):
    enable(monkeypatch)
    calls = spy_writer(monkeypatch)
    monkeypatch.setattr(notification_writer, "db_cursor", lambda **k: pytest.fail("writer가 새 연결 사용"))
    cursor = FakeCursor()
    assert run_save(cursor) == repo["saved"]
    assert calls == [(cursor, MESSAGE_ID)]
    kinds = [sql.split()[0] if not sql.startswith("repo:") else sql for sql in cursor.sql]
    assert kinds == ["repo:insert_message", "repo:touch_conversation", "SAVEPOINT", "SELECT", "SELECT", "SELECT",
                     "INSERT", "SELECT", "RELEASE"]
    assert cursor.sql[2] == "SAVEPOINT anonymous_message_dm"
    assert cursor.sql[-1] == "RELEASE SAVEPOINT anonymous_message_dm"
    # 알림 구간: 250ms / 500ms, 끝나면 원래 값으로 복원
    assert cursor.params[4] == ("250ms", "500ms")
    assert cursor.params[-2] == ("0", "0")
    assert cursor.timeouts["lock_text"] == "0" and cursor.timeouts["statement_text"] == "0"
    assert not any("COMMIT" in sql or "ROLLBACK" in sql for sql in cursor.sql)


def test_existing_message_returned_creates_no_notification(monkeypatch, repo):
    enable(monkeypatch)
    repo["saved"] = None
    monkeypatch.setattr(message_service.notification_writer, "save_anonymous_message_notification",
                        lambda *a: pytest.fail("기존 쪽지 반환인데 알림 등록"))
    cursor = FakeCursor()
    assert run_save(cursor)["id"] == 1
    assert cursor.sql == ["repo:insert_message"]


def test_hidden_message_creates_no_notification(monkeypatch, repo):
    enable(monkeypatch)
    repo["hidden"] = True
    monkeypatch.setattr(message_service.notification_writer, "save_anonymous_message_notification",
                        lambda *a: pytest.fail("숨김 쪽지인데 알림 등록"))
    cursor = FakeCursor()
    run_save(cursor)
    assert not any("SAVEPOINT" in sql for sql in cursor.sql)


@pytest.mark.parametrize("current,expected", [
    ({"lock_text": "100ms", "statement_text": "200ms", "lock_ms": 100, "statement_ms": 200}, ("100ms", "200ms")),
    ({"lock_text": "250ms", "statement_text": "500ms", "lock_ms": 250, "statement_ms": 500}, ("250ms", "500ms")),
    ({"lock_text": "5s", "statement_text": "1min", "lock_ms": 5000, "statement_ms": 60000}, ("250ms", "500ms")),
    ({"lock_text": "0", "statement_text": "300ms", "lock_ms": 0, "statement_ms": 300}, ("250ms", "300ms")),
])
def test_stricter_existing_timeout_is_kept_and_restored(monkeypatch, repo, current, expected):
    enable(monkeypatch)
    cursor = FakeCursor(timeouts=current)
    run_save(cursor)
    set_params = [params for sql, params in zip(cursor.sql, cursor.params) if "set_config" in sql]
    assert set_params == [expected, (current["lock_text"], current["statement_text"])]
    assert cursor.timeouts == current


def test_timeout_values_are_parameters_not_sql_text(monkeypatch, repo):
    enable(monkeypatch)
    cursor = FakeCursor(timeouts={"lock_text": "1s'; DROP TABLE x; --", "statement_text": "0",
                                  "lock_ms": 1000, "statement_ms": 0})
    run_save(cursor)
    assert not any("DROP TABLE" in sql for sql in cursor.sql)


# ---------------------------------------------------------------- 079 준비 상태
def test_not_ready_schema_skips_writer_and_is_remembered(monkeypatch, repo, caplog):
    enable(monkeypatch)
    monkeypatch.setattr(message_service.notification_writer, "save_anonymous_message_notification",
                        lambda *a: pytest.fail("079 없음인데 writer 호출"))
    cursor = FakeCursor(ready=False)
    with caplog.at_level(logging.WARNING):
        assert run_save(cursor) == repo["saved"]
        assert cursor.sql[-1] == "RELEASE SAVEPOINT anonymous_message_dm"
        second = FakeCursor(ready=False)
        assert run_save(second) == repo["saved"]
    # 두 번째 쪽지부터는 알림 관련 SQL을 전혀 실행하지 않고, 경고도 처음 한 번만 남긴다.
    assert second.sql == ["repo:insert_message", "repo:touch_conversation"]
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1
    assert dm_config.cached_schema_ready() is False


def test_ready_schema_is_checked_only_once(monkeypatch, repo):
    enable(monkeypatch)
    first, second = FakeCursor(), FakeCursor()
    run_save(first)
    run_save(second)
    assert sum("AS ready" in sql for sql in first.sql) == 1
    assert sum("AS ready" in sql for sql in second.sql) == 0
    assert any("INSERT INTO public.notifications" in sql for sql in second.sql)


def test_readiness_sql_is_read_only_and_checks_more_than_column():
    text = dm_config.SCHEMA_READY_SQL.lower()
    assert not re.search(r"\b(insert|update|delete|alter|create|drop|lock)\b", text)
    # FK는 이름 대신 실제 참조 컬럼(conkey·confkey)과 ON DELETE CASCADE(confdeltype)로 확인한다.
    for needle in ("message_id", "chk_notifications_type", "chk_notifications_message_target", "pg_get_constraintdef",
                   "c.conkey = array[source.attnum]", "c.confkey = array[target.attnum]", "c.confdeltype = 'c'",
                   "uq_notifications_anonymous_message", "indisvalid", "to_regclass"):
        assert needle in text


def test_readiness_passes_expected_definitions_as_parameters():
    seen = []

    class Cursor:
        def execute(self, sql, params=None):
            seen.append(params)

        def fetchone(self):
            return {"ready": True}

    assert dm_config.query_schema_ready(Cursor()) is True
    assert seen == [(dm_config.EXPECTED_TYPE_CHECK, dm_config.EXPECTED_TARGET_CHECK)]
    assert "'ANONYMOUS_MESSAGE'])" in dm_config.EXPECTED_TYPE_CHECK
    assert "(comment_idISNULL)" in dm_config.EXPECTED_TARGET_CHECK


def test_readiness_sql_error_is_recovered_and_not_cached(monkeypatch, repo):
    enable(monkeypatch)
    cursor = FakeCursor(fail_on={"AS ready": sql_error("42501", psycopg2.ProgrammingError)})
    assert run_save(cursor) == repo["saved"]
    assert "ROLLBACK TO SAVEPOINT anonymous_message_dm" in cursor.sql
    assert dm_config.cached_schema_ready() is None


# ---------------------------------------------------------------- SAVEPOINT 복구
@pytest.mark.parametrize("pgcode,base,category", [
    ("55P03", psycopg2.OperationalError, "lock_timeout"),
    # 57014는 statement_timeout 외에 취소 요청도 같은 코드라 query_canceled로 기록한다.
    ("57014", psycopg2.extensions.QueryCanceledError, "query_canceled"),
    ("23514", psycopg2.IntegrityError, "constraint"),
    ("23503", psycopg2.IntegrityError, "constraint"),
    ("23505", psycopg2.IntegrityError, "constraint"),
    ("42703", psycopg2.ProgrammingError, "schema"),
    ("42P01", psycopg2.ProgrammingError, "schema"),
    ("42704", psycopg2.ProgrammingError, "schema"),
    ("42P10", psycopg2.ProgrammingError, "schema"),
    ("42501", psycopg2.ProgrammingError, "permission"),
])
def test_recoverable_sql_error_rolls_back_savepoint_and_keeps_message(monkeypatch, repo, caplog, pgcode, base,
                                                                      category):
    enable(monkeypatch)
    cursor = FakeCursor(fail_on={"INSERT INTO public.notifications": sql_error(pgcode, base)})
    with caplog.at_level(logging.WARNING):
        assert run_save(cursor) == repo["saved"]
    tail = cursor.sql[cursor.sql.index("ROLLBACK TO SAVEPOINT anonymous_message_dm"):]
    assert tail[0] == "ROLLBACK TO SAVEPOINT anonymous_message_dm"
    assert "current_setting('lock_timeout') AS lock_text" in tail[1]
    assert tail[-1] == "RELEASE SAVEPOINT anonymous_message_dm"
    assert cursor.timeouts == TIMEOUTS_DEFAULT
    assert f"category={category}" in caplog.text and f"sqlstate={pgcode}" in caplog.text
    assert_no_sensitive_log(caplog)


def test_timeouts_are_reset_if_rollback_did_not_restore(monkeypatch, repo):
    enable(monkeypatch)
    cursor = FakeCursor(fail_on={"INSERT INTO public.notifications": sql_error("57014")}, keep_after_rollback=True)
    run_save(cursor)
    tail = cursor.sql[cursor.sql.index("ROLLBACK TO SAVEPOINT anonymous_message_dm"):]
    assert "set_config('lock_timeout'" in tail[2]
    assert cursor.params[-2] == ("0", "0")
    assert cursor.timeouts == TIMEOUTS_DEFAULT


def test_failed_rollback_to_savepoint_is_not_ignored(monkeypatch, repo, caplog):
    enable(monkeypatch)
    rollback_error = sql_error("25P02", psycopg2.InternalError)
    cursor = FakeCursor(fail_on={"INSERT INTO public.notifications": sql_error("57014")},
                        rollback_error=rollback_error)
    with caplog.at_level(logging.WARNING), pytest.raises(psycopg2.InternalError):
        run_save(cursor)
    assert "category=rollback_failed" in caplog.text
    assert not any(sql.startswith("RELEASE") for sql in cursor.sql)
    assert_no_sensitive_log(caplog)


# 정책 변경: 이전에는 SQLSTATE가 있으면 모두 복구했고 40P01도 복구를 기대했다.
# 이제 40001·40P01은 트랜잭션 전체 재시도 판단이 필요한 오류라 상위(db_cursor)로 넘긴다.
@pytest.mark.parametrize("pgcode,base", [
    ("40001", psycopg2.extensions.TransactionRollbackError),
    ("40P01", psycopg2.extensions.TransactionRollbackError),
    ("08006", psycopg2.OperationalError),
    ("08003", psycopg2.OperationalError),
    ("57P01", psycopg2.OperationalError),
    ("57P02", psycopg2.OperationalError),
    ("XX000", psycopg2.InternalError),
    ("XX001", psycopg2.InternalError),
    ("22012", psycopg2.DataError),
    ("42601", psycopg2.ProgrammingError),
    ("53200", psycopg2.OperationalError),
])
def test_unlisted_sql_errors_propagate_without_recovery(monkeypatch, repo, caplog, pgcode, base):
    enable(monkeypatch)
    cursor = FakeCursor(fail_on={"INSERT INTO public.notifications": sql_error(pgcode, base)})
    with caplog.at_level(logging.WARNING), pytest.raises(base) as raised:
        run_save(cursor)
    assert raised.value.pgcode == pgcode
    assert not any("ROLLBACK TO" in sql or sql.startswith("RELEASE") for sql in cursor.sql)
    assert "notification skipped" not in caplog.text


def test_unlisted_error_in_readiness_query_propagates_and_is_not_cached(monkeypatch, repo):
    enable(monkeypatch)
    cursor = FakeCursor(fail_on={"AS ready": sql_error("XX000", psycopg2.InternalError)})
    with pytest.raises(psycopg2.InternalError):
        run_save(cursor)
    assert dm_config.cached_schema_ready() is None


@pytest.mark.parametrize("error", [
    psycopg2.OperationalError("server closed the connection unexpectedly"),  # pgcode 없음 = 연결 끊김
    psycopg2.InterfaceError("cursor already closed"),
])
def test_connection_errors_propagate_without_savepoint_recovery(monkeypatch, repo, error):
    enable(monkeypatch)
    cursor = FakeCursor(fail_on={"INSERT INTO public.notifications": error})
    with pytest.raises(type(error)):
        run_save(cursor)
    assert not any("ROLLBACK TO" in sql or sql.startswith("RELEASE") for sql in cursor.sql)


@pytest.mark.parametrize("error", [TypeError("bug"), KeyError("lock_ms"), RuntimeError("bug")])
def test_programming_errors_propagate(monkeypatch, repo, error):
    enable(monkeypatch)

    def broken(cursor, message_id):
        raise error

    monkeypatch.setattr(message_service.notification_writer, "save_anonymous_message_notification", broken)
    cursor = FakeCursor()
    with pytest.raises(type(error)):
        run_save(cursor)
    assert not any("ROLLBACK TO" in sql for sql in cursor.sql)


def test_savepoint_creation_failure_propagates(monkeypatch, repo):
    enable(monkeypatch)
    cursor = FakeCursor(fail_on={"SAVEPOINT anonymous_message_dm": sql_error("25P02", psycopg2.InternalError)})
    with pytest.raises(psycopg2.InternalError):
        run_save(cursor)


# ---------------------------------------------------------------- writer
def test_writer_sql_contract():
    sql = " ".join(notification_writer.ANONYMOUS_MESSAGE_NOTIFICATION_SQL.split())
    assert "ON CONFLICT (message_id) WHERE message_id IS NOT NULL DO NOTHING" in sql
    assert "'ANONYMOUS_MESSAGE'" in sql and "FROM public.anonymous_messages AS am" in sql
    assert "am.receiver_member_id" in sql and "am.sender_member_id" in sql
    assert "am.hidden_for_receiver IS FALSE" in sql
    assert "body" not in sql.lower()
    assert "post_id" not in sql and "comment_id" not in sql
    assert not re.search(r"\b(commit|rollback)\b", sql.lower())


@pytest.mark.parametrize("rowcount,expected", [(1, True), (0, False)])
def test_writer_uses_given_cursor_and_reports_insert(monkeypatch, rowcount, expected):
    monkeypatch.setattr(notification_writer, "db_cursor", lambda **k: pytest.fail("새 연결"))

    class Cursor:
        def execute(self, sql, params):
            self.params = params
            self.rowcount = rowcount

    cursor = Cursor()
    assert notification_writer.save_anonymous_message_notification(cursor, MESSAGE_ID) is expected
    assert cursor.params == (MESSAGE_ID,)


def test_comment_writer_is_unchanged():
    import inspect

    source = inspect.getsource(notification_writer.save_comment_notification)
    assert "with db_cursor(commit=True) as cursor" in source and "n.comment_id = target.comment_id" in source


# ---------------------------------------------------------------- ORM
def test_orm_notification_has_message_target_without_fk():
    table = Notification.__table__
    column = table.c.message_id
    assert column.nullable and not column.foreign_keys
    checks = {c.name: str(c.sqltext) for c in table.constraints if c.name and c.name.startswith("chk_")}
    assert "'ANONYMOUS_MESSAGE'" in checks["chk_notifications_type"]
    assert "message_id IS NOT NULL" in checks["chk_notifications_message_target"]
    index = {i.name: i for i in table.indexes}["uq_notifications_anonymous_message"]
    assert index.unique and [c.name for c in index.columns] == ["message_id"]


def test_orm_select_does_not_load_message_id():
    compiled = str(select(Notification).compile(dialect=postgresql.dialect()))
    assert "message_id" not in compiled and "notification_type" in compiled


# ---------------------------------------------------------------- schema_check
class SchemaCursor:
    """schema_check가 079 준비 확인만 따로 실행하는지 본다. 나머지 검사는 이 테스트 대상이 아니다."""

    def __init__(self, ready, error=None):
        self.ready = ready
        self.error = error
        self.sql = []

    def execute(self, sql, params=None):
        self.sql.append(sql)
        if self.error is not None:
            raise self.error

    def fetchone(self):
        return (self.ready,)


def run_079_section(monkeypatch, cursor):
    # 079 이전 단계는 정상으로 두고 079 단계만 본다.
    monkeypatch.setattr(schema_check, "_rows", lambda cur, sql, params=None: [])
    return schema_check.check_schema(cursor)


def test_schema_check_off_skips_079(monkeypatch):
    cursor = SchemaCursor(ready=False)
    report = run_079_section(monkeypatch, cursor)
    assert "079" not in report.checked and not any(issue.step == "079" for issue in report.issues)
    assert cursor.sql == []


def test_schema_check_on_and_ready_has_no_079_issue(monkeypatch):
    enable(monkeypatch)
    report = run_079_section(monkeypatch, SchemaCursor(ready=True))
    assert report.checked[-1] == "079" and not any(issue.step == "079" for issue in report.issues)


def test_schema_check_on_and_missing_079_is_warning_only(monkeypatch):
    enable(monkeypatch)
    report = run_079_section(monkeypatch, SchemaCursor(ready=False))
    issues = [issue for issue in report.issues if issue.step == "079"]
    assert [(issue.level, issue.step) for issue in issues] == [("warning", "079")]
    assert "079_anonymous_message_dm_notifications.sql" in issues[0].fix and "재시작" in issues[0].fix


def test_strict_startup_not_blocked_by_missing_079(monkeypatch):
    enable(monkeypatch)
    monkeypatch.setenv("PLAYMATE_SCHEMA_CHECK", "strict")
    report = schema_check.Report(checked=["079"], issues=[schema_check.Issue("warning", "079", "m", "f")])
    monkeypatch.setattr(schema_check, "run_check", lambda: report)
    assert schema_check.startup_check()["status"] == "ok"


class Psycopg3StyleError(Exception):
    """psycopg(v3)는 SQLSTATE를 sqlstate 속성으로 준다(run_check는 psycopg 연결을 쓴다)."""

    def __init__(self, sqlstate):
        super().__init__("원문 오류")
        self.sqlstate = sqlstate


@pytest.mark.parametrize("error", [
    Psycopg3StyleError("42501"),
    Psycopg3StyleError("42883"),
    sql_error("42501", psycopg2.ProgrammingError),
])
def test_expected_sql_error_in_079_check_is_isolated_as_warning(monkeypatch, error):
    enable(monkeypatch)
    report = run_079_section(monkeypatch, SchemaCursor(ready=True, error=error))
    issues = [issue for issue in report.issues if issue.step == "079"]
    assert [(issue.level, issue.step) for issue in issues] == [("warning", "079")]
    assert "원문 오류" not in issues[0].message


@pytest.mark.parametrize("error", [
    Psycopg3StyleError("08006"),
    Psycopg3StyleError("57P01"),
    Psycopg3StyleError("XX000"),
    psycopg2.OperationalError("server closed the connection unexpectedly"),
    RuntimeError("bug"),
])
def test_connection_or_internal_error_in_079_check_is_not_downgraded(monkeypatch, error):
    enable(monkeypatch)
    with pytest.raises(type(error)):
        run_079_section(monkeypatch, SchemaCursor(ready=True, error=error))


def test_strict_startup_still_fails_when_079_check_loses_connection(monkeypatch):
    enable(monkeypatch)
    monkeypatch.setenv("PLAYMATE_SCHEMA_CHECK", "strict")

    def run_check():
        raise Psycopg3StyleError("08006")

    monkeypatch.setattr(schema_check, "run_check", run_check)
    with pytest.raises(RuntimeError):
        schema_check.startup_check()
