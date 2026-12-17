"""익명 쪽지 DM 알림 후보 등록(#250, 2단계)을 실제 PostgreSQL과 실제 HTTP 경로로 검증한다.

PLAYMATE_LOCAL_TEST_DB_URL에 로컬 일회용 테스트 DB(127.0.0.1/localhost, DB 이름에 test 포함)를 줄 때만 실행한다.
074와 079가 적용된 DB가 필요하다(없으면 건너뜀). 공용·운영 DB와 실제 Discord는 사용하지 않는다.
079 이전 DB 동작은 테스트 DB를 복제한 임시 DB(이름에 test 포함)에 079 롤백을 적용해 확인하고, 끝나면 지운다.
테스트가 만든 회원·게시판·게시글·대화방·쪽지·알림은 끝날 때 지운다.

계정: A 게시글 작성자(받는 사람), B 발신자, C 제3자
"""
import asyncio
import logging
import os
import re
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx
import psycopg2
import pytest
from app.core import anonymous_message_dm as dm_config
from app.core import db_connect, schema_check
from app.core.db_connect import db_cursor
from app.core.message_policy import UNANSWERED_PER_CONVERSATION
from app.main import app
from app.services import member_service, message_service, notification_writer
from psycopg2.extras import RealDictCursor

from backend.tests.local_test_db import require_local_test_db_url, skip_unless_tables
from backend.tests.session_auth import session_headers

SQL_DIR = Path(__file__).resolve().parents[3] / "database" / "sql"
FLAG = dm_config.FLAG_ENV
SECRET_BODY = "알림에 나오면 안 되는 본문 3a9c"
# 복구 대상인 실제 FK 위반(23503) 장애 주입: 없는 쪽지 번호를 넣는다(ON CONFLICT는 FK 위반을 감추지 않는다).
FK_VIOLATION_SQL = """
    INSERT INTO public.notifications (receiver_member_id, actor_member_id, notification_type, message_id)
    SELECT am.receiver_member_id, am.sender_member_id, 'ANONYMOUS_MESSAGE', am.message_id + 1000000000000
    FROM public.anonymous_messages AS am WHERE am.message_id = %s
    ON CONFLICT (message_id) WHERE message_id IS NOT NULL DO NOTHING"""
# 복구 대상인 실제 CHECK 위반(23514): chk_notifications_message_target(post_id를 함께 넣음)
CHECK_VIOLATION_SQL = """
    INSERT INTO public.notifications (receiver_member_id, actor_member_id, notification_type, message_id, post_id)
    SELECT am.receiver_member_id, am.sender_member_id, 'ANONYMOUS_MESSAGE', am.message_id, am.source_post_id
    FROM public.anonymous_messages AS am WHERE am.message_id = %s
    ON CONFLICT (message_id) WHERE message_id IS NOT NULL DO NOTHING"""


def set_db_env(monkeypatch, url):
    target = urlsplit(url)
    db_connect.close_pool()
    for key, value in {
        "DB_HOST": target.hostname, "DB_PORT": str(target.port or 5432),
        "DB_USER": target.username or "postgres", "DB_PASSWORD": target.password or "unused",
        "DB_NAME": target.path.lstrip("/"), "DB_SSLMODE": "disable", "APP_ENV": "test",
    }.items():
        monkeypatch.setenv(key, value)


def schema_ready(cursor) -> bool:
    return dm_config.query_schema_ready(cursor)


def seed(marker):
    with db_cursor(commit=True) as cursor:
        skip_unless_tables(cursor, "members", "boards", "posts", "anonymous_messages", "anonymous_conversations",
                           "notifications")
        members = {}
        for key in ("A", "B", "C"):
            cursor.execute(
                """INSERT INTO members (nickname, discord_id, member_status)
                   VALUES (%s, %s, 'ACTIVE') RETURNING member_id""",
                (f"실명{key}-{marker}", f"discord{key}-{marker}"),
            )
            members[key] = cursor.fetchone()["member_id"]
        cursor.execute("INSERT INTO boards (board_name, created_by) VALUES (%s, %s) RETURNING board_id",
                       (marker[:40], members["A"]))
        board_id = cursor.fetchone()["board_id"]
        posts = []
        for index in range(4):
            cursor.execute(
                """INSERT INTO posts (board_id, author_member_id, post_type, title, body, post_status, source_type)
                   VALUES (%s, %s, 'BOARD', %s, 'body', 'PUBLISHED', 'USER') RETURNING post_id""",
                (board_id, members["A"], f"A의 글 {index} {marker}"),
            )
            posts.append(cursor.fetchone()["post_id"])
    return members, board_id, posts


