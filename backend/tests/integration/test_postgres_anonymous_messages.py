"""익명 쪽지 대화방(#213)을 실제 PostgreSQL과 실제 HTTP 경로(서명 세션 쿠키 → 인증 → 서비스 → DB)로 검증한다.

PLAYMATE_LOCAL_TEST_DB_URL에 로컬 일회용 테스트 DB(127.0.0.1/localhost, DB 이름에 test 포함)를 줄 때만 실행한다.
073_anonymous_conversations.sql까지 적용된 DB가 필요하다(없으면 건너뜀). 공용·운영 DB는 사용하지 않는다.
테스트가 만든 회원·게시판·게시글·댓글·대화방·쪽지는 끝날 때 지운다.

계정
- A: 게시글 작성자(받는 사람), B: 발신자, C: 제3자, D: 비활성(탈퇴) 회원

받은/보낸 쪽지함 API가 대화방 API로 바뀌면서, 기존 시나리오(발송·읽음·권한·검증·중복 방지·롤백)는
같은 검증 조건을 대화방 API로 옮겼다. "같은 글 하루 3개" 테스트는 정책이 바뀌어
"대화방당 답장 전 연속 5개"(동시 요청 포함)와 "새 대화 시작 한도" 테스트로 대체했다(docs/ANONYMOUS_MESSAGES_213.md).
"""
import asyncio
import threading
import uuid
from urllib.parse import urlsplit

import httpx
import psycopg2
import pytest

from app.core import db_connect
from app.core.db_connect import db_cursor
from app.core.message_policy import (
    BODY_MAX_LENGTH,
    CONVERSATION_PAGE_SIZE,
    MESSAGE_PAGE_SIZE,
    NEW_CONVERSATIONS_PER_HOUR,
    SEND_LIMIT_PER_HOUR,
    UNANSWERED_PER_CONVERSATION,
)
from app.main import app
from app.services import message_service
from backend.app.repositories import message_repository
from backend.tests.local_test_db import require_local_test_db_url, skip_unless_tables
from backend.tests.session_auth import session_headers

import backend.app.core.db_connect as backend_db_connect

IDENTITY_KEYS = {"sender_member_id", "receiver_member_id", "member_id", "author_id", "nickname",
                 "discord_id", "email", "profile_image_url", "client_message_id",
                 "starter_member_id", "recipient_member_id", "counterpart_member_id"}


def walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk_keys(item)


