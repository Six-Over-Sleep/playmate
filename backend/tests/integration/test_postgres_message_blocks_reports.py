"""익명 쪽지 차단·공통 신고·관리자 검토(#213 추가 개발)를 실제 PostgreSQL과 실제 HTTP 경로로 검증한다.

PLAYMATE_LOCAL_TEST_DB_URL에 로컬 일회용 테스트 DB를 줄 때만 실행한다. 072·073·074까지 적용된 DB가 필요하다.
기존 쪽지 통합 테스트의 env(회원 A/B/C/D·게시판·게시글·댓글)를 재사용하고, 여기서 만든 신고·차단 행은 지운다.

계정
- A: 게시글 작성자, B: 발신자, C: 제3자(댓글·대댓글 작성자), D: 탈퇴 회원, E: 관리자

074에서 차단 단위가 "받은 쪽지"에서 "대화방"으로 바뀌었다. 기존 시나리오(양방향 숨김·조용한 차단·중복 차단·
권한·동시성)는 같은 검증 조건을 대화방 차단 API로 옮겼고, 대화방 참여자라면 시작한 쪽도 차단할 수 있게 되어
"보낸 사람은 차단 불가" 검증은 "제3자·없는 대화방은 차단 불가"로 바꿨다.
"""
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import psycopg2
import pytest

from app.core.db_connect import db_cursor
from app.services import message_service, report_service
from backend.tests.integration.test_postgres_anonymous_messages import (  # noqa: F401  (env는 pytest fixture)
    IDENTITY_KEYS,
    conversations,
    env,
    http,
    messages,
    reply,
    send,
    walk_keys,
)
from backend.tests.local_test_db import require_local_test_db_url, skip_unless_tables
from backend.tests.session_auth import session_headers

REPORTER_KEYS = IDENTITY_KEYS | {"blocker_member_id", "blocked_member_id", "reporter_member_id",
                                 "reported_member_id", "report_count", "reporter_name"}


@pytest.fixture
def ctx(env):  # noqa: F811
    """C의 댓글·대댓글(A의 글)과 관리자 E를 추가하고, 끝나면 신고·차단 행을 먼저 지운다."""
    members, marker = env["members"], env["marker"]
    with db_cursor(commit=True) as cursor:
        skip_unless_tables(cursor, "member_blocks", "content_reports", "post_reactions",
                           "anonymous_conversation_blocks")
        cursor.execute("""INSERT INTO comments (post_id, author_member_id, body, is_anonymous)
                          VALUES (%s, %s, 'C의 익명 댓글 원문', TRUE) RETURNING comment_id""",
                       (env["posts"]["a"], members["C"]))
        c_comment = cursor.fetchone()["comment_id"]
        cursor.execute("""INSERT INTO comments (post_id, author_member_id, body, parent_comment_id, reply_to_comment_id)
                          VALUES (%s, %s, 'C의 대댓글 원문', %s, %s) RETURNING comment_id""",
                       (env["posts"]["a"], members["C"], c_comment, c_comment))
        c_reply = cursor.fetchone()["comment_id"]
        cursor.execute("""INSERT INTO members (nickname, discord_id, member_status, role_code)
                          VALUES (%s, %s, 'ACTIVE', 'ADMIN') RETURNING member_id""",
                       (f"관리자-{marker}", f"discordE-{marker}"))
        admin_id = cursor.fetchone()["member_id"]
    headers = dict(env["headers"], E=session_headers(admin_id, f"discordE-{marker}"))
    ids = [*members.values(), admin_id]
    try:
        yield {**env, "headers": headers, "c_comment": c_comment, "c_reply": c_reply, "admin": admin_id}
    finally:
        with db_cursor(commit=True) as cursor:
            cursor.execute("DELETE FROM content_reports WHERE reporter_member_id = ANY(%s) OR reported_member_id = ANY(%s)",
                           (ids, ids))
            cursor.execute("DELETE FROM post_reactions WHERE member_id = ANY(%s)", (ids,))
            cursor.execute("DELETE FROM anonymous_conversation_blocks WHERE blocker_member_id = ANY(%s)"
                           " OR blocked_member_id = ANY(%s)", (ids, ids))
            cursor.execute("DELETE FROM member_blocks WHERE blocker_member_id = ANY(%s) OR blocked_member_id = ANY(%s)",
                           (ids, ids))
            cursor.execute("DELETE FROM members WHERE member_id = %s", (admin_id,))