def cleanup(members, board_id, posts):
    with db_cursor(commit=True) as cursor:
        ids = list(members.values())
        cursor.execute("DELETE FROM notifications WHERE receiver_member_id = ANY(%s) OR actor_member_id = ANY(%s)",
                       (ids, ids))
        cursor.execute("DELETE FROM anonymous_messages WHERE sender_member_id = ANY(%s) OR receiver_member_id = ANY(%s)",
                       (ids, ids))
        cursor.execute("DELETE FROM anonymous_conversations WHERE starter_member_id = ANY(%s)"
                       " OR recipient_member_id = ANY(%s)", (ids, ids))
        cursor.execute("DELETE FROM posts WHERE post_id = ANY(%s)", (posts,))
        cursor.execute("DELETE FROM boards WHERE board_id = %s", (board_id,))
        cursor.execute("DELETE FROM members WHERE member_id = ANY(%s)", (ids,))


@pytest.fixture
def env(monkeypatch):
    url = require_local_test_db_url()
    set_db_env(monkeypatch, url)
    monkeypatch.setenv(FLAG, "true")
    dm_config.reset_for_tests()
    app.dependency_overrides.clear()
    marker = f"t250-{uuid.uuid4().hex[:10]}"
    members, board_id, posts = seed(marker)
    with db_cursor(read_only=True) as cursor:
        ready = schema_ready(cursor)
    if not ready:
        cleanup(members, board_id, posts)
        db_connect.close_pool()
        pytest.skip("테스트 DB에 079가 적용되어 있지 않습니다")
    headers = {key: session_headers(mid, f"discord{key}-{marker}") for key, mid in members.items()}
    try:
        yield {"url": url, "members": members, "posts": posts, "headers": headers, "marker": marker}
    finally:
        cleanup(members, board_id, posts)
        db_connect.close_pool()
        dm_config.reset_for_tests()


def http(method, url, headers=None, **kwargs):
    async def call():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, url, headers=headers, **kwargs)

    return asyncio.run(call())


def send(env, who, post_index=0, body="안녕하세요", client_id=None):
    return http("POST", "/api/messages", env["headers"][who], json={
        "source_type": "POST", "source_id": env["posts"][post_index], "body": body,
        "client_message_id": client_id or str(uuid.uuid4()),
    })


def reply(env, who, conversation_id, body="답장입니다", client_id=None):
    return http("POST", f"/api/messages/conversations/{conversation_id}/messages", env["headers"][who], json={
        "body": body, "client_message_id": client_id or str(uuid.uuid4()),
    })


def created(response):
    assert response.status_code == 201, response.text
    return response.json()


def notifications(env):
    ids = list(env["members"].values())
    with db_cursor(read_only=True) as cursor:
        cursor.execute(
            """SELECT n.receiver_member_id, n.actor_member_id, n.notification_type, n.message_id, n.post_id,
                      n.comment_id, n.status, n.retry_count
               FROM notifications AS n
               WHERE n.receiver_member_id = ANY(%s) OR n.actor_member_id = ANY(%s)
               ORDER BY n.notification_id""",
            (ids, ids),
        )
        return cursor.fetchall()


def message_row(message_id):
    with db_cursor(read_only=True) as cursor:
        cursor.execute("""SELECT message_id, conversation_id, sender_member_id, receiver_member_id, hidden_for_receiver
                          FROM anonymous_messages WHERE message_id = %s""", (message_id,))
        return cursor.fetchone()


def conversation_row(conversation_id):
    with db_cursor(read_only=True) as cursor:
        cursor.execute("""SELECT starter_last_message_id, recipient_last_message_id
                          FROM anonymous_conversations WHERE conversation_id = %s""", (conversation_id,))
        return cursor.fetchone()


def patch_writer_sql(monkeypatch, sql):
    monkeypatch.setattr(message_service.notification_writer, "ANONYMOUS_MESSAGE_NOTIFICATION_SQL", sql)


def assert_safe_logs(caplog, env):
    text = caplog.text
    for secret in [SECRET_BODY, env["marker"], "DETAIL"]:
        assert secret not in text
    # 회원 ID는 숫자 단위로 비교한다(예: ID 55가 SQLSTATE 55P03의 일부로 잘못 걸리지 않게).
    for member_id in env["members"].values():
        assert not re.search(rf"(?<![0-9A-Za-z]){member_id}(?![0-9A-Za-z])", text)


def own_connection(env):
    """풀과 별개인 전용 연결. 시간 제한 복원을 같은 트랜잭션 안에서 직접 확인한다."""
    connection = psycopg2.connect(env["url"])
    connection.cursor_factory = RealDictCursor
    return connection


# ---------------------------------------------------------------- 1~3. 최초 발송·답장
def test_01_first_message_creates_pending_candidate(env):
    sent = created(send(env, "B", body=SECRET_BODY))
    m = env["members"]
    assert notifications(env) == [{
        "receiver_member_id": m["A"], "actor_member_id": m["B"], "notification_type": "ANONYMOUS_MESSAGE",
        "message_id": sent["id"], "post_id": None, "comment_id": None, "status": "PENDING", "retry_count": 0,
    }]