@pytest.fixture
def env(monkeypatch):
    url = require_local_test_db_url()
    target = urlsplit(url)
    for owner in (db_connect, backend_db_connect):
        owner.close_pool()
    for key, value in {
        "DB_HOST": target.hostname, "DB_PORT": str(target.port or 5432),
        "DB_USER": target.username or "postgres", "DB_PASSWORD": target.password or "unused",
        "DB_NAME": target.path.lstrip("/"), "DB_SSLMODE": "disable", "APP_ENV": "test",
    }.items():
        monkeypatch.setenv(key, value)
    app.dependency_overrides.clear()

    marker = f"t213-{uuid.uuid4().hex[:10]}"
    with db_cursor(commit=True) as cursor:
        skip_unless_tables(cursor, "members", "boards", "posts", "comments", "anonymous_messages",
                           "anonymous_conversations")
        members = {}
        for key in ("A", "B", "C", "D"):
            cursor.execute(
                """INSERT INTO members (nickname, discord_id, profile_image_url, member_status)
                   VALUES (%s, %s, %s, %s) RETURNING member_id""",
                (f"실명{key}-{marker}", f"discord{key}-{marker}", f"https://cdn.example.com/{key}-{marker}.png",
                 "WITHDRAWN" if key == "D" else "ACTIVE"),
            )
            members[key] = cursor.fetchone()["member_id"]
        cursor.execute("INSERT INTO boards (board_name, created_by) VALUES (%s, %s) RETURNING board_id",
                       (marker[:40], members["A"]))
        board_id = cursor.fetchone()["board_id"]
        # 소속 인증이 필요한 전국 범위 게시판: 소속 없는 C는 읽을 수 없다.
        cursor.execute("""INSERT INTO boards (board_name, created_by, scope_type, read_policy)
                          VALUES (%s, %s, 'NATIONAL', 'SCOPE_ONLY') RETURNING board_id""",
                       (f"n-{marker}"[:40], members["A"]))
        private_board_id = cursor.fetchone()["board_id"]

        def new_post(author, board, title, anonymous=False, status="PUBLISHED"):
            cursor.execute(
                """INSERT INTO posts (board_id, author_member_id, post_type, title, body, post_status,
                                      source_type, is_anonymous)
                   VALUES (%s, %s, 'BOARD', %s, 'body', %s, 'USER', %s) RETURNING post_id""",
                (board, members[author], title, status, anonymous))
            return cursor.fetchone()["post_id"]

        posts = {
            "a": new_post("A", board_id, f"A의 글 {marker}"),
            "a_anon": new_post("A", board_id, f"A의 익명 글 {marker}", anonymous=True),
            "b": new_post("B", board_id, f"B의 글 {marker}"),
            "hidden": new_post("A", board_id, f"숨김 {marker}", status="HIDDEN"),
            "deleted": new_post("A", board_id, f"삭제 {marker}"),
            "private": new_post("A", private_board_id, f"비공개 {marker}"),
            "withdrawn": new_post("D", board_id, f"탈퇴자 글 {marker}"),
        }
        cursor.execute("UPDATE posts SET deleted_at = NOW() WHERE post_id = %s", (posts["deleted"],))
        cursor.execute("""INSERT INTO comments (post_id, author_member_id, body, is_anonymous)
                          VALUES (%s, %s, '익명 댓글', TRUE) RETURNING comment_id""", (posts["b"], members["A"]))
        comment_id = cursor.fetchone()["comment_id"]
        cursor.execute("""INSERT INTO comments (post_id, author_member_id, body, deleted_at)
                          VALUES (%s, %s, '삭제 댓글', NOW()) RETURNING comment_id""", (posts["b"], members["A"]))
        deleted_comment_id = cursor.fetchone()["comment_id"]

    headers = {key: session_headers(mid, f"discord{key}-{marker}") for key, mid in members.items()}
    try:
        yield {"members": members, "posts": posts, "comment": comment_id, "deleted_comment": deleted_comment_id,
               "headers": headers, "marker": marker, "board": board_id}
    finally:
        with db_cursor(commit=True) as cursor:
            ids = list(members.values())
            cursor.execute("DELETE FROM anonymous_messages WHERE sender_member_id = ANY(%s) OR receiver_member_id = ANY(%s)",
                           (ids, ids))
            cursor.execute("DELETE FROM anonymous_conversations WHERE starter_member_id = ANY(%s)"
                           " OR recipient_member_id = ANY(%s)", (ids, ids))
            cursor.execute("DELETE FROM comments WHERE post_id = ANY(%s)", (list(posts.values()),))
            cursor.execute("DELETE FROM posts WHERE post_id = ANY(%s)", (list(posts.values()),))
            cursor.execute("DELETE FROM boards WHERE board_id = ANY(%s)", ([board_id, private_board_id],))
            cursor.execute("DELETE FROM members WHERE member_id = ANY(%s)", (ids,))
        for owner in (db_connect, backend_db_connect):
            owner.close_pool()


def http(method, url, headers=None, **kwargs):
    async def send():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, url, headers=headers, **kwargs)

    return asyncio.run(send())


def send(env, who, source_type, source_id, body="안녕하세요", client_id=None):
    return http("POST", "/api/messages", env["headers"][who], json={
        "source_type": source_type, "source_id": source_id, "body": body,
        "client_message_id": client_id or str(uuid.uuid4()),
    })


def reply(env, who, conversation_id, body="답장입니다", client_id=None):
    return http("POST", f"/api/messages/conversations/{conversation_id}/messages", env["headers"][who], json={
        "body": body, "client_message_id": client_id or str(uuid.uuid4()),
    })


def conversations(env, who, before_id=None):
    url = "/api/messages/conversations" + (f"?before_id={before_id}" if before_id else "")
    response = http("GET", url, env["headers"][who])
    assert response.status_code == 200, response.text
    return response.json()


def messages(env, who, conversation_id, query=""):
    response = http("GET", f"/api/messages/conversations/{conversation_id}/messages{query}", env["headers"][who])
    assert response.status_code == 200, response.text
    return response.json()


def read(env, who, conversation_id, last_message_id):
    return http("PATCH", f"/api/messages/conversations/{conversation_id}/read", env["headers"][who],
                json={"last_message_id": last_message_id})


def unread(env, who):
    response = http("GET", "/api/messages/unread-count", env["headers"][who])
    assert response.status_code == 200
    return response.json()["unread_count"]


def assert_no_identity(env, response):
    """응답 키와 본문 어디에도 상대방 식별 정보가 없어야 한다."""
    data = response.json()
    assert not (set(walk_keys(data)) & IDENTITY_KEYS)
    for key in ("A", "B", "C"):
        assert f"실명{key}-{env['marker']}" not in response.text
        assert f"discord{key}-{env['marker']}" not in response.text
        assert f"cdn.example.com/{key}-{env['marker']}" not in response.text


