"""익명 쪽지 대화방 API(#213) 요청 검증·인증·응답 형식 테스트. DB에 접속하지 않는다.

DB를 포함한 대화방 생성·재사용·권한·읽음·페이지네이션·발송 제한 검증은
tests/integration/test_postgres_anonymous_messages.py(로컬 테스트 DB 필요)에 있다.
"""
import asyncio
import uuid
from datetime import datetime, timezone

import httpx
import pytest
from pydantic import ValidationError

from app.core.message_policy import BODY_MAX_LENGTH, CONVERSATION_PAGE_SIZE, MESSAGE_PAGE_SIZE, NEW_MESSAGES_LIMIT
from app.main import app
from app.schemas.message import ConversationMessage, ConversationRead, MessageSend, ReplySend
from app.services import message_service

NOW = datetime.now(timezone.utc)
# 응답 어디에도 나오면 안 되는 상대방 식별 필드
FORBIDDEN_KEYS = {
    "sender_member_id", "receiver_member_id", "member_id", "author_id", "author_member_id",
    "nickname", "email", "discord_id", "discord_username", "profile_image_url", "client_message_id",
}


def call(method, url, **kwargs):
    async def send():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, url, **kwargs)

    return asyncio.run(send())


def payload(**overrides):
    data = {"source_type": "POST", "source_id": 1, "body": "안녕하세요", "client_message_id": str(uuid.uuid4())}
    data.update(overrides)
    return data


def walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk_keys(item)


# ---------------------------------------------------------------- 11. 비로그인 접근 제한
@pytest.mark.parametrize("method,url,body", [
    ("POST", "/api/messages", "send"),
    ("GET", "/api/messages/unread-count", None),
    ("GET", "/api/messages/conversations", None),
    ("GET", "/api/messages/conversations/1", None),
    ("GET", "/api/messages/conversations/1/messages", None),
    ("POST", "/api/messages/conversations/1/messages", "reply"),
    ("PATCH", "/api/messages/conversations/1/read", "read"),
])
def test_all_message_apis_require_login(method, url, body, monkeypatch):
    # 세션이 없으면 서비스(=DB)까지 가지 않고 401이어야 한다.
    for name in ("send_message", "reply", "list_conversations", "get_conversation", "list_messages",
                 "unread_count", "mark_read"):
        monkeypatch.setattr(message_service, name, lambda *a, **k: pytest.fail("인증 전에 서비스 호출"))
    app.dependency_overrides.clear()
    json_body = {"send": payload(), "reply": {"body": "답장", "client_message_id": str(uuid.uuid4())},
                 "read": {"last_message_id": 1}, None: None}[body]
    response = call(method, url, json=json_body)
    assert response.status_code == 401


# ---------------------------------------------------------------- 16·17. 입력 검증
@pytest.mark.parametrize("body", ["", " ", "\n\t  \n"])
def test_blank_message_is_rejected(body):
    with pytest.raises(ValidationError):
        MessageSend(**payload(body=body))


def test_max_length_boundary():
    assert MessageSend(**payload(body="가" * BODY_MAX_LENGTH)).body == "가" * BODY_MAX_LENGTH
    with pytest.raises(ValidationError):
        MessageSend(**payload(body="가" * (BODY_MAX_LENGTH + 1)))


def test_body_is_trimmed_but_inner_newlines_kept():
    assert MessageSend(**payload(body="  첫 줄\n둘째 줄  ")).body == "첫 줄\n둘째 줄"


@pytest.mark.parametrize("overrides", [
    {"source_type": "MEMBER"},
    {"source_id": 0},
    {"source_id": "abc"},
    {"client_message_id": "not-a-uuid"},
    # 받는 사람 회원 ID를 직접 지정하는 필드는 허용하지 않는다(수신자 조작 방지).
    {"receiver_member_id": 2},
    {"sender_member_id": 3},
])
def test_invalid_or_tampered_fields_are_rejected(overrides):
    with pytest.raises(ValidationError):
        MessageSend(**payload(**overrides))


@pytest.mark.parametrize("extra", [
    {"receiver_member_id": 2}, {"sender_member_id": 3}, {"conversation_id": 9}, {"member_id": 1},
])
def test_reply_accepts_only_body_and_key(extra):
    """답장은 대화방 ID(경로)와 본문·키만 받는다. 상대 회원 ID를 지정할 수 없다."""
    base = {"body": "답장", "client_message_id": str(uuid.uuid4())}
    assert ReplySend(**base).body == "답장"
    with pytest.raises(ValidationError):
        ReplySend(**base, **extra)
    for body in ("", "   ", "가" * (BODY_MAX_LENGTH + 1)):
        with pytest.raises(ValidationError):
            ReplySend(body=body, client_message_id=base["client_message_id"])


def test_read_requires_positive_last_message_id():
    assert ConversationRead(last_message_id=5).last_message_id == 5
    for bad in ({}, {"last_message_id": 0}, {"last_message_id": 1, "member_id": 2}):
        with pytest.raises(ValidationError):
            ConversationRead(**bad)