def message_ids(ctx, who, conversation_id):
    return [item["id"] for item in messages(ctx, who, conversation_id)["items"]]


def room_ids(ctx, who):
    return [item["id"] for item in conversations(ctx, who)["items"]]


def unread(ctx, who):
    return http("GET", "/api/messages/unread-count", ctx["headers"][who]).json()["unread_count"]


def block(ctx, who, conversation_id):
    return http("POST", f"/api/messages/conversations/{conversation_id}/block", ctx["headers"].get(who))


def unblock(ctx, who, conversation_id):
    return http("DELETE", f"/api/messages/conversations/{conversation_id}/block", ctx["headers"].get(who))


def detail(ctx, who, conversation_id):
    return http("GET", f"/api/messages/conversations/{conversation_id}", ctx["headers"][who])


def report(ctx, who, target_type, target_id, reason="SPAM", detail=None):
    return http("POST", "/api/reports", ctx["headers"][who], json={
        "target_type": target_type, "target_id": target_id, "reason_code": reason, "detail": detail,
    })


def block_rows(*member_ids):
    with db_cursor(read_only=True) as cursor:
        cursor.execute("SELECT blocker_member_id, blocked_member_id FROM member_blocks"
                       " WHERE blocker_member_id = ANY(%s) ORDER BY blocked_member_id", (list(member_ids),))
        return [tuple(row.values()) for row in cursor.fetchall()]


def conversation_block_rows(*member_ids):
    with db_cursor(read_only=True) as cursor:
        cursor.execute("SELECT conversation_id, blocker_member_id, blocked_member_id FROM anonymous_conversation_blocks"
                       " WHERE blocker_member_id = ANY(%s) ORDER BY conversation_id", (list(member_ids),))
        return [tuple(row.values()) for row in cursor.fetchall()]


# ---------------------------------------------------------------- 게시글·댓글·대댓글 작성자 쪽지
def test_message_goes_to_actual_post_comment_and_reply_author(ctx):
    to_post = send(ctx, "B", "POST", ctx["posts"]["a"]).json()["conversation_id"]
    to_comment = send(ctx, "B", "COMMENT", ctx["c_comment"]).json()["conversation_id"]
    to_reply = send(ctx, "B", "COMMENT", ctx["c_reply"]).json()["conversation_id"]
    assert room_ids(ctx, "A") == [to_post]                     # 댓글 쪽지는 게시글 작성자 A에게 가지 않는다
    assert room_ids(ctx, "C") == [to_reply, to_comment]        # 댓글·대댓글은 각각 별도 대화방
    assert room_ids(ctx, "B") == [to_reply, to_comment, to_post]