def test_02_reply_creates_candidate_for_counterpart(env):
    sent = created(send(env, "B"))
    answered = created(reply(env, "A", sent["conversation_id"]))
    rows = notifications(env)
    assert [(r["receiver_member_id"], r["actor_member_id"], r["message_id"]) for r in rows] == [
        (env["members"]["A"], env["members"]["B"], sent["id"]),
        (env["members"]["B"], env["members"]["A"], answered["id"]),
    ]


def test_03_receiver_and_sender_come_from_saved_message(env):
    first = created(send(env, "B"))
    second = created(reply(env, "A", first["conversation_id"]))
    third = created(reply(env, "B", first["conversation_id"]))
    by_message = {row["message_id"]: row for row in notifications(env)}
    for message in (first, second, third):
        saved = message_row(message["id"])
        assert by_message[message["id"]]["receiver_member_id"] == saved["receiver_member_id"]
        assert by_message[message["id"]]["actor_member_id"] == saved["sender_member_id"]


# ---------------------------------------------------------------- 4~8. 쪽지마다 독립·제한 유지
def test_04_each_message_gets_independent_candidate(env):
    sent = [created(send(env, "B")) for _ in range(3)]
    assert [row["message_id"] for row in notifications(env)] == [item["id"] for item in sent]


def test_05_same_body_twice_creates_two_candidates(env):
    a = created(send(env, "B", body="같은 본문"))
    b = created(send(env, "B", body="같은 본문"))
    assert a["id"] != b["id"]
    assert len(notifications(env)) == 2