def make_conversation(cursor, starter, recipient, post_id, source_id=None):
    """API를 거치지 않는 대량 데이터용. source_id는 FK가 없으므로 임의 문맥 키를 줄 수 있다."""
    cursor.execute(
        """INSERT INTO anonymous_conversations (starter_member_id, recipient_member_id, source_type,
                                                source_id, source_post_id)
           VALUES (%s, %s, 'POST', %s, %s) RETURNING conversation_id""",
        (starter, recipient, source_id or post_id, post_id))
    return cursor.fetchone()["conversation_id"]


def insert_raw(cursor, conversation_id, sender, receiver, post_id, body="x"):
    cursor.execute(
        """INSERT INTO anonymous_messages (conversation_id, sender_member_id, receiver_member_id, source_type,
                                           source_post_id, client_message_id, body)
           VALUES (%s, %s, %s, 'POST', %s, %s, %s) RETURNING message_id""",
        (conversation_id, sender, receiver, post_id, str(uuid.uuid4()), body))
    message_id = cursor.fetchone()["message_id"]
    message_repository.touch_conversation(cursor, conversation_id, sender, message_id, False)
    return message_id


def conversation_row(conversation_id):
    with db_cursor(read_only=True) as cursor:
        cursor.execute("SELECT * FROM anonymous_conversations WHERE conversation_id = %s", (conversation_id,))
        return cursor.fetchone()


# 최초 발송 → 대화방 생성 → 목록·상세·메시지 → 답장 → 읽음 → 재발송 시 같은 대화방
def test_end_to_end_conversation_flow(env):
    m, p = env["members"], env["posts"]
    assert unread(env, "A") == 0

    sent = send(env, "B", "POST", p["a"], body="  좋은 글 감사합니다!\n질문이 있어요.  ")
    assert sent.status_code == 201, sent.text
    message_id, cid = sent.json()["id"], sent.json()["conversation_id"]
    assert set(sent.json()) == {"id", "created_at", "conversation_id"}
    assert unread(env, "A") == 1 and unread(env, "B") == 0

    with db_cursor(read_only=True) as cursor:
        cursor.execute("SELECT * FROM anonymous_messages WHERE message_id = %s", (message_id,))
        row = cursor.fetchone()
    # DB에는 실제 발신자·수신자와 앞뒤 공백을 제거한 본문이 저장된다.
    assert row["sender_member_id"] == m["B"] and row["receiver_member_id"] == m["A"]
    assert row["source_type"] == "POST" and row["source_post_id"] == p["a"] and row["source_comment_id"] is None
    assert row["body"] == "좋은 글 감사합니다!\n질문이 있어요." and row["read_at"] is None
    assert row["conversation_id"] == cid
    room = conversation_row(cid)
    assert (room["starter_member_id"], room["recipient_member_id"], room["source_type"], room["source_id"]) == (
        m["B"], m["A"], "POST", p["a"])
    assert room["starter_last_message_id"] == room["recipient_last_message_id"] == message_id

    a_list = http("GET", "/api/messages/conversations", env["headers"]["A"])
    item = a_list.json()["items"][0]
    assert item["id"] == cid and item["unread_count"] == 1 and item["last_is_mine"] is False
    assert item["source_title"].startswith("A의 글") and item["preview"].startswith("좋은 글 감사합니다!")
    assert_no_identity(env, a_list)
    b_list = http("GET", "/api/messages/conversations", env["headers"]["B"])
    assert b_list.json()["items"][0]["id"] == cid
    assert b_list.json()["items"][0]["unread_count"] == 0 and b_list.json()["items"][0]["last_is_mine"] is True
    assert_no_identity(env, b_list)
    assert conversations(env, "C")["items"] == []

    detail = http("GET", f"/api/messages/conversations/{cid}", env["headers"]["A"])
    assert detail.status_code == 200
    assert detail.json()["source_post_id"] == p["a"] and detail.json()["blocked_by_me"] is False
    assert_no_identity(env, detail)

    # 왼쪽/오른쪽 말풍선 판단은 서버의 is_mine 하나로 한다(회원 ID 없음).
    a_messages = http("GET", f"/api/messages/conversations/{cid}/messages", env["headers"]["A"])
    assert [(i["id"], i["is_mine"]) for i in a_messages.json()["items"]] == [(message_id, False)]
    assert_no_identity(env, a_messages)
    assert [i["is_mine"] for i in messages(env, "B", cid)["items"]] == [True]
    # 조회(GET)는 읽음 상태를 바꾸지 않는다.
    assert unread(env, "A") == 1

    # 제3자 C: 대화방 존재 여부도 알 수 없게 모두 404
    for method, url in (("GET", f"/api/messages/conversations/{cid}"),
                        ("GET", f"/api/messages/conversations/{cid}/messages")):
        assert http(method, url, env["headers"]["C"]).status_code == 404
    assert read(env, "C", cid, message_id).status_code == 404
    assert reply(env, "C", cid).status_code == 404
    assert unread(env, "A") == 1

    # 답장: 대화방 ID와 본문만 보낸다. 서버가 상대(B)를 찾는다.
    answered = reply(env, "A", cid, body="네 말씀하세요")
    assert answered.status_code == 201, answered.text
    assert answered.json()["is_mine"] is True and answered.json()["conversation_id"] == cid
    assert_no_identity(env, answered)
    assert unread(env, "B") == 1
    assert conversations(env, "B")["items"][0]["unread_count"] == 1
    assert [(i["body"], i["is_mine"]) for i in messages(env, "A", cid)["items"]] == [
        ("좋은 글 감사합니다!\n질문이 있어요.", False), ("네 말씀하세요", True)]

    # 읽음: 수신자 본인만, 표시한 마지막 메시지까지. 반복해도 최초 시각 유지.
    assert read(env, "B", cid, message_id).json()["unread_count"] == 1     # B가 받은 답장은 아직 안 읽음
    first = read(env, "A", cid, answered.json()["id"])
    assert first.status_code == 200 and first.json()["unread_count"] == 0 and first.json()["total_unread_count"] == 0
    with db_cursor(read_only=True) as cursor:
        cursor.execute("SELECT read_at FROM anonymous_messages WHERE message_id = %s", (message_id,))
        first_read_at = cursor.fetchone()["read_at"]
    assert read(env, "A", cid, answered.json()["id"]).status_code == 200
    with db_cursor(read_only=True) as cursor:
        cursor.execute("SELECT read_at FROM anonymous_messages WHERE message_id = %s", (message_id,))
        assert cursor.fetchone()["read_at"] == first_read_at
    # 발신자에게는 읽음 여부를 알려주지 않는다(메시지 항목에 읽음 필드 없음).
    assert set(messages(env, "B", cid)["items"][0]) == {"id", "body", "created_at", "is_mine"}

    # 같은 글로 다시 보내면 같은 대화방을 쓴다.
    again = send(env, "B", "POST", p["a"], body="한 가지 더요")
    assert again.json()["conversation_id"] == cid
    with db_cursor(read_only=True) as cursor:
        cursor.execute("SELECT COUNT(*)::int AS n FROM anonymous_conversations WHERE starter_member_id = %s",
                       (m["B"],))
        assert cursor.fetchone()["n"] == 1