# ---------------------------------------------------------------- 차단 전체 흐름
def test_block_flow_hides_new_messages_both_ways_and_unblock_restores(ctx):
    m = ctx["members"]
    first = send(ctx, "B", "POST", ctx["posts"]["a"], body="차단 전 쪽지").json()
    cid = first["conversation_id"]

    response = block(ctx, "A", cid)
    assert response.status_code == 200 and response.json() == {"blocked": True}
    assert block_rows(m["A"]) == [(m["A"], m["B"])]
    assert conversation_block_rows(m["A"]) == [(cid, m["A"], m["B"])]
    assert detail(ctx, "A", cid).json()["blocked_by_me"] is True
    assert detail(ctx, "B", cid).json()["blocked_by_me"] is False      # 상대에게는 알리지 않는다

    a_unread, a_rooms = unread(ctx, "A"), conversations(ctx, "A")["items"]
    # B → A: 성공 응답(201)과 같은 형식이지만 A에게는 보이지 않는다(B는 자기 화면에서 그대로 본다).
    after = send(ctx, "B", "POST", ctx["posts"]["a"], body="차단 후 쪽지")
    assert after.status_code == 201 and set(after.json()) == {"id", "created_at", "conversation_id"}
    hidden_id = after.json()["id"]
    assert after.json()["conversation_id"] == cid
    hidden_reply = reply(ctx, "B", cid, body="차단 후 답장")
    assert hidden_reply.status_code == 201
    assert hidden_id not in message_ids(ctx, "A", cid) and unread(ctx, "A") == a_unread
    assert conversations(ctx, "A")["items"] == a_rooms                   # 목록 순서·미리보기도 그대로
    assert hidden_id in message_ids(ctx, "B", cid)
    # A는 숨김 메시지를 증분 조회·읽음·신고 어떤 방법으로도 볼 수 없다.
    assert messages(ctx, "A", cid, f"?after_id={first['id']}")["items"] == []
    assert report(ctx, "A", "MESSAGE", hidden_id).status_code == 404
    # 차단한 대화방에서 내가 보내려 하면 안내(403). 해제 방법을 알려준다.
    blocked_send = reply(ctx, "A", cid)
    assert blocked_send.status_code == 403 and "차단을 해제" in blocked_send.json()["detail"]

    # A → B(차단한 쪽이 다른 글/대화방으로 보내는 경우)도 B에게 전달되지 않는다.
    reverse = send(ctx, "A", "POST", ctx["posts"]["b"], body="차단한 사람이 보냄")
    assert reverse.status_code == 201
    assert http("GET", f"/api/messages/conversations/{reverse.json()['conversation_id']}/messages", ctx["headers"]["B"]).status_code == 404
    # B의 다른 대화방(익명 글)으로 와도 숨겨지고, 그 대화방 화면에는 차단 표시가 없다(같은 사람임을 숨김).
    other = send(ctx, "B", "POST", ctx["posts"]["a_anon"]).json()["conversation_id"]
    assert other not in room_ids(ctx, "A")
    assert detail(ctx, "B", other).json()["blocked_by_me"] is False

    # 기존 메시지는 유지된다.
    assert message_ids(ctx, "A", cid) == [first["id"]]

    # 차단 관리 목록: 대화방 ID와 원문 문맥만, 상대 식별 정보 없음
    blocks = http("GET", "/api/messages/blocks", ctx["headers"]["A"]).json()["items"]
    assert [b["conversation_id"] for b in blocks] == [cid] and blocks[0]["source_title"].startswith("A의 글")
    assert not REPORTER_KEYS & set(walk_keys(blocks))
    assert http("GET", "/api/messages/blocks", ctx["headers"]["B"]).json() == {"items": []}

    # 해제 후에는 (반대쪽 차단이 없으므로) 다시 전달된다. 차단 중 숨긴 메시지는 계속 숨김.
    assert unblock(ctx, "A", cid).status_code == 204
    assert block_rows(m["A"]) == [] and detail(ctx, "A", cid).json()["blocked_by_me"] is False
    again = send(ctx, "B", "POST", ctx["posts"]["a"], body="해제 후 쪽지").json()["id"]
    assert message_ids(ctx, "A", cid) == [first["id"], again]
    assert unblock(ctx, "A", cid).status_code == 404