def test_06_ten_candidates_within_unanswered_limit(env):
    # 대화방당 답장 전 연속 5개 제한을 지키며 두 대화방(서로 다른 글)에 5개씩 보낸다. 제한을 우회하지 않는다.
    assert UNANSWERED_PER_CONVERSATION == 5
    sent = [created(send(env, "B", post_index=index // 5)) for index in range(10)]
    assert len({item["conversation_id"] for item in sent}) == 2
    rows = notifications(env)
    assert len(rows) == 10 and len({row["message_id"] for row in rows}) == 10
    assert {row["receiver_member_id"] for row in rows} == {env["members"]["A"]}


def test_07_candidates_do_not_depend_on_unread_state(env):
    first = created(send(env, "B"))
    created(send(env, "B"))  # A가 읽지 않은 상태에서도 등록
    read = http("PATCH", f"/api/messages/conversations/{first['conversation_id']}/read", env["headers"]["A"],
                json={"last_message_id": first["id"] + 1000})
    assert read.status_code == 200, read.text
    created(send(env, "B"))  # 읽은 뒤에도 등록
    assert len(notifications(env)) == 3


def test_08_send_limit_rejection_creates_no_candidate(env):
    for _ in range(UNANSWERED_PER_CONVERSATION):
        created(send(env, "B"))
    rejected = send(env, "B")
    assert rejected.status_code == 429
    assert len(notifications(env)) == UNANSWERED_PER_CONVERSATION


# ---------------------------------------------------------------- 9. 숨김 쪽지
def test_09_hidden_message_creates_no_candidate(env):
    sent = created(send(env, "B"))
    block = http("POST", f"/api/messages/conversations/{sent['conversation_id']}/block", env["headers"]["A"])
    assert block.status_code == 200, block.text
    hidden = created(send(env, "B"))  # 보낸 사람에게는 평소와 같은 성공 응답
    assert message_row(hidden["id"])["hidden_for_receiver"] is True
    assert [row["message_id"] for row in notifications(env)] == [sent["id"]]


def test_09b_writer_itself_skips_hidden_message(env):
    sent = created(send(env, "B"))
    with db_cursor(commit=True) as cursor:
        cursor.execute("DELETE FROM notifications WHERE message_id = %s", (sent["id"],))
        cursor.execute("UPDATE anonymous_messages SET hidden_for_receiver = TRUE WHERE message_id = %s", (sent["id"],))
        assert notification_writer.save_anonymous_message_notification(cursor, sent["id"]) is False
    assert notifications(env) == []


# ---------------------------------------------------------------- 10~12. 중복 방지
def test_10_resend_with_same_client_id_creates_no_duplicate(env):
    key = str(uuid.uuid4())
    first = created(send(env, "B", client_id=key))
    again = created(send(env, "B", client_id=key))
    assert first == again
    conversation = first["conversation_id"]
    reply_key = str(uuid.uuid4())
    answered = created(reply(env, "A", conversation, client_id=reply_key))
    assert created(reply(env, "A", conversation, client_id=reply_key))["id"] == answered["id"]
    assert [row["message_id"] for row in notifications(env)] == [first["id"], answered["id"]]


def test_11_concurrent_same_client_id_creates_one_candidate(env):
    key = uuid.uuid4()
    barrier = threading.Barrier(2)
    results, errors = [], []

    def worker():
        try:
            barrier.wait(timeout=5)
            results.append(message_service.send_message(env["members"]["B"], "POST", env["posts"][0], "동시", key))
        except Exception as exc:  # noqa: BLE001 - 실패를 메인 스레드에서 검사한다
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert errors == [] and len(results) == 2
    assert results[0]["id"] == results[1]["id"]
    assert [row["message_id"] for row in notifications(env)] == [results[0]["id"]]


def test_12_writer_recall_does_not_duplicate(env):
    sent = created(send(env, "B"))
    with db_cursor(commit=True) as cursor:
        assert notification_writer.save_anonymous_message_notification(cursor, sent["id"]) is False
        assert notification_writer.save_anonymous_message_notification(cursor, sent["id"]) is False
    assert len(notifications(env)) == 1


def test_12b_writer_returns_true_only_when_inserted(env):
    sent = created(send(env, "B"))
    with db_cursor(commit=True) as cursor:
        cursor.execute("DELETE FROM notifications WHERE message_id = %s", (sent["id"],))
        assert notification_writer.save_anonymous_message_notification(cursor, sent["id"]) is True
        assert notification_writer.save_anonymous_message_notification(cursor, 0) is False  # 없는 쪽지
    assert len(notifications(env)) == 1


# ---------------------------------------------------------------- 13~17. 트랜잭션·SAVEPOINT·시간 제한
def test_13_rollback_of_message_transaction_leaves_no_candidate(env, monkeypatch):
    original = message_service._register_dm_notification
    registered = []

    def register_then_fail(cursor, message_id):
        original(cursor, message_id)
        registered.append(message_id)
        raise RuntimeError("강제 롤백")

    monkeypatch.setattr(message_service, "_register_dm_notification", register_then_fail)
    key = uuid.uuid4()
    with pytest.raises(RuntimeError):
        message_service.send_message(env["members"]["B"], "POST", env["posts"][0], "롤백", key)
    assert registered  # 알림까지 등록한 뒤 실패
    assert message_row(registered[0]) is None
    assert notifications(env) == []


def test_14_notification_failure_keeps_message_and_conversation(env, monkeypatch, caplog):
    # 장애 주입을 22012(복구 대상 아님)에서 실제 복구 대상인 FK 위반(23503)으로 바꿨다. 검증 목적은 같다.
    patch_writer_sql(monkeypatch, FK_VIOLATION_SQL)
    with caplog.at_level(logging.WARNING):
        sent = created(send(env, "B", body=SECRET_BODY))
    assert message_row(sent["id"]) is not None
    assert conversation_row(sent["conversation_id"]) == {
        "starter_last_message_id": sent["id"], "recipient_last_message_id": sent["id"],
    }
    assert notifications(env) == []
    assert "category=constraint" in caplog.text and "sqlstate=23503" in caplog.text
    assert_safe_logs(caplog, env)


def test_14b_unlisted_sql_error_is_not_swallowed(env, monkeypatch, caplog):
    # 22012는 PostgreSQL에서 SAVEPOINT로 되돌릴 수는 있지만 서비스가 복구하기로 정한 오류가 아니다.
    # → 쪽지 트랜잭션 전체가 기존 db_cursor 처리대로 롤백되고 예외가 그대로 올라간다.
    patch_writer_sql(monkeypatch, "SELECT 1 / 0 WHERE %s IS NOT NULL")
    key = uuid.uuid4()
    with caplog.at_level(logging.WARNING), pytest.raises(psycopg2.errors.DivisionByZero):
        message_service.send_message(env["members"]["B"], "POST", env["posts"][0], SECRET_BODY, key)
    with db_cursor(read_only=True) as cursor:
        cursor.execute("SELECT count(*) AS n FROM anonymous_messages WHERE sender_member_id = %s",
                       (env["members"]["B"],))
        assert cursor.fetchone()["n"] == 0
    assert notifications(env) == []
    assert "notification skipped" not in caplog.text
    assert_safe_logs(caplog, env)


def test_15_check_violation_is_recovered(env, monkeypatch, caplog):
    # 실제 chk_notifications_message_target 위반(post_id를 함께 넣음) → 23514
    patch_writer_sql(monkeypatch, CHECK_VIOLATION_SQL)
    with caplog.at_level(logging.WARNING):
        sent = created(send(env, "B", body=SECRET_BODY))
    assert message_row(sent["id"]) is not None and notifications(env) == []
    assert "category=constraint" in caplog.text and "sqlstate=23514" in caplog.text
    assert_safe_logs(caplog, env)


def test_16_lock_wait_is_limited(env, caplog):
    created(send(env, "B"))  # 준비 상태를 먼저 확인해 둔다
    holder = psycopg2.connect(env["url"])
    try:
        with holder.cursor() as cursor:
            cursor.execute("LOCK TABLE public.notifications IN SHARE MODE")  # 알림 INSERT만 기다리게 한다
        started = time.monotonic()
        with caplog.at_level(logging.WARNING):
            sent = created(send(env, "B", body=SECRET_BODY))
        elapsed = time.monotonic() - started
    finally:
        holder.rollback()
        holder.close()
    assert elapsed < 3
    assert message_row(sent["id"]) is not None
    assert sent["id"] not in [row["message_id"] for row in notifications(env)]
    assert "category=lock_timeout" in caplog.text and "sqlstate=55P03" in caplog.text
    assert_safe_logs(caplog, env)


def test_17_statement_time_is_limited(env, monkeypatch, caplog):
    patch_writer_sql(monkeypatch, "SELECT pg_sleep(5) WHERE %s IS NOT NULL")
    started = time.monotonic()
    with caplog.at_level(logging.WARNING):
        sent = created(send(env, "B", body=SECRET_BODY))
    elapsed = time.monotonic() - started
    assert elapsed < 3
    assert message_row(sent["id"]) is not None and notifications(env) == []
    assert "category=query_canceled" in caplog.text and "sqlstate=57014" in caplog.text
    assert_safe_logs(caplog, env)


def _message_without_candidate(env):
    sent = created(send(env, "B"))
    with db_cursor(commit=True) as cursor:
        cursor.execute("DELETE FROM notifications WHERE message_id = %s", (sent["id"],))
    return sent["id"]


def _settings(cursor):
    cursor.execute("SELECT current_setting('lock_timeout') AS l, current_setting('statement_timeout') AS s")
    row = cursor.fetchone()
    return row["l"], row["s"]


def test_18_timeouts_restored_after_success_and_not_leaked(env):
    message_id = _message_without_candidate(env)
    connection = own_connection(env)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SET lock_timeout = '4s'")  # 세션 값
            connection.commit()
            cursor.execute("SET LOCAL statement_timeout = '7s'")  # 트랜잭션 값
            assert _settings(cursor) == ("4s", "7s")
            message_service._register_dm_notification(cursor, message_id)
            assert _settings(cursor) == ("4s", "7s")
            connection.commit()
            assert _settings(cursor) == ("4s", "0")  # SET LOCAL은 트랜잭션과 함께 끝난다
    finally:
        connection.close()
    assert [row["message_id"] for row in notifications(env)] == [message_id]
    # 풀 연결(최대 2개)을 동시에 빌려 알림 구간 값이 남지 않았는지 본다.
    with db_cursor() as first, db_cursor() as second:
        for cursor in (first, second):
            assert _settings(cursor) == ("0", "0")


def test_19_timeouts_restored_after_rollback(env, monkeypatch):
    message_id = _message_without_candidate(env)
    patch_writer_sql(monkeypatch, CHECK_VIOLATION_SQL)  # 복구 대상(23514)으로 ROLLBACK TO 경로를 탄다
    connection = own_connection(env)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL lock_timeout = '3s'")
            assert _settings(cursor) == ("3s", "0")
            message_service._register_dm_notification(cursor, message_id)
            assert _settings(cursor) == ("3s", "0")
            cursor.execute("SELECT 1 AS ok")  # 트랜잭션이 정상 상태로 남아 있다
            assert cursor.fetchone()["ok"] == 1
            connection.commit()
    finally:
        connection.close()
    assert notifications(env) == []


@pytest.mark.parametrize("lock,statement,expected", [
    (None, None, ("250ms", "500ms")),
    ("100ms", "200ms", ("100ms", "200ms")),
    ("5s", "300ms", ("250ms", "300ms")),
])
def test_20_scoped_timeouts_never_loosen_stricter_values(env, monkeypatch, lock, statement, expected):
    message_id = _message_without_candidate(env)
    seen = []

    def observe(cursor, message_id):
        seen.append(_settings(cursor))
        return False

    monkeypatch.setattr(message_service.notification_writer, "save_anonymous_message_notification", observe)
    dm_config.remember_schema_ready(True)
    connection = own_connection(env)
    try:
        with connection.cursor() as cursor:
            if lock:
                cursor.execute("SELECT set_config('lock_timeout', %s, true), set_config('statement_timeout', %s, true)",
                               (lock, statement))
            before = _settings(cursor)
            message_service._register_dm_notification(cursor, message_id)
            assert _settings(cursor) == before
            connection.rollback()
    finally:
        connection.close()
    assert seen == [expected]


# ---------------------------------------------------------------- 21~23. 플래그·079 이전 DB
def test_21_flag_off_runs_no_notification_sql(env, monkeypatch):
    monkeypatch.setenv(FLAG, "false")
    monkeypatch.setattr(message_service, "_register_dm_notification", lambda *a: pytest.fail("OFF인데 알림 등록"))
    monkeypatch.setattr(dm_config, "query_schema_ready", lambda *a: pytest.fail("OFF인데 준비 확인"))
    sent = created(send(env, "B"))
    created(reply(env, "A", sent["conversation_id"]))
    assert notifications(env) == []


@pytest.fixture
def pre079(env, monkeypatch):
    """테스트 DB를 복제한 임시 DB에서 079를 되돌린다. 원래 테스트 DB는 바꾸지 않는다."""
    source = urlsplit(env["url"])
    name = f"pre079_{uuid.uuid4().hex[:8]}_test"
    db_connect.close_pool()
    # 복제 원본에 접속이 남아 있으면 TEMPLATE 복제가 실패하므로 관리 연결은 postgres DB로 연다.
    admin = psycopg2.connect(urlunsplit(source._replace(path="/postgres")))
    admin.autocommit = True
    try:
        with admin.cursor() as cursor:
            try:
                cursor.execute(f'CREATE DATABASE "{name}" TEMPLATE "{source.path.lstrip("/")}"')
            except psycopg2.Error as exc:
                pytest.skip(f"복제 DB를 만들 수 없습니다({type(exc).__name__})")
        clone_url = urlunsplit(source._replace(path=f"/{name}"))
        clone = psycopg2.connect(clone_url)
        clone.autocommit = True
        try:
            with clone.cursor() as cursor:
                cursor.execute("DELETE FROM public.notifications WHERE message_id IS NOT NULL")
                cursor.execute((SQL_DIR / "079_anonymous_message_dm_notifications_rollback.sql").read_text("utf-8"))
                cursor.execute("""SELECT count(*) FROM pg_attribute WHERE attrelid = 'public.notifications'::regclass
                                  AND attname = 'message_id' AND NOT attisdropped""")
                assert cursor.fetchone()[0] == 0
        finally:
            clone.close()
        set_db_env(monkeypatch, clone_url)
        dm_config.reset_for_tests()
        yield
    finally:
        db_connect.close_pool()
        with admin.cursor() as cursor:
            cursor.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.close()
        set_db_env(monkeypatch, env["url"])


def pre079_notification_count(env):
    ids = list(env["members"].values())
    with db_cursor(read_only=True) as cursor:
        cursor.execute("SELECT count(*) AS n FROM notifications WHERE receiver_member_id = ANY(%s)", (ids,))
        return cursor.fetchone()["n"]


def test_22_flag_off_on_pre079_db_works(env, pre079, monkeypatch):
    monkeypatch.setenv(FLAG, "false")
    sent = created(send(env, "B"))
    created(reply(env, "A", sent["conversation_id"]))
    assert pre079_notification_count(env) == 0
    assert dm_config.cached_schema_ready() is None  # OFF이면 확인조차 하지 않는다


def test_23_flag_on_on_pre079_db_keeps_messaging(env, pre079, caplog):
    with caplog.at_level(logging.WARNING):
        sent = created(send(env, "B", body=SECRET_BODY))
        answered = created(reply(env, "A", sent["conversation_id"]))
        created(send(env, "B"))
    assert message_row(sent["id"]) is not None and message_row(answered["id"]) is not None
    assert pre079_notification_count(env) == 0
    assert dm_config.cached_schema_ready() is False
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "079" in r.getMessage()]
    assert len(warnings) == 1  # 쪽지마다 반복하지 않는다
    assert_safe_logs(caplog, env)


# ---------------------------------------------------------------- 24~25. 탈퇴·응답 계약
def test_24_withdrawal_deletes_candidates_and_cascade_on_message_delete(env):
    m = env["members"]
    # 쪽지 행이 지워지면 FK ON DELETE CASCADE로 알림도 지워진다.
    other = created(send(env, "C"))
    assert len(notifications(env)) == 1
    with db_cursor(commit=True) as cursor:
        cursor.execute("DELETE FROM anonymous_messages WHERE message_id = %s", (other["id"],))
    assert notifications(env) == []
    # 탈퇴: 받는 사람·보낸 사람 어느 쪽이든 탈퇴 회원의 알림을 기존 흐름대로 삭제한다. 쪽지는 남는다.
    to_a = created(send(env, "B"))
    to_b = created(reply(env, "A", to_a["conversation_id"]))
    assert len(notifications(env)) == 2
    assert member_service.withdraw_member(m["A"], f"discordA-{env['marker']}") is True
    assert notifications(env) == []
    assert message_row(to_a["id"]) is not None and message_row(to_b["id"]) is not None


def test_25_api_response_contract_is_unchanged(env, monkeypatch):
    on_send = send(env, "B", body="계약")
    on_reply = reply(env, "A", on_send.json()["conversation_id"], body="계약 답장")
    monkeypatch.setenv(FLAG, "false")
    off_send = send(env, "B", post_index=1, body="계약")
    off_reply = reply(env, "A", off_send.json()["conversation_id"], body="계약 답장")
    assert on_send.status_code == off_send.status_code == 201
    assert on_reply.status_code == off_reply.status_code == 201
    assert set(on_send.json()) == set(off_send.json()) == {"id", "created_at", "conversation_id"}
    assert set(on_reply.json()) == set(off_reply.json()) == {"id", "body", "created_at", "is_mine", "conversation_id"}
    assert on_reply.json()["body"] == "계약 답장" and on_reply.json()["is_mine"] is True


def test_26_no_identity_or_body_in_notification_row(env):
    created(send(env, "B", body=SECRET_BODY))
    with db_cursor(read_only=True) as cursor:
        cursor.execute("SELECT * FROM notifications WHERE receiver_member_id = %s", (env["members"]["A"],))
        row = cursor.fetchone()
    assert SECRET_BODY not in str(row) and env["marker"] not in str(row)
    assert row["error_message"] is None and row["sent_at"] is None



# ---------------------------------------------------------------- 27. 079 준비 상태 검사(잘못된 스키마)
# 각 경우를 한 트랜잭션 안에서 DDL로 만든 뒤 준비 상태를 확인하고 ROLLBACK한다(DDL도 되돌려진다).
DROP_079 = """
    DROP INDEX public.uq_notifications_anonymous_message;
    ALTER TABLE public.notifications DROP CONSTRAINT fk_notifications_message_id,
        DROP CONSTRAINT chk_notifications_message_target, DROP CONSTRAINT chk_notifications_type,
        DROP COLUMN message_id,
        ADD CONSTRAINT chk_notifications_type CHECK (notification_type IN ('COMMENT','REPLY','REACTION'));
"""
BROKEN_SCHEMAS = {
    "normal_079": ("", True),
    "079_not_applied": (DROP_079, False),
    "type_check_mentions_but_rejects_new_type": ("""
        ALTER TABLE public.notifications DROP CONSTRAINT chk_notifications_message_target,
            DROP CONSTRAINT chk_notifications_type,
            ADD CONSTRAINT chk_notifications_type CHECK (notification_type IN ('COMMENT','REPLY','REACTION')
                AND notification_type <> 'ANONYMOUS_MESSAGE'),
            ADD CONSTRAINT chk_notifications_message_target CHECK ((notification_type = 'ANONYMOUS_MESSAGE'
                AND message_id IS NOT NULL AND post_id IS NULL AND comment_id IS NULL)
                OR (notification_type <> 'ANONYMOUS_MESSAGE' AND message_id IS NULL));""", False),
    "target_check_without_comment_condition": ("""
        ALTER TABLE public.notifications DROP CONSTRAINT chk_notifications_message_target,
            ADD CONSTRAINT chk_notifications_message_target CHECK ((notification_type = 'ANONYMOUS_MESSAGE'
                AND message_id IS NOT NULL AND post_id IS NULL)
                OR (notification_type <> 'ANONYMOUS_MESSAGE' AND message_id IS NULL));""", False),
    "target_check_wrong_grouping": ("""
        ALTER TABLE public.notifications DROP CONSTRAINT chk_notifications_message_target,
            ADD CONSTRAINT chk_notifications_message_target CHECK (notification_type = 'ANONYMOUS_MESSAGE'
                AND (message_id IS NOT NULL AND post_id IS NULL AND comment_id IS NULL
                OR notification_type <> 'ANONYMOUS_MESSAGE') AND message_id IS NULL);""", False),
    "target_check_not_valid": ("""
        ALTER TABLE public.notifications DROP CONSTRAINT chk_notifications_message_target,
            ADD CONSTRAINT chk_notifications_message_target CHECK ((notification_type = 'ANONYMOUS_MESSAGE'
                AND message_id IS NOT NULL AND post_id IS NULL AND comment_id IS NULL)
                OR (notification_type <> 'ANONYMOUS_MESSAGE' AND message_id IS NULL)) NOT VALID;""", False),
    "fk_wrong_referenced_column": ("""
        ALTER TABLE public.anonymous_messages ADD COLUMN alt_message_id BIGINT UNIQUE;
        ALTER TABLE public.notifications DROP CONSTRAINT fk_notifications_message_id,
            ADD CONSTRAINT fk_notifications_message_id FOREIGN KEY (message_id)
                REFERENCES public.anonymous_messages(alt_message_id) ON DELETE CASCADE;""", False),
    "fk_without_on_delete_cascade": ("""
        ALTER TABLE public.notifications DROP CONSTRAINT fk_notifications_message_id,
            ADD CONSTRAINT fk_notifications_message_id FOREIGN KEY (message_id)
                REFERENCES public.anonymous_messages(message_id);""", False),
    "fk_missing": ("ALTER TABLE public.notifications DROP CONSTRAINT fk_notifications_message_id;", False),
    "unique_index_wrong_predicate": ("""
        DROP INDEX public.uq_notifications_anonymous_message;
        CREATE UNIQUE INDEX uq_notifications_anonymous_message ON public.notifications (message_id)
            WHERE message_id > 0;""", False),
    "index_not_unique": ("""
        DROP INDEX public.uq_notifications_anonymous_message;
        CREATE INDEX uq_notifications_anonymous_message ON public.notifications (message_id)
            WHERE message_id IS NOT NULL;""", False),
    "unique_index_with_extra_column": ("""
        DROP INDEX public.uq_notifications_anonymous_message;
        CREATE UNIQUE INDEX uq_notifications_anonymous_message ON public.notifications (message_id, receiver_member_id)
            WHERE message_id IS NOT NULL;""", False),
    "message_id_integer": ("""
        ALTER TABLE public.notifications DROP CONSTRAINT fk_notifications_message_id;
        ALTER TABLE public.notifications ALTER COLUMN message_id TYPE INTEGER;""", False),
    "message_id_not_null": ("""
        DELETE FROM public.notifications;
        ALTER TABLE public.notifications ALTER COLUMN message_id SET NOT NULL;""", False),
    # 정규화 덕분에 notification_type이 varchar(022)가 아니라 text여도 올바른 079는 준비 완료다.
    "notification_type_as_text": ("ALTER TABLE public.notifications ALTER COLUMN notification_type TYPE TEXT;", True),
}


@pytest.mark.parametrize("case", list(BROKEN_SCHEMAS))
def test_27_readiness_rejects_broken_079_schema(env, case):
    ddl, expected = BROKEN_SCHEMAS[case]
    connection = psycopg2.connect(env["url"])
    try:
        with connection.cursor() as cursor:
            if ddl:
                # 같은 트랜잭션 안에서만 비운다(끝에서 ROLLBACK). 기존 행 때문에 제약 추가가 실패하지 않게 한다.
                cursor.execute("DELETE FROM public.notifications")
                cursor.execute(ddl)
            assert dm_config.query_schema_ready(cursor) is expected
    finally:
        connection.rollback()
        connection.close()
    with db_cursor(read_only=True) as cursor:
        assert dm_config.query_schema_ready(cursor) is True  # 원래 스키마는 그대로


# ---------------------------------------------------------------- 28. 실제 startup_check·앱 lifespan 경로
def point_startup_check_db(monkeypatch, url):
    """run_check가 쓰는 backend.app.core.database의 접속 값(가져올 때 고정됨)을 테스트 DB로 바꾼다."""
    from backend.app.core import database

    target = urlsplit(url)
    for name, value in {"DB_HOST": target.hostname, "DB_PORT": str(target.port or 5432),
                        "DB_USER": target.username, "DB_PASSWORD": target.password,
                        "DB_NAME": target.path.lstrip("/")}.items():
        monkeypatch.setattr(database, name, value)
    monkeypatch.setenv("DB_SSLMODE", "disable")
    monkeypatch.setenv("PLAYMATE_SCHEMA_CHECK", "strict")


def run_startup(monkeypatch, url, flag, caplog):
    point_startup_check_db(monkeypatch, url)
    monkeypatch.setenv(FLAG, flag)
    with caplog.at_level(logging.WARNING):
        result = schema_check.startup_check()
    with caplog.at_level(logging.WARNING):
        report = schema_check.run_check()
    return result, [issue for issue in report.issues if issue.step == "079"], report


def current_db_url(env):
    """env·pre079 fixture가 맞춰 둔 현재 대상 DB(pre079이면 079를 되돌린 복제 DB)."""
    return urlunsplit(urlsplit(env["url"])._replace(path="/" + os.environ["DB_NAME"]))


def baseline_warnings(monkeypatch, url):
    """같은 DB에서 079 단계를 뺀(플래그 OFF) 기존 경고 수. 079와 무관한 기존 경고(예: 024)를 빼고 비교한다."""
    point_startup_check_db(monkeypatch, url)
    monkeypatch.setenv(FLAG, "false")
    report = schema_check.run_check()
    assert report.ok
    return len(report.issues)


@pytest.mark.parametrize("with_079,flag", [(True, "false"), (True, "true"), (False, "false"), (False, "true")])
def test_28_startup_check_strict(env, request, monkeypatch, caplog, with_079, flag):
    if not with_079:
        request.getfixturevalue("pre079")
    url = current_db_url(env)
    baseline = baseline_warnings(monkeypatch, url)
    result, issues, report = run_startup(monkeypatch, url, flag, caplog)
    expected = 1 if (not with_079 and flag == "true") else 0
    assert result == {"status": "ok", "errors": 0, "warnings": baseline + expected}  # strict에서도 기동을 막지 않는다
    assert [(issue.level, issue.step) for issue in issues] == [("warning", "079")] * expected
    assert ("079" in report.checked) is (flag == "true")


@pytest.mark.parametrize("with_079,flag", [(True, "false"), (True, "true"), (False, "false"), (False, "true")])
def test_28_app_lifespan_starts_in_strict_mode(env, request, monkeypatch, with_079, flag):
    """FastAPI 앱의 lifespan(startup_check 포함)을 실제로 실행한다. uvicorn 프로세스 기동은 아니다."""
    if not with_079:
        request.getfixturevalue("pre079")
    url = current_db_url(env)
    baseline = baseline_warnings(monkeypatch, url)
    point_startup_check_db(monkeypatch, url)
    monkeypatch.setenv(FLAG, flag)

    async def start_and_stop():
        async with app.router.lifespan_context(app):
            return dict(app.state.schema_check)

    state = asyncio.run(start_and_stop())
    expected = 1 if (not with_079 and flag == "true") else 0
    assert state == {"status": "ok", "errors": 0, "warnings": baseline + expected}