# 서로 다른 익명 콘텐츠의 대화방은 합치지 않는다(같은 상대여도 같은 사람임이 드러나지 않게).
def test_conversations_are_separated_by_content(env):
    p = env["posts"]
    by_post = send(env, "B", "POST", p["a"]).json()["conversation_id"]
    by_anon_post = send(env, "B", "POST", p["a_anon"]).json()["conversation_id"]
    by_comment = send(env, "B", "COMMENT", env["comment"]).json()["conversation_id"]
    by_c = send(env, "C", "POST", p["a"]).json()["conversation_id"]
    assert len({by_post, by_anon_post, by_comment, by_c}) == 4
    # 받는 사람 A의 목록: 4개 대화방, 최신 순(마지막 메시지 기준)
    assert [item["id"] for item in conversations(env, "A")["items"]] == [by_c, by_comment, by_anon_post, by_post]
    # 오래된 대화방에 새 메시지가 오면 맨 위로 올라간다.
    reply(env, "B", by_post, body="다시 위로")
    assert conversations(env, "A")["items"][0]["id"] == by_post
    # 전체 미읽음 = 대화방별 미읽음 합
    rooms = conversations(env, "A")["items"]
    assert sum(item["unread_count"] for item in rooms) == unread(env, "A") == 5
    # 상대 대화방의 메시지는 섞이지 않는다.
    assert len(messages(env, "A", by_post)["items"]) == 2
    assert len(messages(env, "A", by_c)["items"]) == 1


# 댓글 작성자(익명 댓글)에게 발송 — 실제 작성자 정보는 노출되지 않는다.
def test_comment_author_receives_message_without_identity_leak(env):
    response = send(env, "C", "COMMENT", env["comment"], body="댓글 보고 연락드려요")
    assert response.status_code == 201, response.text
    room = conversations(env, "A")["items"][0]
    assert room["source_type"] == "COMMENT"
    with db_cursor(read_only=True) as cursor:
        cursor.execute("SELECT receiver_member_id, source_post_id, source_comment_id FROM anonymous_messages WHERE message_id=%s",
                       (response.json()["id"],))
        row = cursor.fetchone()
    assert row == {"receiver_member_id": env["members"]["A"], "source_post_id": env["posts"]["b"],
                   "source_comment_id": env["comment"]}
    assert conversation_row(room["id"])["source_id"] == env["comment"]
    assert_no_identity(env, http("GET", "/api/messages/conversations", env["headers"]["C"]))