def test_message_item_has_no_read_or_identity_fields():
    """상대방이 내 메시지를 읽었는지(읽음 표시)와 회원 정보는 메시지 응답 형식에 없다."""
    assert set(ConversationMessage.model_fields) == {"id", "body", "created_at", "is_mine"}


@pytest.fixture
def logged_in():
    from app.core.auth import get_current_member_id

    app.dependency_overrides[get_current_member_id] = lambda: 7
    yield 7
    app.dependency_overrides.clear()


def test_http_validation_errors_do_not_reach_service(logged_in, monkeypatch):
    monkeypatch.setattr(message_service, "send_message", lambda *a, **k: pytest.fail("검증 실패인데 저장 시도"))
    assert call("POST", "/api/messages", json=payload(body="   ")).status_code == 422
    assert call("POST", "/api/messages", json=payload(body="x" * (BODY_MAX_LENGTH + 1))).status_code == 422
    assert call("POST", "/api/messages", json=payload(receiver_member_id=1)).status_code == 422
    assert call("GET", "/api/messages/conversations/0").status_code == 422
    assert call("GET", "/api/messages/conversations?before_id=-1").status_code == 422
    assert call("GET", "/api/messages/conversations/abc/messages").status_code == 422
    assert call("PATCH", "/api/messages/conversations/1/read", json={"last_message_id": -1}).status_code == 422


def test_send_forwards_session_member_and_source(logged_in, monkeypatch):
    seen = {}

    def fake(member_id, source_type, source_id, body, client_message_id):
        seen.update(member_id=member_id, source_type=source_type, source_id=source_id, body=body)
        # 서비스가 실수로 내부 값을 더 반환해도 응답 모델이 걸러야 한다.
        return {"id": 10, "created_at": NOW, "conversation_id": 4, "receiver_member_id": 99, "sender_member_id": 7}

    monkeypatch.setattr(message_service, "send_message", fake)
    response = call("POST", "/api/messages", json=payload(source_type="COMMENT", source_id=5, body=" 고마워요 "))
    assert response.status_code == 201
    assert seen == {"member_id": 7, "source_type": "COMMENT", "source_id": 5, "body": "고마워요"}
    assert set(response.json()) == {"id", "created_at", "conversation_id"}


def test_reply_forwards_session_member_and_conversation(logged_in, monkeypatch):
    seen = {}

    def fake(member_id, conversation_id, body, client_message_id):
        seen.update(member_id=member_id, conversation_id=conversation_id, body=body)
        return {"id": 11, "created_at": NOW, "conversation_id": conversation_id, "body": body, "is_mine": True,
                "receiver_member_id": 99}

    monkeypatch.setattr(message_service, "reply", fake)
    response = call("POST", "/api/messages/conversations/4/messages",
                    json={"body": " 네 좋아요 ", "client_message_id": str(uuid.uuid4())})
    assert response.status_code == 201
    assert seen == {"member_id": 7, "conversation_id": 4, "body": "네 좋아요"}
    data = response.json()
    assert set(data) == {"id", "body", "created_at", "is_mine", "conversation_id"}
    assert data["body"] == "네 좋아요" and data["is_mine"] is True


# ---------------------------------------------------------------- 18. 응답에 식별 정보 없음
def test_conversation_responses_never_include_identity_fields(logged_in, monkeypatch):
    leaked = {"sender_member_id": 1, "receiver_member_id": 2, "starter_member_id": 1, "recipient_member_id": 2,
              "counterpart_member_id": 2, "nickname": "실명", "discord_id": "discord-leak-7731"}
    summary = {"id": 3, "source_type": "POST", "source_title": "제목", "preview": "미리보기",
               "last_message_at": NOW, "last_is_mine": False, "unread_count": 2, "cursor_id": 77, **leaked}
    monkeypatch.setattr(message_service, "list_conversations",
                        lambda member_id, before_id: {"items": [summary], "next_cursor": None})
    monkeypatch.setattr(message_service, "get_conversation", lambda member_id, conversation_id: {
        "id": conversation_id, "source_type": "COMMENT", "source_title": None, "blocked_by_me": False, **leaked})
    monkeypatch.setattr(message_service, "list_messages", lambda member_id, cid, before_id, after_id: {
        "items": [{"id": 5, "body": "본문", "created_at": NOW, "is_mine": True, "read_at": NOW, **leaked}],
        "has_more": False, "reset": False})
    for url in ("/api/messages/conversations", "/api/messages/conversations/3",
                "/api/messages/conversations/3/messages"):
        response = call("GET", url)
        assert response.status_code == 200
        assert not (set(walk_keys(response.json())) & FORBIDDEN_KEYS), url
        assert "실명" not in response.text and "discord-leak-7731" not in response.text
        assert "cursor_id" not in response.text and "read_at" not in response.text