def test_pair_block_stays_until_every_room_block_is_removed(ctx):
    """같은 상대를 두 대화방에서 차단했다면 한 곳만 해제해도 발송 제한은 유지된다."""
    m = ctx["members"]
    room1 = send(ctx, "B", "POST", ctx["posts"]["a"]).json()["conversation_id"]
    room2 = send(ctx, "B", "POST", ctx["posts"]["a_anon"]).json()["conversation_id"]
    block(ctx, "A", room1)
    block(ctx, "A", room2)
    assert block_rows(m["A"]) == [(m["A"], m["B"])]
    unblock(ctx, "A", room1)
    assert block_rows(m["A"]) == [(m["A"], m["B"])]
    hidden = reply(ctx, "B", room1).json()["id"]
    assert hidden not in message_ids(ctx, "A", room1)
    unblock(ctx, "A", room2)
    assert block_rows(m["A"]) == []
    visible = reply(ctx, "B", room1).json()["id"]
    assert visible in message_ids(ctx, "A", room1)


def test_reverse_block_still_applies_after_own_unblock(ctx):
    """A가 B를, B도 A를 차단했다면 A가 해제해도 B의 차단 때문에 계속 전달되지 않는다."""
    to_a = send(ctx, "B", "POST", ctx["posts"]["a"]).json()["conversation_id"]
    to_b = send(ctx, "A", "POST", ctx["posts"]["b"]).json()["conversation_id"]
    block(ctx, "A", to_a)
    block(ctx, "B", to_b)
    unblock(ctx, "A", to_a)
    later = reply(ctx, "B", to_a).json()["id"]
    assert later not in message_ids(ctx, "A", to_a)


def test_duplicate_block_creates_one_row_and_same_response(ctx):
    m = ctx["members"]
    cid = send(ctx, "B", "POST", ctx["posts"]["a"]).json()["conversation_id"]
    responses = [block(ctx, "A", cid) for _ in range(3)]
    assert [r.status_code for r in responses] == [200, 200, 200]
    assert len({r.text for r in responses}) == 1
    assert conversation_block_rows(m["A"]) == [(cid, m["A"], m["B"])]
    assert block_rows(m["A"]) == [(m["A"], m["B"])]


def test_starter_can_block_but_others_and_missing_rooms_cannot(ctx):
    m = ctx["members"]
    cid = send(ctx, "B", "POST", ctx["posts"]["a"]).json()["conversation_id"]
    assert block(ctx, "C", cid).status_code == 404                     # 제3자
    assert block(ctx, "A", 999_999_999_999).status_code == 404        # 없는 대화방
    assert block(ctx, None, cid).status_code == 401
    assert block_rows(*m.values()) == []
    # 대화를 시작한 쪽(B)도 대화방 참여자이므로 차단할 수 있다.
    assert block(ctx, "B", cid).status_code == 200
    assert block_rows(*m.values()) == [(m["B"], m["A"])]
    assert reply(ctx, "A", cid).status_code == 201                    # A에게는 평소와 같은 응답
    assert len(message_ids(ctx, "B", cid)) == 1


def test_cannot_unblock_or_see_others_blocks(ctx):
    m = ctx["members"]
    cid = send(ctx, "B", "POST", ctx["posts"]["a"]).json()["conversation_id"]
    block(ctx, "A", cid)
    for who in ("B", "C"):
        assert unblock(ctx, who, cid).status_code == 404
        assert http("GET", "/api/messages/blocks", ctx["headers"][who]).json() == {"items": []}
    assert conversation_block_rows(m["A"]) == [(cid, m["A"], m["B"])]


def test_block_waits_for_in_flight_send_and_later_sends_see_it(ctx):
    """차단은 진행 중인 발송(발신자 잠금)이 끝난 뒤 저장되고, 차단 완료 후 발송은 반드시 숨겨진다."""
    cid = send(ctx, "B", "POST", ctx["posts"]["a"]).json()["conversation_id"]
    url = require_local_test_db_url()
    holder = psycopg2.connect(url)
    try:
        holder.autocommit = False
        with holder.cursor() as cursor:   # B의 발송이 진행 중인 상황을 흉내 낸다(B의 발송 잠금 보유)
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                           (f"playmate:anonymous-message:{ctx['members']['B']}",))
        done = threading.Event()
        worker = threading.Thread(
            target=lambda: (message_service.block_conversation(ctx["members"]["A"], cid), done.set()))
        worker.start()
        time.sleep(0.5)
        assert not done.is_set()          # 발송이 끝날 때까지 차단 저장을 기다린다
        holder.rollback()                 # 발송 종료
        worker.join(10)
        assert done.is_set()
    finally:
        holder.close()
    later = reply(ctx, "B", cid).json()["id"]
    assert later not in message_ids(ctx, "A", cid)