def test_anonymous_post_author_can_receive(env):
    response = send(env, "B", "POST", env["posts"]["a_anon"])
    assert response.status_code == 201
    assert_no_identity(env, response)
    assert unread(env, "A") == 1


# 자기 자신에게 발송 불가(게시글·댓글 모두)
def test_cannot_message_self(env):
    assert send(env, "A", "POST", env["posts"]["a"]).status_code == 400
    assert send(env, "A", "COMMENT", env["comment"]).status_code == 400
    assert unread(env, "A") == 0
    assert conversations(env, "A")["items"] == []


# 존재하지 않음·삭제·숨김·권한 없음·탈퇴 회원 대상
def test_unavailable_targets_are_rejected(env):
    p = env["posts"]
    assert send(env, "B", "POST", 9_000_000_000_000).status_code == 404
    assert send(env, "B", "COMMENT", 9_000_000_000_000).status_code == 404
    assert send(env, "B", "POST", p["deleted"]).status_code == 404
    assert send(env, "B", "POST", p["hidden"]).status_code == 404
    assert send(env, "B", "COMMENT", env["deleted_comment"]).status_code == 404
    assert send(env, "C", "POST", p["private"]).status_code == 403
    assert send(env, "B", "POST", p["withdrawn"]).status_code == 404
    with db_cursor(read_only=True) as cursor:
        cursor.execute("SELECT COUNT(*) AS n FROM anonymous_messages WHERE sender_member_id = ANY(%s)",
                       ([env["members"]["B"], env["members"]["C"]],))
        assert cursor.fetchone()["n"] == 0
        cursor.execute("SELECT COUNT(*) AS n FROM anonymous_conversations WHERE starter_member_id = ANY(%s)",
                       ([env["members"]["B"], env["members"]["C"]],))
        assert cursor.fetchone()["n"] == 0


# 상대가 탈퇴한 대화방에는 답장할 수 없다(기존 메시지는 볼 수 있다).
def test_reply_to_inactive_counterpart_is_rejected(env):
    m = env["members"]
    with db_cursor(commit=True) as cursor:
        cid = make_conversation(cursor, m["D"], m["A"], env["posts"]["a"])
        insert_raw(cursor, cid, m["D"], m["A"], env["posts"]["a"], body="탈퇴 전 쪽지")
    assert [i["body"] for i in messages(env, "A", cid)["items"]] == ["탈퇴 전 쪽지"]
    assert reply(env, "A", cid).status_code == 404


# 비로그인·위조·비활성 세션
def test_login_required_and_inactive_sessions_rejected(env):
    assert http("GET", "/api/messages/conversations").status_code == 401
    assert http("POST", "/api/messages", json={}).status_code == 401
    assert http("POST", "/api/messages/conversations/1/messages", json={}).status_code == 401
    assert http("GET", "/api/messages/conversations", env["headers"]["D"]).status_code == 401
    forged = session_headers(env["members"]["A"], "discord-forged")
    assert http("GET", "/api/messages/conversations", forged).status_code == 401


# 공백·최대 글자 수(서버 검증 + DB CHECK), 답장도 같은 기준
def test_body_validation_on_server_and_database(env):
    p = env["posts"]["a"]
    assert send(env, "B", "POST", p, body="   \n ").status_code == 422
    assert send(env, "B", "POST", p, body="가" * (BODY_MAX_LENGTH + 1)).status_code == 422
    ok = send(env, "B", "POST", p, body="가" * BODY_MAX_LENGTH)
    assert ok.status_code == 201
    cid = ok.json()["conversation_id"]
    assert reply(env, "A", cid, body=" \n\t ").status_code == 422
    assert reply(env, "A", cid, body="가" * (BODY_MAX_LENGTH + 1)).status_code == 422
    # API를 우회해도 DB 제약이 같은 기준을 지킨다.
    with pytest.raises(psycopg2.errors.CheckViolation):
        with db_cursor(commit=True) as cursor:
            insert_raw(cursor, cid, env["members"]["B"], env["members"]["A"], p, body="   ")
    with pytest.raises(psycopg2.errors.CheckViolation):
        with db_cursor(commit=True) as cursor:
            cursor.execute(
                """INSERT INTO anonymous_messages (conversation_id, sender_member_id, receiver_member_id, source_type,
                       source_post_id, client_message_id, body) VALUES (%s, %s, %s, 'POST', %s, %s, 'x')""",
                (cid, env["members"]["A"], env["members"]["A"], p, str(uuid.uuid4())))
    with pytest.raises(psycopg2.errors.CheckViolation):
        with db_cursor(commit=True) as cursor:
            make_conversation(cursor, env["members"]["A"], env["members"]["A"], p)
    # 같은 문맥 대화방은 DB에서도 하나만 허용된다.
    with pytest.raises(psycopg2.errors.UniqueViolation):
        with db_cursor(commit=True) as cursor:
            make_conversation(cursor, env["members"]["B"], env["members"]["A"], p)