def test_list_forwards_cursors(logged_in, monkeypatch):
    calls = []
    monkeypatch.setattr(message_service, "list_conversations",
                        lambda member_id, before_id: calls.append(("list", member_id, before_id))
                        or {"items": [], "next_cursor": None})
    monkeypatch.setattr(
        message_service, "list_messages",
        lambda member_id, cid, before_id, after_id: calls.append(("msg", member_id, cid, before_id, after_id))
        or {"items": [], "has_more": False, "reset": False})
    call("GET", "/api/messages/conversations?before_id=50")
    call("GET", "/api/messages/conversations")
    call("GET", "/api/messages/conversations/3/messages?before_id=40")
    call("GET", "/api/messages/conversations/3/messages?after_id=41")
    assert calls == [("list", 7, 50), ("list", 7, None), ("msg", 7, 3, 40, None), ("msg", 7, 3, None, 41)]


class FakeCursorContext:
    def __enter__(self):
        return object()

    def __exit__(self, *exc):
        return False


def test_conversation_list_pages_without_count_query(monkeypatch):
    """PAGE_SIZE+1건을 읽어 다음 페이지 여부를 판단하고, 커서는 정렬 기준(마지막 메시지 ID)이다."""
    rows = [{"id": n, "cursor_id": 1000 + n} for n in range(100, 100 - (CONVERSATION_PAGE_SIZE + 1), -1)]
    monkeypatch.setattr(message_service, "db_cursor", lambda **kwargs: FakeCursorContext())
    monkeypatch.setattr(message_service.repository, "list_conversations",
                        lambda cursor, member_id, before_id, limit, preview: rows[:limit])
    page = message_service.list_conversations(1, None)
    assert len(page["items"]) == CONVERSATION_PAGE_SIZE
    assert page["next_cursor"] == page["items"][-1]["cursor_id"]

    monkeypatch.setattr(message_service.repository, "list_conversations",
                        lambda cursor, member_id, before_id, limit, preview: rows[:3])
    assert message_service.list_conversations(1, None)["next_cursor"] is None


def test_message_page_is_oldest_first_and_flags_more(monkeypatch):
    monkeypatch.setattr(message_service, "db_cursor", lambda **kwargs: FakeCursorContext())
    monkeypatch.setattr(message_service, "_require_conversation", lambda cursor, cid, member: {})
    newest_first = [{"id": n} for n in range(200, 200 - (MESSAGE_PAGE_SIZE + 1), -1)]
    seen = {}

    def fake(cursor, cid, member, *, before_id=None, after_id=None, limit):
        seen.update(before=before_id, after=after_id, limit=limit)
        return newest_first[:limit] if after_id is None else [{"id": n} for n in range(1, limit + 1)]

    monkeypatch.setattr(message_service.repository, "list_conversation_messages", fake)
    page = message_service.list_messages(1, 3, None, None)
    ids = [item["id"] for item in page["items"]]
    assert ids == sorted(ids) and len(ids) == MESSAGE_PAGE_SIZE and page["has_more"] is True
    assert seen == {"before": None, "after": None, "limit": MESSAGE_PAGE_SIZE + 1}

    page = message_service.list_messages(1, 3, None, 10)
    assert len(page["items"]) == NEW_MESSAGES_LIMIT and page["reset"] is True
    assert seen["after"] == 10 and seen["limit"] == NEW_MESSAGES_LIMIT + 1


def test_before_and_after_together_are_rejected(logged_in):
    response = call("GET", "/api/messages/conversations/3/messages?before_id=5&after_id=6")
    assert response.status_code == 422


def test_removed_box_and_single_message_apis(logged_in):
    """받은/보낸 쪽지함·쪽지 단건 상세·읽음·쪽지 ID 차단 API는 대화방 API로 대체되어 없다."""
    for method, url in (("GET", "/api/messages/inbox"), ("GET", "/api/messages/sent"),
                        ("GET", "/api/messages/3"), ("PATCH", "/api/messages/3/read"),
                        ("POST", "/api/messages/3/block"), ("DELETE", "/api/messages/blocks/3")):
        assert call(method, url).status_code in (404, 405), url


def test_database_unavailable_returns_503_without_details(logged_in, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("PostgreSQL 연결에 실패했습니다. host=db.internal user=secret")

    monkeypatch.setattr(message_service, "unread_count", broken)
    response = call("GET", "/api/messages/unread-count")
    assert response.status_code == 503
    assert "db.internal" not in response.text and "secret" not in response.text


def test_get_routes_are_read_only():
    """GET 경로는 읽음 상태를 바꾸지 않도록 read_only 커서만 사용한다(PATCH /read와 분리)."""
    import inspect

    for name in ("list_conversations", "get_conversation", "list_messages", "unread_count", "list_blocks"):
        source = inspect.getsource(getattr(message_service, name))
        assert "db_cursor(read_only=True)" in source and "commit=True" not in source