def test_concurrent_block_and_sends_do_not_deadlock(ctx):
    cid = send(ctx, "B", "POST", ctx["posts"]["a"]).json()["conversation_id"]
    targets = [ctx["posts"]["a"], ctx["posts"]["a_anon"], ctx["c_comment"]]
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(message_service.block_conversation, ctx["members"]["A"], cid)]
        futures += [pool.submit(message_service.send_message, ctx["members"]["B"],
                                "COMMENT" if t == ctx["c_comment"] else "POST", t, "동시", uuid.uuid4())
                    for t in targets]
        futures.append(pool.submit(message_service.reply, ctx["members"]["A"], cid, "동시 답장", uuid.uuid4()))
        results = []
        for future in futures:
            try:
                results.append(future.result(timeout=20))
            except Exception as error:  # 차단 뒤에 처리된 A의 답장은 403(차단한 대화방)
                results.append(getattr(error, "status_code", repr(error)))
    assert results[0] == {"blocked": True}
    assert results[-1] == 403 or results[-1]["is_mine"] is True
    assert len(block_rows(ctx["members"]["A"])) == 1


# ---------------------------------------------------------------- 신고
def test_post_comment_reply_and_message_reports_are_stored(ctx):
    members = ctx["members"]
    response = report(ctx, "B", "POST", ctx["posts"]["a"], "ABUSE", "욕설")
    assert response.status_code == 201 and response.json() == {"status": "RECEIVED", "hidden": False}
    assert report(ctx, "B", "COMMENT", ctx["c_comment"], "SEXUAL").status_code == 201
    assert report(ctx, "B", "COMMENT", ctx["c_reply"], "INAPPROPRIATE").status_code == 201
    mid = send(ctx, "B", "POST", ctx["posts"]["a"], body="신고될 쪽지").json()["id"]
    assert report(ctx, "A", "MESSAGE", mid, "OTHER", "  기타 사유  ").status_code == 201

    with db_cursor(read_only=True) as cursor:
        cursor.execute("""SELECT member_id, reason, details FROM post_reactions
                          WHERE post_id = %s AND reaction_type = 'REPORT'""", (ctx["posts"]["a"],))
        assert [tuple(r.values()) for r in cursor.fetchall()] == [(members["B"], "ABUSE", "욕설")]
        cursor.execute("""SELECT target_type, target_id, reporter_member_id, reported_member_id, reason,
                                 details, content_snapshot, status, post_id
                          FROM content_reports WHERE reporter_member_id = ANY(%s) ORDER BY report_id""",
                       ([members["A"], members["B"]],))
        rows = [tuple(r.values()) for r in cursor.fetchall()]
    assert rows == [
        ("COMMENT", ctx["c_comment"], members["B"], members["C"], "SEXUAL", None, "C의 익명 댓글 원문", "PENDING", ctx["posts"]["a"]),
        ("COMMENT", ctx["c_reply"], members["B"], members["C"], "INAPPROPRIATE", None, "C의 대댓글 원문", "PENDING", ctx["posts"]["a"]),
        ("MESSAGE", mid, members["A"], members["B"], "OTHER", "기타 사유", "신고될 쪽지", "PENDING", ctx["posts"]["a"]),
    ]


@pytest.mark.parametrize("target_type,key", [("POST", "a"), ("COMMENT", "c_comment"), ("MESSAGE", "message")])
def test_duplicate_report_is_rejected(ctx, target_type, key):
    target = send(ctx, "B", "POST", ctx["posts"]["a"]).json()["id"] if key == "message" else (
        ctx["posts"][key] if target_type == "POST" else ctx[key])
    who = "A" if target_type == "MESSAGE" else "B"
    assert report(ctx, who, target_type, target).status_code == 201
    duplicate = report(ctx, who, target_type, target, "OTHER")
    assert duplicate.status_code == 409 and "이미 신고한" in duplicate.json()["detail"]