# 메시지 커서 페이지네이션(이전 대화 더 보기)과 새 메시지 증분 조회
def test_message_pagination_and_incremental_fetch(env):
    m, p = env["members"], env["posts"]["a"]
    total = MESSAGE_PAGE_SIZE + 5
    with db_cursor(commit=True) as cursor:
        cid = make_conversation(cursor, m["B"], m["A"], p)
        ids = [insert_raw(cursor, cid, *((m["B"], m["A"]) if i % 2 == 0 else (m["A"], m["B"])), p, f"메시지 {i}")
               for i in range(total)]
    first = messages(env, "A", cid)
    assert [i["id"] for i in first["items"]] == ids[-MESSAGE_PAGE_SIZE:] and first["has_more"] is True
    older = messages(env, "A", cid, f"?before_id={first['items'][0]['id']}")
    assert [i["id"] for i in older["items"]] == ids[:5] and older["has_more"] is False
    assert [i["is_mine"] for i in older["items"]] == [False, True, False, True, False]

    newest = ids[-1]
    assert messages(env, "A", cid, f"?after_id={newest}") == {"items": [], "has_more": False, "reset": False}
    later = reply(env, "B", cid, body="새 메시지").json()["id"]
    assert [(i["id"], i["is_mine"]) for i in messages(env, "A", cid, f"?after_id={newest}")["items"]] == [
        (later, False)]
    assert http("GET", f"/api/messages/conversations/{cid}/messages?before_id=1&after_id=1",
                env["headers"]["A"]).status_code == 422


# 대화방 목록 최신순 + 커서 페이지네이션(중복·누락 없음)
def test_conversation_list_pagination_and_ordering(env):
    m, p = env["members"], env["posts"]["a"]
    total = CONVERSATION_PAGE_SIZE + 5
    with db_cursor(commit=True) as cursor:
        rooms = []
        for index in range(total):
            # source_id는 FK가 없는 문맥 키이므로 서로 다른 값으로 별도 대화방을 만든다.
            cid = make_conversation(cursor, m["B"], m["A"], p, source_id=8_000_000_000_000 + index)
            insert_raw(cursor, cid, m["B"], m["A"], p, f"방 {index}")
            rooms.append(cid)
    first = conversations(env, "A")
    assert len(first["items"]) == CONVERSATION_PAGE_SIZE and first["next_cursor"] is not None
    second = conversations(env, "A", first["next_cursor"])
    assert len(second["items"]) == 5 and second["next_cursor"] is None
    listed = [item["id"] for item in first["items"] + second["items"]]
    assert listed == list(reversed(rooms))
    assert first["items"][0]["preview"] == f"방 {total - 1}"
    assert unread(env, "A") == total


# 표시한 마지막 메시지까지만 읽음(그 뒤에 도착한 메시지는 미읽음 유지)
def test_read_only_up_to_last_displayed_message(env):
    first = send(env, "B", "POST", env["posts"]["a"], body="1").json()
    cid = first["conversation_id"]
    second = reply(env, "B", cid, body="2").json()
    result = read(env, "A", cid, first["id"]).json()
    assert result == {"conversation_id": cid, "unread_count": 1, "total_unread_count": 1, "capped": False}
    assert read(env, "A", cid, second["id"]).json()["unread_count"] == 0
    assert read(env, "A", cid, 0).status_code == 422
    assert http("PATCH", f"/api/messages/conversations/{cid}/read", env["headers"]["A"],
                json={"last_message_id": 1, "member_id": 1}).status_code == 422


# 같은 키 재전송은 한 건만 저장(동시 요청 포함)
def test_duplicate_client_id_is_stored_once(env):
    client_id = str(uuid.uuid4())
    first = send(env, "B", "POST", env["posts"]["a"], client_id=client_id)
    second = send(env, "B", "POST", env["posts"]["a"], client_id=client_id)
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()

    cid = first.json()["conversation_id"]
    same_reply = str(uuid.uuid4())
    r1, r2 = reply(env, "A", cid, client_id=same_reply), reply(env, "A", cid, client_id=same_reply)
    assert r1.json()["id"] == r2.json()["id"]
    # 같은 키를 다른 대화방에 쓰면 저장하지 않고 거절한다.
    other_room = send(env, "C", "POST", env["posts"]["a"]).json()["conversation_id"]
    assert reply(env, "A", other_room, client_id=same_reply).status_code == 409

    other = str(uuid.uuid4())
    results = []
    barrier = threading.Barrier(2)

    def worker():
        barrier.wait()
        results.append(message_service.send_message(env["members"]["B"], "POST", env["posts"]["a"], "동시", other))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results[0]["id"] == results[1]["id"]
    with db_cursor(read_only=True) as cursor:
        cursor.execute("SELECT COUNT(*) AS n FROM anonymous_messages WHERE sender_member_id = %s",
                       (env["members"]["B"],))
        assert cursor.fetchone()["n"] == 2


# 같은 문맥으로 동시에 처음 보내도 대화방은 하나 + 답장 전 연속 발송 한도는 동시 요청으로 우회 불가
# (기존 "같은 글 하루 3개" 테스트를 바뀐 정책으로 대체)
def test_concurrent_first_sends_share_one_room_and_unanswered_limit_holds(env):
    outcomes = []
    workers = UNANSWERED_PER_CONVERSATION + 2
    barrier = threading.Barrier(workers)

    def worker():
        barrier.wait()
        try:
            message_service.send_message(env["members"]["B"], "POST", env["posts"]["a"], "도배", uuid.uuid4())
            outcomes.append(201)
        except Exception as error:  # HTTPException(429)
            outcomes.append(getattr(error, "status_code", type(error).__name__))

    threads = [threading.Thread(target=worker) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(outcomes, key=str) == sorted([201] * UNANSWERED_PER_CONVERSATION + [429, 429], key=str)
    rooms = conversations(env, "B")["items"]
    assert len(rooms) == 1
    cid = rooms[0]["id"]
    limited = reply(env, "B", cid)
    assert limited.status_code == 429 and "답장 전" in limited.json()["detail"]
    # 상대가 답하면 다시 보낼 수 있다.
    assert reply(env, "A", cid).status_code == 201
    assert reply(env, "B", cid).status_code == 201
    # 다른 글 작성자에게는 계속 보낼 수 있다(수신자 기준 제한 없음 → 익명 글 연결 추측 불가).
    assert send(env, "B", "POST", env["posts"]["a_anon"]).status_code == 201


# 두 참여자가 동시에 보내도 목록 정렬 값(참여자별 마지막 메시지)은 가장 최신 ID로 남는다.
def test_concurrent_replies_keep_latest_last_message_id(env):
    m = env["members"]
    cid = send(env, "B", "POST", env["posts"]["a"]).json()["conversation_id"]
    barrier = threading.Barrier(6)

    def worker(member):
        barrier.wait()
        message_service.reply(member, cid, "동시 답장", uuid.uuid4())

    threads = [threading.Thread(target=worker, args=(m[k],)) for k in ("A", "A", "A", "B", "B", "B")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    with db_cursor(read_only=True) as cursor:
        cursor.execute("SELECT MAX(message_id) AS latest, COUNT(*)::int AS n FROM anonymous_messages"
                       " WHERE conversation_id = %s", (cid,))
        latest = cursor.fetchone()
    assert latest["n"] == 7
    room = conversation_row(cid)
    assert room["starter_last_message_id"] == room["recipient_last_message_id"] == latest["latest"]


# 새 대화 시작 한도: 낯선 작성자에게 무더기로 보내는 것만 막고, 기존 대화방 답장은 막지 않는다.
def test_new_conversation_limit_does_not_block_existing_rooms(env):
    m, p = env["members"], env["posts"]
    existing = send(env, "C", "POST", p["a"]).json()["conversation_id"]
    with db_cursor(commit=True) as cursor:
        for index in range(NEW_CONVERSATIONS_PER_HOUR - 1):
            make_conversation(cursor, m["C"], m["B"], p["b"], source_id=7_000_000_000_000 + index)
    limited = send(env, "C", "POST", p["b"])
    assert limited.status_code == 429 and "새 대화" in limited.json()["detail"]
    assert send(env, "C", "POST", p["a"]).json()["conversation_id"] == existing
    assert reply(env, "A", existing).status_code == 201


def test_hourly_limit(env):
    m = env["members"]
    with db_cursor(commit=True) as cursor:
        cid = make_conversation(cursor, m["C"], m["B"], env["posts"]["b"])
        for _ in range(SEND_LIMIT_PER_HOUR):
            insert_raw(cursor, cid, m["C"], m["B"], env["posts"]["b"])
    response = send(env, "C", "POST", env["posts"]["a"])
    assert response.status_code == 429 and "1시간" in response.json()["detail"]
    assert reply(env, "C", cid).status_code == 429


# DB 오류 시 메시지·대화방 모두 저장되지 않고 연결이 풀로 정상 반환된다.
def test_database_error_rolls_back_and_pool_recovers(env, monkeypatch):
    def broken(cursor, **kwargs):
        cursor.execute("SELECT 1/0")

    monkeypatch.setattr(message_service.repository, "insert_message", broken)
    with pytest.raises(psycopg2.errors.DivisionByZero):
        message_service.send_message(env["members"]["B"], "POST", env["posts"]["a"], "x", uuid.uuid4())
    monkeypatch.undo()
    # 같은 풀로 이후 요청이 정상 처리되고, 실패한 요청은 대화방도 남기지 않았다.
    assert unread(env, "A") == 0
    assert conversations(env, "B")["items"] == []
    assert send(env, "B", "POST", env["posts"]["a"]).status_code == 201
    assert unread(env, "A") == 1


# 원문이 삭제되거나 볼 수 없게 돼도 대화는 남고 이어진다(제목·이동 정보만 숨김).
def test_source_hidden_after_post_deleted_but_conversation_continues(env):
    cid = send(env, "B", "POST", env["posts"]["a"]).json()["conversation_id"]
    with db_cursor(commit=True) as cursor:
        cursor.execute("UPDATE posts SET deleted_at = NOW() WHERE post_id = %s", (env["posts"]["a"],))
    detail = http("GET", f"/api/messages/conversations/{cid}", env["headers"]["A"]).json()
    assert detail["source_title"] is None and detail["source_post_id"] is None and detail["source_board_id"] is None
    assert conversations(env, "A")["items"][0]["source_title"] is None
    assert messages(env, "A", cid)["items"][0]["body"] == "안녕하세요"
    assert reply(env, "A", cid, body="삭제 후 답장").status_code == 201
    assert unread(env, "B") == 1


# 마이그레이션 검증: 모든 쪽지가 같은 두 참여자·같은 문맥의 대화방에 속한다(기존 데이터 포함 DB 전체).
def test_every_message_belongs_to_a_matching_conversation(env):
    send(env, "B", "POST", env["posts"]["a"])
    send(env, "B", "COMMENT", env["comment"])
    with db_cursor(read_only=True) as cursor:
        cursor.execute(
            """
            SELECT COUNT(*)::int AS broken
            FROM anonymous_messages AS m
            LEFT JOIN anonymous_conversations AS c ON c.conversation_id = m.conversation_id
            WHERE c.conversation_id IS NULL
               OR c.source_type <> m.source_type
               OR NOT ((m.sender_member_id = c.starter_member_id AND m.receiver_member_id = c.recipient_member_id)
                    OR (m.sender_member_id = c.recipient_member_id AND m.receiver_member_id = c.starter_member_id))
            """
        )
        assert cursor.fetchone()["broken"] == 0
        # 참여자별 마지막 메시지 값은 그 참여자가 볼 수 있는 메시지 중 최대값과 같다.
        cursor.execute(
            """
            SELECT COUNT(*)::int AS stale
            FROM anonymous_conversations AS c
            WHERE c.starter_last_message_id IS DISTINCT FROM (
                    SELECT MAX(m.message_id) FROM anonymous_messages AS m
                    WHERE m.conversation_id = c.conversation_id
                      AND (m.sender_member_id = c.starter_member_id OR NOT m.hidden_for_receiver))
               OR c.recipient_last_message_id IS DISTINCT FROM (
                    SELECT MAX(m.message_id) FROM anonymous_messages AS m
                    WHERE m.conversation_id = c.conversation_id
                      AND (m.sender_member_id = c.recipient_member_id OR NOT m.hidden_for_receiver))
            """
        )
        assert cursor.fetchone()["stale"] == 0


def test_reply_retry_returns_persisted_body(env):
    first = send(env, "B", "POST", env["posts"]["a"]).json()
    key = str(uuid.uuid4())
    initial = reply(env, "A", first["conversation_id"], body="저장된 본문", client_id=key)
    repeated = reply(env, "A", first["conversation_id"], body="변경된 본문", client_id=key)
    assert initial.status_code == repeated.status_code == 201
    assert repeated.json() == initial.json()
    assert messages(env, "B", first["conversation_id"])["items"][-1]["body"] == "저장된 본문"


def test_lists_hide_source_title_after_board_access_is_revoked(env):
    initial = send(env, "B", "POST", env["posts"]["a"]).json()
    cid = initial["conversation_id"]
    assert http("POST", f"/api/messages/conversations/{cid}/block", env["headers"]["B"]).status_code == 200
    with db_cursor(commit=True) as cursor:
        cursor.execute("UPDATE boards SET scope_type='NATIONAL', read_policy='SCOPE_ONLY' WHERE board_id=%s", (env["board"],))
    rooms = conversations(env, "B")["items"]
    assert next(row for row in rooms if row["id"] == cid)["source_title"] is None
    blocked = http("GET", "/api/messages/blocks", env["headers"]["B"])
    assert blocked.status_code == 200
    assert blocked.json()["items"][0]["source_title"] is None
    detail = http("GET", f"/api/messages/conversations/{cid}", env["headers"]["B"])
    assert detail.status_code == 200 and detail.json()["source_title"] is None
    assert messages(env, "B", cid)["items"][0]["id"] == initial["id"]