def test_concurrent_duplicate_reports_store_one_row(ctx):
    def one(_):
        try:
            report_service.submit(ctx["members"]["B"], "COMMENT", ctx["c_comment"], "SPAM", None)
            return 201
        except Exception as error:  # HTTPException
            return getattr(error, "status_code", 500)

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = sorted(pool.map(one, range(6)))
    assert codes == [201, 409, 409, 409, 409, 409]
    with db_cursor(read_only=True) as cursor:
        cursor.execute("SELECT COUNT(*)::int AS n FROM content_reports WHERE target_type = 'COMMENT' AND target_id = %s",
                       (ctx["c_comment"],))
        assert cursor.fetchone()["n"] == 1


def test_cannot_report_own_others_or_unavailable_content(ctx):
    mid = send(ctx, "B", "POST", ctx["posts"]["a"]).json()["id"]
    assert report(ctx, "A", "POST", ctx["posts"]["a"]).status_code == 403          # 본인 게시글
    assert report(ctx, "C", "COMMENT", ctx["c_comment"]).status_code == 403        # 본인 댓글
    assert report(ctx, "B", "MESSAGE", mid).status_code == 404                     # 본인이 보낸 쪽지
    assert report(ctx, "C", "MESSAGE", mid).status_code == 404                     # 남의 쪽지
    assert report(ctx, "B", "MESSAGE", 999999999).status_code == 404
    assert report(ctx, "B", "COMMENT", ctx["deleted_comment"]).status_code == 404  # 삭제된 댓글
    assert report(ctx, "B", "POST", ctx["posts"]["deleted"]).status_code == 404
    assert report(ctx, "B", "POST", ctx["posts"]["hidden"]).status_code == 404
    assert report(ctx, "C", "POST", ctx["posts"]["private"]).status_code in (403, 404)  # 열람 권한 없음
    assert http("POST", "/api/reports", json={"target_type": "POST", "target_id": ctx["posts"]["a"],
                                               "reason_code": "SPAM"}).status_code == 401
    with db_cursor(read_only=True) as cursor:
        cursor.execute("SELECT COUNT(*)::int AS n FROM content_reports WHERE reporter_member_id = ANY(%s)"
                       " AND target_type = 'MESSAGE'", (list(ctx["members"].values()),))
        assert cursor.fetchone()["n"] == 0


def test_daily_report_limit(ctx, monkeypatch):
    monkeypatch.setattr(report_service, "DAILY_LIMIT", 2)
    assert report(ctx, "B", "POST", ctx["posts"]["a"]).status_code == 201
    assert report(ctx, "B", "COMMENT", ctx["c_comment"]).status_code == 201
    limited = report(ctx, "B", "COMMENT", ctx["c_reply"])
    assert limited.status_code == 429 and "하루에 최대 2건" in limited.json()["detail"]


# ---------------------------------------------------------------- 관리자 검토
def test_admin_can_review_and_resolve_reports_but_members_cannot(ctx):
    assert report(ctx, "B", "COMMENT", ctx["c_comment"], "ABUSE", "심한 욕설").status_code == 201
    for who in ("A", "B", "C"):
        assert http("GET", "/api/admin/content-reports", ctx["headers"][who]).status_code == 403
    page = http("GET", "/api/admin/content-reports", ctx["headers"]["E"]).json()
    item = next(row for row in page["items"] if row["target_id"] == ctx["c_comment"])
    assert item["status"] == "PENDING" and item["reason"] == "ABUSE" and item["reporter_name"].startswith("실명B")
    assert page["pending_total"] >= 1

    detail_url = f"/api/admin/content-reports/{item['report_id']}"
    assert http("GET", detail_url, ctx["headers"]["B"]).status_code == 403
    assert http("PATCH", detail_url, ctx["headers"]["C"], json={"status": "RESOLVED"}).status_code == 403
    detail = http("GET", detail_url, ctx["headers"]["E"]).json()
    assert detail["content_snapshot"] == "C의 익명 댓글 원문" and detail["target_exists"] is True

    resolved = http("PATCH", detail_url, ctx["headers"]["E"], json={"status": "RESOLVED"}).json()
    assert resolved["status"] == "RESOLVED" and resolved["resolved_at"]
    pending_ids = [r["report_id"] for r in http("GET", "/api/admin/content-reports", ctx["headers"]["E"]).json()["items"]]
    assert item["report_id"] not in pending_ids
    reopened = http("PATCH", detail_url, ctx["headers"]["E"], json={"status": "PENDING"}).json()
    assert reopened["status"] == "PENDING" and reopened["resolved_at"] is None


def test_snapshot_survives_comment_deletion(ctx):
    report(ctx, "B", "COMMENT", ctx["c_comment"])
    with db_cursor(commit=True) as cursor:
        cursor.execute("UPDATE comments SET deleted_at = NOW(), body = '' WHERE comment_id = %s", (ctx["c_comment"],))
        cursor.execute("SELECT report_id FROM content_reports WHERE target_id = %s", (ctx["c_comment"],))
        report_id = cursor.fetchone()["report_id"]
    detail = http("GET", f"/api/admin/content-reports/{report_id}", ctx["headers"]["E"]).json()
    assert detail["target_exists"] is False and detail["content_snapshot"] == "C의 익명 댓글 원문"


# ---------------------------------------------------------------- 익명성
def test_block_and_report_responses_never_expose_identity(ctx):
    sent = send(ctx, "B", "POST", ctx["posts"]["a"]).json()
    mid, cid = sent["id"], sent["conversation_id"]
    bodies = [
        block(ctx, "A", cid).json(),
        http("GET", "/api/messages/blocks", ctx["headers"]["A"]).json(),
        report(ctx, "A", "MESSAGE", mid).json(),
        report(ctx, "B", "COMMENT", ctx["c_comment"]).json(),
        report(ctx, "B", "POST", ctx["posts"]["a"]).json(),
        report(ctx, "B", "POST", ctx["posts"]["a"]).json(),       # 409 오류 응답
        detail(ctx, "A", cid).json(),
        messages(ctx, "A", cid),
        conversations(ctx, "A"),
        reply(ctx, "A", cid).json(),                              # 403 차단 안내
    ]
    text = repr(bodies)
    assert not REPORTER_KEYS & set(walk_keys(bodies))
    for key in ("B", "C"):
        assert f"실명{key}" not in text and f"discord{key}" not in text


def test_hidden_only_room_is_indistinguishable_from_missing_room(ctx):
    first = send(ctx, "B", "POST", ctx["posts"]["a"]).json()
    assert block(ctx, "A", first["conversation_id"]).status_code == 200
    hidden = send(ctx, "B", "POST", ctx["posts"]["a_anon"]).json()
    cid = hidden["conversation_id"]
    for suffix in ("", "/messages"):
        url = f"/api/messages/conversations/{cid}{suffix}"
        denied = http("GET", url, ctx["headers"]["A"])
        missing = http("GET", f"/api/messages/conversations/999999999999{suffix}", ctx["headers"]["A"])
        assert denied.status_code == missing.status_code == 404
        assert denied.json() == missing.json()
        assert http("GET", url, ctx["headers"]["B"]).status_code == 200
    assert reply(ctx, "A", cid).status_code == 404
    assert block(ctx, "A", cid).status_code == 404
    assert http("PATCH", f"/api/messages/conversations/{cid}/read", ctx["headers"]["A"],
                json={"last_message_id": hidden["id"]}).status_code == 404
    assert message_ids(ctx, "A", first["conversation_id"]) == [first["id"]]
