"""익명 쪽지 Discord DM 알림(ANONYMOUS_MESSAGE, Issue #250) 테스트.

실제 Discord·AWS·공용 DB에는 접속하지 않는다. test_dm_share의 가짜 Discord(127.0.0.1)·메모리 SQS·외부 접속 차단 장치와
변경하지 않은 DM Worker(DmShareWorker)·결과 반영(apply_result)을 그대로 쓴다.
PostgreSQL 테스트는 일회용 로컬 DB에서만 실행한다 (public 스키마를 다시 만든다). 쪽지 구조는 실제 072·073·074·079 SQL로 만들고,
알림 행은 backend의 실제 등록 SQL(notification_writer.ANONYMOUS_MESSAGE_NOTIFICATION_SQL)로 만든다.
  PLAYMATE_TEST_PG_DSN="host=127.0.0.1 port=55432 user=postgres password=test dbname=pm" python tests/test_anonymous_message_dm.py
"""
import ast
import importlib.util
import json
import logging
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from datetime import timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_dm_share as dm
from career_share import contract
from dm_share import settings as dm_settings
from dm_share.messages import dm_payload
from dm_share.service import DmShareService
from repositories import dm_delivery_repository as dmr
from services import notification_policy as policy
from services import web_links
from test_dm_share import (
    BASE,
    RECEIVER,
    RECEIVER_DISCORD,
    SEND_Q,
    SQL_DIR,
    T0,
    FakeGatewayClient,
    PgCase,
    make_settings,
    notification_row,
    run,
)

ANON = "ANONYMOUS_MESSAGE"
TITLE = "📩 새로운 익명 쪽지가 도착했습니다."
BODY = "PlayMate에서 쪽지를 확인해 주세요."
LINK = "🔗 쪽지 확인하기"
SENDER = 2                                   # test_dm_share SCHEMA의 회원 2 (Discord 222…)
SENDER_DISCORD = 222222222222222222
MESSAGING_SQL = ("072_anonymous_messages.sql", "073_message_blocks_reports.sql", "074_anonymous_conversations.sql",
                 "079_anonymous_message_dm_notifications.sql")


def setUpModule():
    dm.setUpModule()


def tearDownModule():
    dm.tearDownModule()


def backend_writer_sql() -> str:
    """backend가 쪽지 저장 트랜잭션에서 실행하는 알림 등록 SQL 원문 (모듈을 import하지 않고 상수만 읽는다)."""
    path = REPO / "backend" / "app" / "services" / "notification_writer.py"
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "ANONYMOUS_MESSAGE_NOTIFICATION_SQL" for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError("backend 등록 SQL을 찾지 못함")


def anon_row(**over):
    """공동 선점 SQL이 돌려주는 정상 익명 쪽지 행 (게시글 관련 값은 NULL)."""
    row = notification_row(nid=9, kind=ANON, title=None, post_id=None, comment_id=None, post_type=None, post_board_id=None)
    row.update(anon_message_found=True, anon_refs_match=True, anon_conversation_id=41, anon_hidden=False, anon_read=False,
               anon_sender_active=True, anon_receiver_active=True, anon_blocked=False)
    row.update(over)
    return row


# =====================================================================================================================
# 순수 정책·문구·링크 (DB 없음)
# =====================================================================================================================
class PolicyTests(unittest.TestCase):
    def test_valid_anonymous_row_is_sent_with_fixed_text(self):
        self.assertIsNone(policy.skip_reason(anon_row()))
        self.assertEqual(policy.build_dm_message(anon_row()), f"{TITLE}\n{BODY}")
        url = f"{BASE}/messages/41"
        self.assertEqual(policy.build_dm_message(anon_row(), url), f"{TITLE}\n{BODY}\n{LINK}: {url}")
        # 알림 행에 게시글 제목 등이 섞여 있어도 쓰지 않는다 (고정 문구)
        self.assertEqual(policy.build_dm_message(anon_row(post_title="원문 제목 XYZ")), f"{TITLE}\n{BODY}")

    def test_claim_time_exclusions(self):
        cases = {
            "쪽지 없음": {"anon_message_found": False, "anon_refs_match": None, "anon_conversation_id": None},
            "쪽지 정보 불일치": {"anon_refs_match": False},
            "숨김 쪽지": {"anon_hidden": True},
            "이미 읽은 쪽지": {"anon_read": True},
            "받는 회원 비활성": {"anon_receiver_active": False},
            "보낸 회원 비활성": {"anon_sender_active": False},
            "차단 관계": {"anon_blocked": True},
        }
        for reason, over in cases.items():
            self.assertEqual(policy.skip_reason(anon_row(**over)), reason, over)
        for bad in (None, 0, -3, 10 ** 15, "abc", True):
            self.assertEqual(policy.skip_reason(anon_row(anon_conversation_id=bad)), "쪽지 정보 불일치", bad)
        for unknown in (None, "t"):   # 값이 NULL/형식 이상이면 통과시키지 않는다
            self.assertIsNotNone(policy.skip_reason(anon_row(anon_hidden=unknown)))
            self.assertIsNotNone(policy.skip_reason(anon_row(anon_blocked=unknown)))

    def test_missing_verification_fields_are_never_sent_like_comments(self):
        for field in policy.ANONYMOUS_FIELDS:
            row = anon_row()
            del row[field]
            self.assertEqual(policy.skip_reason(row), "쪽지 확인 정보 없음", field)
        bare = notification_row(kind=ANON, post_id=None, comment_id=None)   # 기존 SQL 형태의 행
        self.assertEqual(policy.skip_reason(bare), "쪽지 확인 정보 없음")

    def test_generic_rules_keep_their_order_for_anonymous(self):
        self.assertEqual(policy.skip_reason(anon_row(actor_member_id=RECEIVER)), "본인 알림")
        self.assertEqual(policy.skip_reason(anon_row(receiver_dm_opt_in=False, anon_read=True)), "DM 알림 꺼짐")
        self.assertEqual(policy.skip_reason(anon_row(receiver_discord_id="w5")), "Discord 계정 없음")
        self.assertEqual(policy.skip_reason(anon_row(receiver_discord_id="abc")), "Discord 계정 없음")
        for opt_in in (None, True):
            self.assertIsNone(policy.skip_reason(anon_row(receiver_dm_opt_in=opt_in)), opt_in)

    def test_existing_types_unchanged(self):
        nulls = {f: None for f in policy.ANONYMOUS_FIELDS}
        for row in (notification_row(kind="COMMENT"), notification_row(kind="COMMENT", **nulls)):
            self.assertIsNone(policy.skip_reason(row))
            self.assertEqual(policy.build_dm_message(row, "U"), "💬 내 게시글에 새 댓글이 달렸어요.\n게시글: 내 글\n🔗 PlayMate에서 보기: U")
        self.assertEqual(policy.build_dm_message(notification_row(kind="REPLY")), "↪️ 내 댓글에 새 답글이 달렸어요.\n게시글: 내 글")
        self.assertEqual(policy.skip_reason(notification_row(kind="REACTION")), "지원하지 않는 알림 종류: REACTION")
        self.assertEqual(policy.skip_reason(notification_row(kind="COMMENT", target_missing=True)), "대상 없음")
        self.assertEqual(policy.skip_reason(notification_row(kind="COMMENT", receiver_dm_opt_in=False)), "DM 알림 꺼짐")

    def test_policy_module_stays_pure_for_worker_package(self):
        tree = ast.parse((ROOT / "services" / "notification_policy.py").read_text(encoding="utf-8"))
        imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        imported |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        self.assertEqual(imported, {"typing"})


class LinkAndPayloadTests(unittest.TestCase):
    def test_conversation_link_rules_match_frontend_route(self):
        self.assertEqual(web_links.conversation_url(BASE, 41), f"{BASE}/messages/41")
        self.assertEqual(web_links.conversation_url(BASE, "41"), f"{BASE}/messages/41")
        self.assertEqual(web_links.conversation_url(BASE, 10 ** 15 - 1), f"{BASE}/messages/{10 ** 15 - 1}")
        values = (1, 41, "41", " 7 ", 10 ** 15 - 1, 10 ** 15, 0, -1, None, True, False, "abc", "١٢", "4 1", 3.0, "", [1])
        for value in values:
            self.assertEqual(policy.conversation_id_of(value) is None, web_links.conversation_url(BASE, value) is None, repr(value))
        route = re.compile(r"^/messages/(\d{1,15})/?$")   # frontend/src/utils/messages.js
        for value in values:
            url = web_links.conversation_url(BASE, value)
            if url is not None:
                self.assertRegex(url[len(BASE):], route)
        for base in (None, ""):
            self.assertIsNone(web_links.conversation_url(base, 41))

    def test_notification_url_by_type(self):
        self.assertEqual(web_links.notification_url(BASE, anon_row()), f"{BASE}/messages/41")
        # 게시글 정보가 섞여 있어도 쪽지 알림은 게시글 링크를 추측하지 않는다
        self.assertEqual(web_links.notification_url(BASE, anon_row(post_id=10, post_board_id=3, post_type="BOARD")),
                         f"{BASE}/messages/41")
        self.assertIsNone(web_links.notification_url(BASE, anon_row(anon_conversation_id=None)))
        self.assertEqual(web_links.notification_url(BASE, notification_row()), f"{BASE}/board/3/posts/10")

    def test_lambda_embed_is_fixed_and_anonymous(self):
        url = f"{BASE}/messages/41"
        payload = dm_payload(anon_row(post_title="원문제목XYZ"), url)
        embed = payload["embeds"][0]
        self.assertEqual(embed["title"], TITLE)
        self.assertEqual(embed["description"], f"{BODY}\n[{LINK}]({url})")
        self.assertEqual((embed["url"], embed["footer"]["text"]), (url, "ref:dm-9"))
        self.assertEqual(payload["allowed_mentions"], {"parse": []})
        self.assertNotIn("원문제목XYZ", json.dumps(payload, ensure_ascii=False))
        no_link = dm_payload(anon_row(), None)["embeds"][0]
        self.assertEqual((no_link["description"], "url" in no_link), (BODY, False))
        bad = dm_payload(anon_row(), "javascript:alert(1)")["embeds"][0]
        self.assertEqual((bad["description"], "url" in bad), (BODY, False))
        comment = dm_payload(notification_row(), f"{BASE}/board/3/posts/10")["embeds"][0]
        self.assertEqual(comment["title"], "💬 내 게시글에 새 댓글이 달렸어요.")
        self.assertEqual(comment["description"], f"게시글: 내 글\n[🔗 PlayMate에서 보기]({BASE}/board/3/posts/10)")

    def test_gateway_link_and_text(self):
        from services.notification_service import NotificationService
        service = NotificationService(FakeGatewayClient(), None, base_url=BASE)
        self.assertEqual(service.post_link(anon_row()), f"{BASE}/messages/41")
        self.assertIsNone(NotificationService(FakeGatewayClient(), None, base_url=None).post_link(anon_row()))
        self.assertIsNone(service.post_link(anon_row(anon_conversation_id=0)))

    def test_rest_plan_uses_conversation_link(self):
        from discord_rest import reuse
        plan = reuse.plan_dm(anon_row(), BASE)
        self.assertEqual((plan.skip_reason, plan.text), (None, f"{TITLE}\n{BODY}\n{LINK}: {BASE}/messages/41"))
        self.assertEqual(reuse.plan_dm(anon_row(anon_read=True), BASE).skip_reason, "이미 읽은 쪽지")

    def test_opt_in_command_text_mentions_anonymous_messages(self):
        from handlers import notification_command_handler as handler
        for opt_in, state in ((None, "켜짐"), (True, "켜짐"), (False, "꺼짐")):
            text = handler.render_status(opt_in)
            self.assertIn(state, text)
            self.assertIn("댓글", text)
            self.assertIn("답글", text)
            self.assertIn("익명 쪽지", text)
        self.assertEqual((handler.button_label(None), handler.button_label(False)), ("알림 끄기", "알림 켜기"))
        command = handler.build_notification_command(object())
        self.assertEqual(command.name, "알림설정")
        self.assertIn("익명 쪽지", command.description)
        self.assertLessEqual(len(command.description), 100, "Discord slash 명령 설명 한도")


# =====================================================================================================================
# 준비 상태 캐시와 경쟁 상태 처리 (가짜 DB)
# =====================================================================================================================
class SqlError(Exception):
    def __init__(self, sqlstate):
        super().__init__(f"sqlstate {sqlstate}")
        self.sqlstate = sqlstate


class FakeDb:
    """ANONYMOUS_READY_SQL 응답과 transaction(work)을 흉내 낸다. transaction은 work에 가짜 커서를 넘긴다."""

    def __init__(self, ready=(), fail_at=None):
        self.ready = list(ready)
        self.ready_calls = 0
        self.fail_at = fail_at            # (SQL 조각, 오류): 그 SQL을 실행할 때 오류
        self.transactions = []

    def execute(self, sql, params=(), *, fetch=None, write=False):
        assert "has_column_privilege" in sql
        self.ready_calls += 1
        value = self.ready.pop(0)
        if isinstance(value, Exception):
            raise value
        return {"ready": value}

    def transaction(self, work):
        db, executed = self, []
        self.transactions.append(executed)

        class Cursor:
            def execute(self, sql, params=None):
                executed.append(sql)
                if db.fail_at and db.fail_at[0] in sql:
                    error, db.fail_at = db.fail_at[1], None
                    raise error

            def fetchall(self):
                return [anon_row(notification_id=1, notification_type="COMMENT")] if executed[-1].lstrip().startswith("SELECT n.") else []

            def fetchone(self):
                return {"notification_id": 1}

            connection = type("C", (), {"transaction": lambda self: _NullCtx()})()
        return work(Cursor())


class _NullCtx:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class ReadinessCacheTests(unittest.TestCase):
    def repo(self, db, clock):
        # 준비 상태 검사를 검증하므로 Bot 발송 플래그는 테스트 안에서 명시적으로 켠다
        return dmr.DmDeliveryRepository(db, monotonic=lambda: clock[0], anonymous_send_enabled=True)

    def test_ready_is_cached_for_the_process(self):
        db, clock = FakeDb([True]), [0.0]
        repo = self.repo(db, clock)
        for moment in (0, 10, 10_000):
            clock[0] = moment
            self.assertTrue(repo.anonymous_ready())
        self.assertEqual(db.ready_calls, 1)

    def test_not_ready_is_rechecked_after_interval(self):
        db, clock = FakeDb([False, True]), [0.0]
        repo = self.repo(db, clock)
        with self.assertLogs("dm_share", level="WARNING"):
            self.assertFalse(repo.anonymous_ready())
        clock[0] = dmr.ANONYMOUS_RECHECK_SECONDS - 1
        self.assertFalse(repo.anonymous_ready())
        self.assertEqual(db.ready_calls, 1, "다시 확인 주기 전에는 쿼리하지 않음")
        clock[0] = dmr.ANONYMOUS_RECHECK_SECONDS + 1
        self.assertTrue(repo.anonymous_ready())
        self.assertEqual(db.ready_calls, 2)

    def test_expected_schema_error_is_not_ready_but_rechecked(self):
        for code in sorted(dmr.ANONYMOUS_SCHEMA_ERRORS):
            db, clock = FakeDb([SqlError(code), True]), [0.0]
            repo = self.repo(db, clock)
            with self.assertLogs("dm_share", level="WARNING") as logs:
                self.assertFalse(repo.anonymous_ready())
            self.assertIn(f"sqlstate={code}", logs.output[0])
            clock[0] = dmr.ANONYMOUS_RECHECK_SECONDS + 1
            self.assertTrue(repo.anonymous_ready(), code)

    def test_transient_error_is_raised_and_not_cached(self):
        for error in (SqlError("08006"), SqlError("57014"), SqlError(None), RuntimeError("down")):
            db, clock = FakeDb([error, True]), [0.0]
            repo = self.repo(db, clock)
            with self.assertRaises(type(error)):
                repo.anonymous_ready()
            self.assertIsNone(repo._anonymous_ready, "일시 오류를 준비 실패로 기억하지 않음")
            self.assertTrue(repo.anonymous_ready())
            self.assertEqual(db.ready_calls, 2)

    def test_schema_error_in_candidate_query_falls_back_in_new_transaction(self):
        db = FakeDb([True], fail_at=("anonymous_messages am", SqlError("42501")))
        repo = self.repo(db, [0.0])
        with self.assertLogs("dm_share", level="WARNING"):
            claims = repo.claim("GATEWAY", T0, limit=5, stale_seconds=60)
        self.assertEqual(len(db.transactions), 2, "실패한 트랜잭션을 재사용하지 않고 새 트랜잭션")
        self.assertIn("anonymous_messages am", db.transactions[0][0])
        self.assertEqual(db.transactions[1][0], dmr.CANDIDATES_SQL)
        self.assertEqual(len(claims), 1)
        self.assertFalse(repo._anonymous_ready)

    def test_other_errors_or_later_stages_are_not_swallowed(self):
        for fail_at in (("anonymous_messages am", SqlError("55P03")), ("anonymous_messages am", SqlError("40P01")),
                        ("anonymous_messages am", SqlError(None)), ("INSERT INTO", SqlError("42501"))):
            db = FakeDb([True], fail_at=fail_at)
            repo = self.repo(db, [0.0])
            with self.assertRaises(SqlError):
                repo.claim("GATEWAY", T0, limit=5, stale_seconds=60)
            self.assertEqual(len(db.transactions), 1, fail_at)
            self.assertTrue(repo._anonymous_ready, "선점 단계 오류는 준비 상태와 무관")

    def test_not_ready_uses_legacy_sql_that_holds_anonymous_rows(self):
        db = FakeDb([False])
        repo = self.repo(db, [0.0])
        with self.assertLogs("dm_share", level="WARNING"):
            repo.claim("GATEWAY", T0, limit=5, stale_seconds=60)
        self.assertIn(dmr.CANDIDATES_SQL, db.transactions[0])
        self.assertIn("n.notification_type <> 'ANONYMOUS_MESSAGE'", dmr.CANDIDATES_SQL)
        self.assertNotIn("anonymous_messages", dmr.CANDIDATES_SQL)
        self.assertNotIn("message_id", dmr.CANDIDATES_SQL, "079 전 DB에서도 같은 SQL")

    def test_candidate_sql_keeps_lock_order_and_limit_and_never_reads_body(self):
        for sql in (dmr.CANDIDATES_SQL, dmr.CANDIDATES_WITH_ANONYMOUS_SQL):
            self.assertTrue(sql.rstrip().endswith("ORDER BY n.created_at, n.notification_id\n     LIMIT %(limit)s\n"
                                                  "     FOR UPDATE OF n SKIP LOCKED"))
            self.assertIn("make_interval(mins => %(takeover)s)", sql)
        self.assertNotIn("body", dmr.CANDIDATES_WITH_ANONYMOUS_SQL)
        self.assertNotIn("nickname", dmr.CANDIDATES_WITH_ANONYMOUS_SQL)
        self.assertNotIn("sm.discord_id", dmr.CANDIDATES_WITH_ANONYMOUS_SQL)
        self.assertNotIn("anonymous_conversation_blocks", dmr.CANDIDATES_WITH_ANONYMOUS_SQL)


# =====================================================================================================================
# 일회용 PostgreSQL
# =====================================================================================================================
class SendFlagOn:
    """쪽지 발송 경로를 검증하는 PG 테스트: Bot 발송 플래그를 테스트 안에서 명시적으로 켠다 (운영·셸 환경변수와 무관).

    send_enabled를 False로 두는 클래스는 플래그 OFF 동작을 검증한다. restart는 DB 계층 프로세스를 새 설정으로 다시 띄운 것이다.
    """
    send_enabled = True

    def repo(self, app="dm_test", *, send_enabled=None):
        enabled = self.send_enabled if send_enabled is None else send_enabled
        return dmr.DmDeliveryRepository(self.new_db(app), retry_seconds=60, max_attempts=3, anonymous_send_enabled=enabled)

    def gateway(self, client=None, *, deliveries=True, takeover=dmr.GATEWAY_TAKEOVER_MINUTES, send_enabled=None):
        from repositories.notification_repository import PostgresNotificationRepository
        from services.notification_service import NotificationService
        db = self.new_db("dm_gateway")
        client = client or FakeGatewayClient()
        enabled = self.send_enabled if send_enabled is None else send_enabled
        repo = dmr.DmDeliveryRepository(db, retry_seconds=60, max_attempts=3, gateway_takeover_minutes=takeover,
                                        anonymous_send_enabled=enabled) if deliveries else None
        return NotificationService(client, PostgresNotificationRepository(db), base_url=BASE, deliveries=repo), client

    def restart(self, pipe, enabled):
        """같은 SQS·Worker·가짜 Discord를 두고 DB 계층(DM DB Lambda·EC2 Runner)만 새 설정으로 다시 띄운다."""
        pipe.repo = self.repo("dm_lambda", send_enabled=enabled)
        pipe.service = DmShareService(pipe.repo, pipe.queue, make_settings(anonymous_send_enabled=enabled),
                                      clock=lambda: pipe.clock)
        return pipe


class AnonymousPg(SendFlagOn, PgCase):
    """test_dm_share의 스키마 + 실제 072·073·074·079 SQL. 쪽지·알림 행을 backend 계약대로 만든다."""

    def setUp(self):
        super().setUp()
        # 073이 게시글 신고 사유 CHECK를 바꾸는 컬럼 (test_dm_share의 최소 스키마에는 없다)
        self.admin.execute("ALTER TABLE post_reactions ADD COLUMN reason VARCHAR(20)")
        for name in MESSAGING_SQL:
            self.admin.execute((SQL_DIR / name).read_text(encoding="utf-8"))
        self.writer_sql = backend_writer_sql()
        self.next_member = 100

    # -- 준비 도구 ----------------------------------------------------------------------------------------------
    def member(self, discord_id=None, *, status="ACTIVE", opt_in=None, nickname=None, member_id=None):
        if member_id is None:
            self.next_member += 1
            member_id = self.next_member
        discord_id = discord_id if discord_id is not None else str(300000000000000000 + member_id)
        self.admin.execute("INSERT INTO members (member_id, discord_id, nickname, member_status, external_dm_opt_in) "
                           "VALUES (%s, %s, %s, %s, %s)", (member_id, discord_id, nickname or f"m{member_id}", status, opt_in))
        return member_id

    def conversation(self, starter=SENDER, recipient=RECEIVER, conversation_id=None, post_id=None):
        if conversation_id is None:
            return self.admin.execute(
                "INSERT INTO anonymous_conversations (starter_member_id, recipient_member_id, source_type, source_id, source_post_id) "
                "VALUES (%s, %s, 'POST', %s, %s) RETURNING conversation_id",
                (starter, recipient, secrets.randbelow(10 ** 9), post_id)).fetchone()[0]
        return self.admin.execute(
            "INSERT INTO anonymous_conversations (conversation_id, starter_member_id, recipient_member_id, source_type, source_id) "
            "VALUES (%s, %s, %s, 'POST', %s) RETURNING conversation_id",
            (conversation_id, starter, recipient, secrets.randbelow(10 ** 9))).fetchone()[0]

    def message(self, conversation, sender=SENDER, receiver=RECEIVER, body="안녕하세요", hidden=False):
        return self.admin.execute(
            "INSERT INTO anonymous_messages (conversation_id, sender_member_id, receiver_member_id, source_type, client_message_id, "
            "body, hidden_for_receiver) VALUES (%s, %s, %s, 'POST', %s, %s, %s) RETURNING message_id",
            (conversation, sender, receiver, uuid.uuid4(), body, hidden)).fetchone()[0]

    def register(self, message_id):
        """backend 등록 SQL 그대로 (쪽지 저장 트랜잭션에서 실행되는 것). 등록되면 notification_id, 아니면 None."""
        cur = self.admin.cursor()
        cur.execute(self.writer_sql, (message_id,))
        if cur.rowcount != 1:
            return None
        return self.admin.execute("SELECT notification_id FROM notifications WHERE message_id = %s", (message_id,)).fetchone()[0]

    def anon(self, sender=SENDER, receiver=RECEIVER, conversation=None, **kw):
        conversation = conversation or self.conversation(sender, receiver)
        message_id = self.message(conversation, sender, receiver, **kw)
        return self.register(message_id), message_id, conversation

    def block(self, blocker, blocked, conversation):
        """backend message_repository.insert_conversation_block과 같은 두 행 (대화방 기록 + member_blocks 회원 쌍)."""
        self.admin.execute("INSERT INTO anonymous_conversation_blocks (conversation_id, blocker_member_id, blocked_member_id) "
                           "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING", (conversation, blocker, blocked))
        self.admin.execute("INSERT INTO member_blocks (blocker_member_id, blocked_member_id) VALUES (%s, %s) "
                           "ON CONFLICT (blocker_member_id, blocked_member_id) DO NOTHING", (blocker, blocked))

    def unblock(self, blocker, conversation):
        """backend delete_conversation_block + release_member_block_if_unused와 같은 SQL."""
        row = self.admin.execute("DELETE FROM anonymous_conversation_blocks WHERE conversation_id = %s AND blocker_member_id = %s "
                                 "RETURNING blocked_member_id", (conversation, blocker)).fetchone()
        self.admin.execute("DELETE FROM member_blocks AS mb WHERE mb.blocker_member_id = %s AND mb.blocked_member_id = %s "
                           "AND NOT EXISTS (SELECT 1 FROM anonymous_conversation_blocks AS cb "
                           "WHERE cb.blocker_member_id = %s AND cb.blocked_member_id = %s)", (blocker, row[0], blocker, row[0]))

    def notif_full(self, nid):
        cur = self.admin.cursor(row_factory=self.psycopg.rows.dict_row)
        cur.execute("SELECT * FROM notifications WHERE notification_id = %s", (nid,))
        return cur.fetchone()


class AnonymousEndToEndTests(AnonymousPg):
    def test_lambda_pipeline_sends_fixed_anonymous_dm(self):
        """실제 PG 알림 행 -> DmShareService.relay(공동 선점) -> 메모리 SQS -> 변경 없는 DM Worker -> 가짜 Discord
        -> 결과 큐 -> apply_result -> notifications·notification_dm_deliveries 최종 상태."""
        nid, message_id, conversation = self.anon()
        row = self.notif_full(nid)
        self.assertEqual((row["notification_type"], row["status"], row["retry_count"], row["receiver_member_id"],
                          row["actor_member_id"], row["message_id"], row["post_id"], row["comment_id"]),
                         (ANON, "PENDING", 0, RECEIVER, SENDER, message_id, None, None), "backend 등록 행 계약")
        p = self.lam()
        relay = p.relay()
        self.assertEqual((relay["claimed"], relay["published"], relay["invalid"]), (1, 1, 0))
        job = p.jobs()[0]
        self.assertEqual((job["unit_id"], job["kind"], job["job_id"], job["marker"], job["recipient_id"]),
                         (f"dm-{nid}", "DM", f"dm-{nid}:{job['claim_token']}", f"ref:dm-{nid}", str(RECEIVER_DISCORD)))
        self.assertEqual(self.delivery(nid)["claim_token"], job["claim_token"])
        p.run_worker()
        self.assertEqual(p.apply_results(), ["applied"])
        self.assertEqual(p.fake.markers(), [f"ref:dm-{nid}"])
        embed = p.fake.bot_messages()[0]["embeds"][0]
        url = f"{BASE}/messages/{conversation}"
        self.assertEqual((embed["title"], embed["description"], embed["url"]), (TITLE, f"{BODY}\n[{LINK}]({url})", url))
        self.assertEqual(self.notif(nid)["status"], "SENT")
        delivery = self.delivery(nid)
        self.assertEqual((delivery["sender"], delivery["status"], delivery["discord_message_id"]),
                         ("LAMBDA", "SENT", p.results[-1]["message_id"]))
        self.assertEqual(p.cycle()[0]["claimed"], 0, "한 번만 선점")

    def test_no_message_body_or_sender_identity_anywhere(self):
        sender = self.member("987654321098765432", nickname="발신자닉네임XYZ", member_id=8675309)
        self.admin.execute("UPDATE posts SET title = '원문게시글제목XYZ' WHERE post_id = 10")
        self.admin.execute("INSERT INTO comments VALUES (777, 10, %s, NULL)", (sender,))
        conversation = self.conversation(sender, RECEIVER, post_id=10)
        nid = self.register(self.message(conversation, sender, RECEIVER, body="비밀쪽지본문XYZ"))
        p = self.lam()
        root = logging.getLogger()
        with self.assertLogs(root, level="DEBUG") as logs:
            logging.getLogger("dm_share").info("probe")
            p.relay()
            bodies = list(p.queue.bodies(SEND_Q))
            p.run_worker()
            p.apply_results()
        self.assertEqual(self.notif(nid)["status"], "SENT")
        texts = {"SQS 발송 작업": "\n".join(bodies), "Discord 요청": json.dumps([b for _, b in p.fake.posts], ensure_ascii=False),
                 "결과": json.dumps(p.results, ensure_ascii=False), "로그": "\n".join(logs.output)}
        for where, text in texts.items():
            for secret in ("비밀쪽지본문XYZ", "발신자닉네임XYZ", "987654321098765432", "원문게시글제목XYZ"):
                self.assertNotIn(secret, text, f"{where}: {secret}")
            self.assertIsNone(re.search(r"(?<!\d)8675309(?!\d)", text), f"{where}: 발신자 회원 ID")
        job = json.loads(bodies[0])
        self.assertEqual(set(job), {"v", "type", "job_id", "unit_id", "kind", "claim_token", "claimed_at", "not_after",
                                    "marker", "recipient_id", "payload"}, "기존 작업 계약 그대로 (새 필드 없음)")

    def test_each_message_is_independent_including_replies(self):
        conversation = self.conversation()
        first = [self.register(self.message(conversation)) for _ in range(3)]     # 같은 대화방, 모두 미읽음
        reply = self.register(self.message(conversation, RECEIVER, SENDER, body="답장"))
        self.assertEqual(len({*first, reply}), 4, "쪽지마다 알림 후보 1건")
        p = self.lam()
        relay, applied = p.cycle()
        self.assertEqual((relay["claimed"], applied), (4, ["applied"] * 4), "묶음·미읽음 제한 없음")
        self.assertEqual(p.fake.markers(), [f"ref:dm-{n}" for n in first])
        self.assertEqual(p.fake.markers(SENDER_DISCORD), [f"ref:dm-{reply}"], "답장은 처음 보낸 사람에게")
        links = {m["embeds"][0]["url"] for m in p.fake.bot_messages() + p.fake.bot_messages(SENDER_DISCORD)}
        self.assertEqual(links, {f"{BASE}/messages/{conversation}"})
        self.assertEqual({self.notif(n)["status"] for n in [*first, reply]}, {"SENT"})

    def test_gateway_shared_claim_sends_same_policy_text(self):
        nid, _, conversation = self.anon()
        comment = self.notify()
        service, client = self.gateway()
        run(service.poll_once())
        texts = {text.split("\n")[0]: text for _, text in client.sent}
        self.assertEqual(texts[TITLE], f"{TITLE}\n{BODY}\n{LINK}: {BASE}/messages/{conversation}")
        self.assertIn("💬 내 게시글에 새 댓글이 달렸어요.", texts)
        self.assertEqual((self.notif(nid)["status"], self.notif(comment)["status"]), ("SENT", "SENT"))
        self.assertEqual((self.delivery(nid)["sender"], self.delivery(nid)["status"]), ("GATEWAY", "SENT"))

    def test_base_url_missing_sends_without_link(self):
        nid, _, _ = self.anon()
        p = self.lam(base_url="")
        p.cycle()
        embed = p.fake.bot_messages()[0]["embeds"][0]
        self.assertEqual((embed["description"], "url" in embed, self.notif(nid)["status"]), (BODY, False, "SENT"))


class AnonymousExclusionTests(AnonymousPg):
    def test_claim_time_exclusions_are_skipped_and_never_sent(self):
        expected, sent = {}, []

        def case(reason, nid):
            expected[nid] = reason

        # 등록 뒤 읽음·숨김
        nid, message_id, _ = self.anon()
        self.admin.execute("UPDATE anonymous_messages SET read_at = NOW() WHERE message_id = %s", (message_id,))
        case("이미 읽은 쪽지", nid)
        nid, message_id, _ = self.anon()
        self.admin.execute("UPDATE anonymous_messages SET hidden_for_receiver = TRUE WHERE message_id = %s", (message_id,))
        case("숨김 쪽지", nid)
        # 등록 뒤 차단 (양방향 각각, 다른 발신자)
        s1, s2 = self.member(), self.member()
        nid, _, conv = self.anon(s1)
        self.block(RECEIVER, s1, conv)
        case("차단 관계", nid)
        nid, _, conv = self.anon(s2)
        self.block(s2, RECEIVER, conv)
        case("차단 관계", nid)
        # 회원 상태
        inactive_sender, withdrawn_sender = self.member(status="SUSPENDED"), self.member()
        case("보낸 회원 비활성", self.anon(inactive_sender)[0])
        nid = self.anon(withdrawn_sender)[0]
        self.admin.execute("UPDATE members SET member_status = 'WITHDRAWN' WHERE member_id = %s", (withdrawn_sender,))
        case("보낸 회원 비활성", nid)
        inactive_receiver = self.member(status="SUSPENDED")
        case("받는 회원 비활성", self.anon(receiver=inactive_receiver)[0])
        # 수신 설정 / Discord ID
        off, on_true, on_null = self.member(opt_in=False), self.member(opt_in=True), self.member(opt_in=None)
        case("DM 알림 꺼짐", self.anon(receiver=off)[0])
        sent += [self.anon(receiver=on_true)[0], self.anon(receiver=on_null)[0]]
        for bad in ("w9", "not-a-number"):
            case("Discord 계정 없음", self.anon(receiver=self.member(bad))[0])
        # 실제 쪽지와 알림의 참조 불일치 / 본인 / 잘못된 대화방 ID
        conv = self.conversation()
        real = self.message(conv)
        for receiver, actor, reason in ((RECEIVER, 3, "쪽지 정보 불일치"), (3, SENDER, "쪽지 정보 불일치"),
                                        (RECEIVER, RECEIVER, "본인 알림")):
            mid = self.message(conv)
            nid = self.admin.execute("INSERT INTO notifications (receiver_member_id, actor_member_id, notification_type, message_id) "
                                     "VALUES (%s, %s, 'ANONYMOUS_MESSAGE', %s) RETURNING notification_id",
                                     (receiver, actor, mid)).fetchone()[0]
            case(reason, nid)
        sent.append(self.register(real))
        huge = self.conversation(conversation_id=10 ** 15)
        case("쪽지 정보 불일치", self.register(self.message(huge)))
        # 정상 비교군
        sent.append(self.anon()[0])

        p = self.lam(relay_limit=50)
        relay, _ = p.cycle()
        self.assertEqual(relay["claimed"], len(sent))
        actual = {nid: (self.notif(nid)["status"], self.notif(nid)["error_message"]) for nid in expected}
        self.assertEqual(actual, {nid: ("SKIPPED", reason) for nid, reason in expected.items()})
        self.assertEqual({nid for nid in expected if self.delivery(nid)}, set(), "제외 대상은 선점 행도 없음")
        self.assertEqual({self.notif(n)["status"] for n in sent}, {"SENT"})
        sent_units = {b["embeds"][0]["footer"]["text"] for _, b in p.fake.posts if b.get("embeds")}
        self.assertEqual(sent_units, {f"ref:dm-{n}" for n in sent})

    def test_missing_message_row_is_skipped(self):
        """FK(ON DELETE CASCADE)가 있으면 쪽지 삭제 때 알림도 지워진다. FK가 없는 비정상 DB에서도 보내지 않는다."""
        nid, message_id, _ = self.anon()
        self.admin.execute("ALTER TABLE notifications DROP CONSTRAINT fk_notifications_message_id")
        self.admin.execute("DELETE FROM anonymous_messages WHERE message_id = %s", (message_id,))
        p = self.lam()
        self.assertEqual(p.cycle()[0]["claimed"], 0)
        self.assertEqual((self.notif(nid)["status"], self.notif(nid)["error_message"]), ("SKIPPED", "쪽지 없음"))

    def test_cascade_deletes_notification_with_message(self):
        nid, message_id, _ = self.anon()
        self.admin.execute("DELETE FROM anonymous_messages WHERE message_id = %s", (message_id,))
        self.assertIsNone(self.notif(nid))
        self.assertEqual(self.lam().cycle()[0]["claimed"], 0)

    def test_block_and_unblock_flow(self):
        other = self.member()
        conv_a = self.conversation(SENDER, RECEIVER)
        conv_b = self.conversation(SENDER, RECEIVER)
        before = self.register(self.message(conv_a))
        self.block(RECEIVER, SENDER, conv_a)
        self.block(RECEIVER, SENDER, conv_b)
        during = self.message(conv_a, hidden=True)          # 차단 중 보낸 쪽지는 backend가 숨김으로 저장한다
        self.assertIsNone(self.register(during), "숨김 쪽지는 알림 후보가 생기지 않음")
        self.unblock(RECEIVER, conv_a)                       # 다른 대화방(B) 차단이 남아 회원 쌍 차단 유지
        still = self.register(self.message(conv_a))
        unrelated = self.anon(other)[0]
        p = self.lam()
        p.cycle()
        self.assertEqual({n: self.notif(n)["error_message"] for n in (before, still)}, {before: "차단 관계", still: "차단 관계"})
        self.assertEqual(self.notif(unrelated)["status"], "SENT", "차단은 회원 쌍 단위")
        self.unblock(RECEIVER, conv_b)                       # 마지막 대화방 차단 해제 -> member_blocks 해제
        after = self.register(self.message(conv_a))
        self.assertEqual(p.cycle()[0]["claimed"], 1)
        self.assertEqual(self.notif(after)["status"], "SENT")
        self.assertEqual((self.notif(before)["status"], self.notif(still)["status"]), ("SKIPPED", "SKIPPED"),
                         "해제 전에 제외된 알림은 되살리지 않음 (기존 SKIPPED 정책)")

    def test_conversation_block_without_member_block_follows_backend_contract(self):
        """발송 제한은 member_blocks(회원 쌍)다: 대화방 기록만 남은 상태는 backend도 발송을 막지 않는다."""
        nid, _, conv = self.anon()
        self.admin.execute("INSERT INTO anonymous_conversation_blocks (conversation_id, blocker_member_id, blocked_member_id) "
                           "VALUES (%s, %s, %s)", (conv, RECEIVER, SENDER))
        self.lam().cycle()
        self.assertEqual(self.notif(nid)["status"], "SENT")


class MixedAndStateMachineTests(AnonymousPg):
    def test_mixed_batch_keeps_order_limit_and_existing_results(self):
        c1 = self.notify()
        a1 = self.anon()[0]
        r1 = self.notify(kind="REPLY")
        a2 = self.anon()[0]
        reaction = self.notify(kind="REACTION")
        c2 = self.notify()
        p = self.lam(relay_limit=3)
        p.relay()
        self.assertEqual([j["unit_id"] for j in p.jobs()], [f"dm-{n}" for n in (c1, a1, r1)], "생성 순서·batch 한도 그대로")
        titles = [j["payload"]["embeds"][0]["title"] for j in p.jobs()]
        self.assertEqual(titles, ["💬 내 게시글에 새 댓글이 달렸어요.", TITLE, "↪️ 내 댓글에 새 답글이 달렸어요."])
        comment_embed = p.jobs()[0]["payload"]["embeds"][0]
        self.assertEqual(comment_embed["description"], f"게시글: 내 글\n[🔗 PlayMate에서 보기]({BASE}/board/3/posts/10)")
        p.run_worker()
        p.apply_results()
        p.relay()
        self.assertEqual([j["unit_id"] for j in p.jobs()], [f"dm-{n}" for n in (a2, c2)], "REACTION은 기존처럼 SKIPPED")
        p.run_worker()
        p.apply_results()
        self.assertEqual({self.notif(n)["status"] for n in (c1, a1, r1, a2, c2)}, {"SENT"})
        self.assertEqual((self.notif(reaction)["status"], self.notif(reaction)["error_message"]),
                         ("SKIPPED", "지원하지 않는 알림 종류: REACTION"))

    def test_gateway_and_lambda_claim_mixed_rows_disjoint(self):
        ids = sorted([self.anon()[0] for _ in range(6)] + [self.notify() for _ in range(6)])
        repos = [self.repo(f"dm_anon_c{i}") for i in range(4)]
        for r in repos:
            r.anonymous_ready()
        barrier, out = threading.Barrier(4), [None] * 4

        def go(i):
            barrier.wait()
            out[i] = repos[i].claim("GATEWAY" if i % 2 else "LAMBDA", T0, limit=4, stale_seconds=600)
        threads = [threading.Thread(target=go, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(15)
        claimed = [c["notification"]["notification_id"] for batch in out for c in batch]
        self.assertEqual(len(claimed), len(set(claimed)), "같은 알림을 두 곳이 선점하지 않음")
        rest = self.repo().claim("LAMBDA", T0, limit=50, stale_seconds=600)
        self.assertEqual(sorted(claimed + [c["notification"]["notification_id"] for c in rest]), ids)

    def test_retry_reclaim_reapplies_policy(self):
        """429(전송 안 됨) 뒤 재선점은 같은 선점 정책을 다시 거친다: 그 사이 읽었으면 새 발송 작업을 만들지 않는다."""
        nid, message_id, _ = self.anon()
        p = self.lam()
        p.fake.fail_post = ["429"]
        p.cycle()
        self.assertEqual((self.notif(nid)["status"], self.notif(nid)["retry_count"], self.delivery(nid)["status"]),
                         ("PENDING", 1, "FAILED"))
        self.admin.execute("UPDATE anonymous_messages SET read_at = NOW() WHERE message_id = %s", (message_id,))
        self.age_attempts()
        out, _ = p.at(T0 + timedelta(seconds=61)).cycle()
        self.assertEqual((out["claimed"], self.notif(nid)["status"], self.notif(nid)["error_message"]),
                         (0, "SKIPPED", "이미 읽은 쪽지"))
        self.assertEqual(p.fake.bot_messages(), [])

    def test_429_then_sent_on_reclaim(self):
        nid = self.anon()[0]
        p = self.lam()
        p.fake.fail_post = ["429"]
        p.cycle()
        self.age_attempts()
        out, applied = p.at(T0 + timedelta(seconds=61)).cycle()
        self.assertEqual((out["claimed"], applied, self.notif(nid)["status"]), (1, ["applied"], "SENT"))
        self.assertEqual(len(p.fake.bot_messages()), 1)

    def test_403_dm_blocked_is_final(self):
        nid = self.anon()[0]
        p = self.lam()
        p.fake.fail_post = ["403:50007"]
        p.cycle()
        self.assertEqual((self.notif(nid)["status"], self.notif(nid)["error_message"]), ("FAILED", "DM 수신 차단 (403)"))

    def test_lost_success_resolved_by_marker_and_duplicate_delivery(self):
        nid = self.anon()[0]
        p = self.lam()
        p.fake.fail_post = ["store500"]
        p.relay()
        body = p.queue.bodies(SEND_Q)[0]
        p.queue.send(SEND_Q, body)                     # 같은 작업이 두 번 전달됨
        p.run_worker()
        self.assertEqual(sorted(p.apply_results()), ["applied", "duplicate"])
        self.assertEqual((self.notif(nid)["status"], len(p.fake.bot_messages())), ("SENT", 1))

    def test_unknown_then_verify_finds_marker(self):
        nid = self.anon()[0]
        p = self.lam()
        p.fake.fail_post = ["late500"]
        p.cycle()
        self.assertEqual((self.delivery(nid)["status"], self.notif(nid)["status"]), ("UNKNOWN", "PENDING"))
        p.fake.release_delayed(T0 + timedelta(seconds=20))
        p.at(T0 + timedelta(minutes=31)).cycle()
        self.assertEqual((self.delivery(nid)["status"], self.notif(nid)["status"]), ("SENT", "SENT"))
        self.assertEqual(len(p.fake.bot_messages()), 1, "확인 작업은 재발송하지 않음")

    def test_stale_token_result_and_expired_job(self):
        nid = self.anon()[0]
        p = self.lam()
        p.relay()
        job = p.jobs()[0]
        stale = {"v": contract.VERSION, "type": contract.TYPE_RESULT, "job_id": job["job_id"], "unit_id": job["unit_id"],
                 "kind": "DM", "claim_token": "someone-else", "outcome": "SENT", "message_id": "123456789012345678",
                 "completed_at": contract.iso(T0)}
        self.assertEqual(p.service.apply_result(json.dumps(stale), T0), "ignored", "claim_token 불일치는 반영하지 않음")
        p.worker.clock = lambda: T0 + timedelta(seconds=120)          # TTL(50초) 지난 뒤 Worker가 받음
        p.run_worker()
        p.apply_results()
        self.assertEqual((p.results[-1]["outcome"], self.delivery(nid)["status"], self.notif(nid)["status"]),
                         ("EXPIRED", "FAILED", "PENDING"))
        self.assertEqual(p.fake.bot_messages(), [])

    def test_401_breaker_holds_anonymous_like_comments(self):
        ids = [self.anon()[0], self.notify()]
        p = self.lam()
        p.fake.fail_post = ["401:0", "401:0"]
        with self.assertLogs("dm_share", level="ERROR"):
            p.cycle()
        self.assertEqual({(self.notif(n)["status"], self.notif(n)["retry_count"]) for n in ids}, {("PENDING", 0)})
        fresh = self.anon()[0]
        self.age_retry()
        with self.assertLogs("dm_share", level="ERROR"):
            out, _ = p.at(T0 + timedelta(minutes=5)).cycle()
        self.assertEqual((out["claimed"], out["auth_breaker"]), (0, "BLOCKED"))
        self.assertIsNone(self.delivery(fresh))

    def test_summary_reports_anonymous_pending_and_readiness(self):
        self.anon()
        p = self.lam()
        out = p.service.summary()
        self.assertEqual((out["anonymous_pending"], out["anonymous_ready"]), (1, True))
        self.assertEqual((out["anonymous_send_enabled"], out["anonymous_send_state"]), (True, "READY"))


class CompatibilityTests(AnonymousPg):
    def test_legacy_path_without_053_holds_anonymous_rows(self):
        self.admin.execute(f"DROP TABLE {dmr.TABLE}")
        anon = self.anon()[0]
        comment = self.notify()
        service, client = self.gateway()
        run(service.poll_once())
        self.assertEqual([text.split("\n")[0] for _, text in client.sent], ["💬 내 게시글에 새 댓글이 달렸어요."])
        self.assertEqual(self.notif(comment)["status"], "SENT")
        row = self.notif_full(anon)
        self.assertEqual((row["status"], row["retry_count"], row["error_message"], row["last_attempt_at"]),
                         ("PENDING", 0, None, None), "레거시 경로는 쪽지 알림을 건드리지 않음 (SKIPPED 아님)")

    def test_schema_change_after_ready_falls_back_without_reusing_failed_transaction(self):
        first = self.anon()[0]
        p = self.lam()
        p.cycle()
        self.assertEqual(self.notif(first)["status"], "SENT")
        self.admin.execute("ALTER TABLE anonymous_messages RENAME COLUMN read_at TO read_at_moved")   # 준비 확인 뒤 구조 변경
        anon, comment = self.anon()[0], self.notify()
        with self.assertLogs("dm_share", level="WARNING") as logs:
            out, _ = p.cycle()
        self.assertTrue(any("sqlstate=42703" in line for line in logs.output))
        self.assertEqual((out["claimed"], self.notif(comment)["status"]), (1, "SENT"))
        self.assertEqual((self.notif(anon)["status"], self.notif(anon)["retry_count"]), ("PENDING", 0))
        self.assertFalse(p.repo._anonymous_ready)
        self.assertEqual(p.cycle()[0]["claimed"], 0, "같은 연결로 다음 주기도 정상 (실패 트랜잭션 재사용 없음)")
        self.admin.execute("ALTER TABLE anonymous_messages RENAME COLUMN read_at_moved TO read_at")
        p.repo._anonymous_checked_at -= dmr.ANONYMOUS_RECHECK_SECONDS + 1     # 다시 확인 주기가 지남
        with self.assertLogs("dm_share", level="INFO"):
            p.cycle()
        self.assertEqual(self.notif(anon)["status"], "SENT", "복구 후 보류했던 쪽지 알림 발송")


class OldSchemaTests(SendFlagOn, PgCase):
    """079 전 / 일부만 있는 DB (test_dm_share 스키마 그대로)."""

    def test_079_absent_comments_still_sent(self):
        comment = self.notify()
        p = self.lam()
        with self.assertLogs("dm_share", level="WARNING"):
            relay, applied = p.cycle()
        self.assertEqual((relay["claimed"], applied, self.notif(comment)["status"]), (1, ["applied"], "SENT"))
        self.assertFalse(p.repo.anonymous_ready())
        service, _client = self.gateway()
        nid = self.notify()
        run(service.poll_once())
        self.assertEqual(self.notif(nid)["status"], "SENT")

    def test_message_id_column_without_required_message_columns_keeps_existing_and_holds_anonymous(self):
        self.admin.execute((SQL_DIR / "072_anonymous_messages.sql").read_text(encoding="utf-8"))   # hidden_for_receiver 없음
        self.admin.execute("ALTER TABLE notifications ADD COLUMN message_id BIGINT")
        self.admin.execute("ALTER TABLE notifications DROP CONSTRAINT chk_notifications_type")
        anon = self.admin.execute("INSERT INTO notifications (receiver_member_id, actor_member_id, notification_type, message_id) "
                                  "VALUES (1, 2, 'ANONYMOUS_MESSAGE', 1) RETURNING notification_id").fetchone()[0]
        comment = self.notify()
        p = self.lam()
        with self.assertLogs("dm_share", level="WARNING"):
            p.cycle()
        self.assertFalse(p.repo.anonymous_ready())
        self.assertEqual(self.notif(comment)["status"], "SENT")
        self.assertEqual((self.notif(anon)["status"], self.notif(anon)["error_message"]), ("PENDING", None))
        self.assertIsNone(self.delivery(anon))


class PermissionTests(AnonymousPg):
    """일회용 DB 안에서 만든 테스트 역할로 실제 권한을 바꾼다 (역할은 테스트 끝에 지운다)."""

    def setUp(self):
        super().setUp()
        from psycopg.conninfo import make_conninfo
        self.role = f"anon_dm_test_{secrets.token_hex(4)}"
        password = secrets.token_urlsafe(18)
        self.admin.execute(f"CREATE ROLE {self.role} LOGIN PASSWORD '{password}'")
        self.admin.execute(f"GRANT USAGE ON SCHEMA public TO {self.role}")
        # 기존 댓글 DM 경로가 쓰는 권한만 (익명 쪽지 관련 테이블은 주지 않는다)
        self.admin.execute(f"GRANT SELECT, UPDATE ON notifications TO {self.role}")
        self.admin.execute(f"GRANT SELECT, INSERT, UPDATE ON {dmr.TABLE} TO {self.role}")
        self.admin.execute(f"GRANT SELECT ON members, posts, recruits, career, comments TO {self.role}")
        self.role_dsn = make_conninfo(dm.DSN, user=self.role, password=password)
        self.clock = [0.0]

    def tearDown(self):
        for db in self._dbs:
            db._reset()
        self.admin.execute(f"DROP OWNED BY {self.role}")
        self.admin.execute(f"DROP ROLE {self.role}")
        super().tearDown()

    def repo(self, app="dm_test", *, send_enabled=None):
        from repositories.db import Database
        db = Database(lambda: self.psycopg.connect(self.role_dsn, autocommit=True, application_name=app,
                                                   options="-c TimeZone=Asia/Seoul"))
        self._dbs.append(db)
        enabled = self.send_enabled if send_enabled is None else send_enabled
        return dmr.DmDeliveryRepository(db, retry_seconds=60, max_attempts=3, monotonic=lambda: self.clock[0],
                                        anonymous_send_enabled=enabled)

    def grant_minimum(self):
        self.admin.execute(f"GRANT SELECT (message_id, conversation_id, sender_member_id, receiver_member_id, hidden_for_receiver, "
                           f"read_at) ON anonymous_messages TO {self.role}")
        self.admin.execute(f"GRANT SELECT (blocker_member_id, blocked_member_id) ON member_blocks TO {self.role}")

    def test_without_new_select_comments_continue_and_anonymous_is_not_skipped(self):
        anon, comment = self.anon()[0], self.notify()
        p = self.lam()
        with self.assertLogs("dm_share", level="WARNING"):
            relay, _ = p.cycle()
        self.assertEqual((relay["claimed"], self.notif(comment)["status"]), (1, "SENT"))
        row = self.notif_full(anon)
        self.assertEqual((row["status"], row["retry_count"], row["error_message"]), ("PENDING", 0, None), "영구 SKIPPED 아님")
        self.assertIsNone(self.delivery(anon))

    def test_minimum_column_grant_then_recheck_sends(self):
        anon = self.anon()[0]
        p = self.lam()
        with self.assertLogs("dm_share", level="WARNING"):
            p.cycle()
        self.grant_minimum()
        has_body = self.admin.execute("SELECT has_column_privilege(%s, 'anonymous_messages', 'body', 'SELECT')",
                                      (self.role,)).fetchone()[0]
        self.assertFalse(has_body, "쪽지 본문 SELECT 권한 없이")
        self.clock[0] = dmr.ANONYMOUS_RECHECK_SECONDS - 1
        self.assertEqual(p.cycle()[0]["claimed"], 0, "다시 확인 주기 전에는 기존 판단 유지 (프로세스 캐시)")
        self.clock[0] = dmr.ANONYMOUS_RECHECK_SECONDS + 1
        with self.assertLogs("dm_share", level="INFO"):
            relay, applied = p.cycle()
        self.assertEqual((relay["claimed"], applied, self.notif(anon)["status"]), (1, ["applied"], "SENT"))

    def test_revoke_after_ready_falls_back_in_new_transaction(self):
        self.grant_minimum()
        first = self.anon()[0]
        p = self.lam()
        p.cycle()
        self.assertEqual(self.notif(first)["status"], "SENT")
        self.admin.execute(f"REVOKE SELECT ON anonymous_messages FROM {self.role}")
        anon, comment = self.anon()[0], self.notify()
        with self.assertLogs("dm_share", level="WARNING") as logs:
            relay, _ = p.cycle()
        self.assertTrue(any("sqlstate=42501" in line for line in logs.output))
        self.assertEqual((relay["claimed"], self.notif(comment)["status"]), (1, "SENT"))
        self.assertEqual((self.notif(anon)["status"], self.notif(anon)["error_message"]), ("PENDING", None))
        self.assertEqual(p.cycle()[0]["claimed"], 0, "다음 주기도 정상")

    def test_summary_distinguishes_flag_off_from_not_ready(self):
        """같은 권한 부족 DB에서: 플래그 ON이면 NOT_READY(구조·권한 문제), OFF면 DISABLED(준비 확인도 안 함)."""
        self.anon()
        with self.assertLogs("dm_share", level="WARNING"):
            on = self.repo("dm_on").summary()
        off_repo = self.repo("dm_off", send_enabled=False)
        with mock.patch.object(off_repo, "anonymous_ready", side_effect=AssertionError("플래그 OFF인데 준비 확인")):
            off = off_repo.summary()
        pick = ("anonymous_pending", "anonymous_send_enabled", "anonymous_ready", "anonymous_send_state")
        self.assertEqual(tuple(on[k] for k in pick), (1, True, False, "NOT_READY"))
        self.assertEqual(tuple(off[k] for k in pick), (1, False, None, "DISABLED"))


# =====================================================================================================================
# Bot 전용 발송 플래그 PLAYMATE_ANONYMOUS_MESSAGE_DM_SEND_ENABLED (기본 OFF)
# =====================================================================================================================
FLAG = "PLAYMATE_ANONYMOUS_MESSAGE_DM_SEND_ENABLED"
LAUNCHER_PATH = REPO / "runtime" / "start_gateway.py"


def tuple_constant(path: Path, name: str) -> tuple:
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{path.name}에 {name} 없음")


class SendFlagConfigTests(unittest.TestCase):
    """설정 해석과 모든 생성 경로(Gateway·DM DB Lambda·EC2 Runner)로의 전달. DB·AWS·Discord 없음."""

    def test_values(self):
        for value in (None, "", "   "):
            env = {} if value is None else {FLAG: value}
            with self.assertNoLogs("dm_share", level="WARNING"):
                self.assertFalse(dm_settings.anonymous_send_enabled(env), repr(value))
        for value in ("false", "0", "no", "off", "FALSE", " Off "):
            with self.assertNoLogs("dm_share", level="WARNING"):
                self.assertFalse(dm_settings.anonymous_send_enabled({FLAG: value}), value)
        for value in ("true", "1", "yes", "on", "TRUE", " On "):
            self.assertTrue(dm_settings.anonymous_send_enabled({FLAG: value}), value)
        for value in ("fasle", "2", "enabled", "truee", "'true'x"):
            with self.assertLogs("dm_share", level="WARNING") as logs:
                self.assertFalse(dm_settings.anonymous_send_enabled({FLAG: value}), value)
            self.assertIn(FLAG, logs.output[0])
            self.assertNotIn(value, logs.output[0].split("(허용:")[0].replace(FLAG, ""), "입력값은 로그에 넣지 않음")

    def test_allowed_values_match_gateway_switches(self):
        self.assertEqual(dm_settings.ANONYMOUS_SEND_TRUE, tuple_constant(ROOT / "config.py", "SWITCH_TRUE"))
        self.assertEqual(dm_settings.ANONYMOUS_SEND_FALSE, tuple_constant(ROOT / "config.py", "SWITCH_FALSE"))
        self.assertEqual(dm_settings.ANONYMOUS_SEND_TRUE, tuple_constant(LAUNCHER_PATH, "SWITCH_TRUE"))

    def test_dm_settings_carry_flag_and_invalid_value_never_blocks_loading(self):
        base = {"DM_SHARE_SEND_QUEUE_URL": SEND_Q if SEND_Q.endswith(".fifo") else SEND_Q + ".fifo"}
        self.assertFalse(dm_settings.load_dm_settings(base).anonymous_send_enabled)
        self.assertTrue(dm_settings.load_dm_settings(dict(base, **{FLAG: "on"})).anonymous_send_enabled)
        with self.assertLogs("dm_share", level="WARNING"):
            loaded = dm_settings.load_dm_settings(dict(base, **{FLAG: "maybe"}))
        self.assertFalse(loaded.anonymous_send_enabled)
        self.assertFalse(make_settings().anonymous_send_enabled, "DmSettings 기본값 OFF")

    def test_db_lambda_and_ec2_runner_build_repository_with_flag(self):
        from db_runner import services as runner_services
        from dm_share import db_lambda
        queue = SEND_Q if SEND_Q.endswith(".fifo") else SEND_Q + ".fifo"
        for value, expected in ((None, False), ("false", False), ("true", True), ("oops", False)):
            env = {k: v for k, v in os.environ.items() if k != FLAG}
            env["DM_SHARE_SEND_QUEUE_URL"] = queue
            if value is not None:
                env[FLAG] = value
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(db_lambda, "SqsPublisher"), \
                    self.assertLogs("dm_share", level="DEBUG") as logs:
                logging.getLogger("dm_share").debug("start")
                lambda_service = db_lambda.build_service()                 # DM DB Lambda (Database는 첫 쿼리 때 연결)
                runner_service = runner_services.build_service("dm")      # EC2 DB Runner도 같은 함수
            for service in (lambda_service, runner_service):
                self.assertIs(service.repo.anonymous_send_enabled, expected, value)
                self.assertIs(service.s.anonymous_send_enabled, expected, value)
            self.assertEqual(any("올바르지 않아" in line for line in logs.output), value == "oops")

    def test_gateway_reads_flag_with_same_function_and_passes_it(self):
        """bot.py는 config import(.env 로드) 뒤 dm_share.settings.anonymous_send_enabled()로 읽어 저장소에 넘긴다.
        config.py는 바꾸지 않는다 (test_safety가 sys.path 없이 config.py 원문을 실행한다)."""
        source = (ROOT / "bot.py").read_text(encoding="utf-8")
        self.assertEqual(source.count("DmDeliveryRepository("), 1, "Gateway의 저장소 생성은 한 곳")
        self.assertIn("from dm_share.settings import anonymous_send_enabled", source)
        self.assertIn("anonymous_send_enabled=anonymous_send_enabled()", source)
        self.assertLess(source.index("from config import"), source.index("anonymous_send_enabled()"))
        config_source = (ROOT / "config.py").read_text(encoding="utf-8")
        self.assertNotIn("from dm_share", config_source)
        self.assertNotIn("import dm_share", config_source)
        child = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if k in os.environ}
        # config는 토큰·서버 ID가 있어야 import된다 (가짜 값, Discord에 연결하지 않는다). .env 자동 로드는 끈다.
        child.update(PYTHON_DOTENV_DISABLED="1", PYTHONIOENCODING="utf-8", DISCORD_BOT_TOKEN="test-only", DISCORD_GUILD_ID="1")
        code = "import config; from dm_share.settings import anonymous_send_enabled; print(anonymous_send_enabled())"
        for value, expected in ((None, "False"), ("false", "False"), ("yes", "True"), ("fasle", "False")):
            env = dict(child) if value is None else dict(child, **{FLAG: value})
            done = subprocess.run([sys.executable, "-c", code],
                                  cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
            self.assertEqual(done.returncode, 0, "잘못된 값이어도 Gateway 설정 로드는 계속")
            self.assertEqual(done.stdout.strip().splitlines()[-1], expected, value)
            self.assertEqual(FLAG in done.stderr, value == "fasle")

    def test_gateway_launcher_passes_flag_without_validation_stop(self):
        spec = importlib.util.spec_from_file_location("start_gateway_250", LAUNCHER_PATH)
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        self.assertIn(FLAG, launcher.GATEWAY_KEYS)
        self.assertNotIn(FLAG, launcher.SWITCHES, "실행기는 이 값으로 종료 78을 내지 않는다")
        with tempfile.TemporaryDirectory() as tmp:
            api, conf = Path(tmp) / "api.env", Path(tmp) / "gateway.conf"
            api.write_text("DB_HOST=127.0.0.1\n", encoding="utf-8")
            for value in ("true", "fasle"):
                conf.write_text(f"{FLAG}={value}\n", encoding="utf-8")
                env = launcher.build_env(api, conf, fetch_secret=lambda: {"DISCORD_BOT_TOKEN": "x", "DISCORD_GUILD_ID": "1"},
                                         base_env={"PATH": ""})
                self.assertEqual(env[FLAG], value)

    def test_repository_default_off_never_checks_catalog(self):
        for kwargs in ({}, {"anonymous_send_enabled": False}, {"anonymous_send_enabled": 1},
                       {"anonymous_send_enabled": "true"}):
            db = FakeDb([])                                     # 준비 확인 쿼리를 하면 IndexError
            repo = dmr.DmDeliveryRepository(db, **kwargs)
            self.assertFalse(repo.anonymous_send_enabled, kwargs)
            with self.assertLogs("dm_share", level="INFO") as logs:
                claims = repo.claim("GATEWAY", T0, limit=5, stale_seconds=60)
            self.assertEqual((db.ready_calls, db.transactions[0][0], len(claims)), (0, dmr.CANDIDATES_SQL, 1), kwargs)
            self.assertTrue(any("발송 플래그 OFF" in line for line in logs.output))
            self.assertIsNone(repo._anonymous_ready)
            with self.assertNoLogs("dm_share", level="INFO"):
                repo.claim("GATEWAY", T0, limit=5, stale_seconds=60)     # 안내 로그는 프로세스당 한 번

    def test_repository_on_uses_readiness_then_anonymous_sql(self):
        db = FakeDb([True])
        repo = dmr.DmDeliveryRepository(db, anonymous_send_enabled=True)
        with self.assertLogs("dm_share", level="INFO"):
            repo.claim("GATEWAY", T0, limit=5, stale_seconds=60)
        self.assertEqual((db.ready_calls, db.transactions[0][0]), (1, dmr.CANDIDATES_WITH_ANONYMOUS_SQL))


class SendFlagPgTests(AnonymousPg):
    """실제 PG에서 발송 플래그 OFF / 재활성화 / 진행 중 작업 (기본 OFF로 둔다)."""
    send_enabled = False

    def held(self, nid):
        row = self.notif_full(nid)
        return row["status"], row["retry_count"], row["error_message"], row["last_attempt_at"], self.delivery(nid)

    def test_off_holds_anonymous_and_claims_comments_without_readiness_check(self):
        anon, comment, reply = self.anon()[0], self.notify(), self.notify(kind="REPLY")
        p = self.lam()
        with mock.patch.object(dmr.DmDeliveryRepository, "anonymous_ready", side_effect=AssertionError("준비 확인 호출")):
            with self.assertLogs("dm_share", level="INFO") as logs:
                relay, applied = p.cycle()
            self.assertEqual((relay["claimed"], sorted(applied)), (2, ["applied", "applied"]))
            self.assertEqual([j["unit_id"] for j in p.results], [f"dm-{comment}", f"dm-{reply}"])
            self.assertEqual({self.notif(n)["status"] for n in (comment, reply)}, {"SENT"})
            self.assertEqual(self.held(anon), ("PENDING", 0, None, None, None), "retry_count·error_message·시도 시각 불변")
            self.assertFalse(any(line.startswith("WARNING") for line in logs.output), "플래그 OFF는 준비 부족 경고가 아님")
            self.assertEqual(p.at(T0 + timedelta(minutes=5)).cycle()[0]["claimed"], 0)
            self.assertEqual(self.held(anon), ("PENDING", 0, None, None, None))
        self.assertIsNone(p.repo._anonymous_ready)
        self.assertEqual(len(p.fake.bot_messages()), 2)

    def test_gateway_and_scheduler_apply_same_flag(self):
        anon, comment = self.anon()[0], self.notify()
        service, client = self.gateway(send_enabled=False)
        run(service.poll_once())
        self.assertEqual([text.split("\n")[0] for _, text in client.sent], ["💬 내 게시글에 새 댓글이 달렸어요."])
        self.assertEqual(self.held(anon), ("PENDING", 0, None, None, None))
        self.assertEqual(self.lam().cycle()[0]["claimed"], 0, "Scheduler(Lambda 경로)도 OFF면 선점 안 함")
        self.assertEqual(self.held(anon), ("PENDING", 0, None, None, None))
        self.assertEqual(self.notif(comment)["status"], "SENT")
        service, client = self.gateway(send_enabled=True)
        run(service.poll_once())
        self.assertEqual([text.split("\n")[0] for _, text in client.sent], [TITLE])
        self.assertEqual(self.notif(anon)["status"], "SENT")

    def test_reenable_applies_claim_time_policy_to_held_rows(self):
        other = self.member()
        ok = self.anon()[0]
        read_nid, read_msg, _ = self.anon()
        hidden_nid, hidden_msg, _ = self.anon()
        blocked_nid, _, blocked_conv = self.anon(sender=other)
        comment = self.notify()
        p = self.lam()
        p.cycle()
        self.assertEqual({self.notif(n)["status"] for n in (ok, read_nid, hidden_nid, blocked_nid)}, {"PENDING"})
        self.assertEqual(self.notif(comment)["status"], "SENT")
        # 보류 중에 읽음·숨김·차단
        self.admin.execute("UPDATE anonymous_messages SET read_at = NOW() WHERE message_id = %s", (read_msg,))
        self.admin.execute("UPDATE anonymous_messages SET hidden_for_receiver = TRUE WHERE message_id = %s", (hidden_msg,))
        self.block(RECEIVER, other, blocked_conv)
        self.restart(p, True)
        with self.assertLogs("dm_share", level="INFO"):
            relay, applied = p.at(T0 + timedelta(minutes=10)).cycle()
        self.assertEqual((relay["claimed"], applied, self.notif(ok)["status"]), (1, ["applied"], "SENT"))
        self.assertEqual([(self.notif(n)["status"], self.notif(n)["error_message"]) for n in (read_nid, hidden_nid, blocked_nid)],
                         [("SKIPPED", "이미 읽은 쪽지"), ("SKIPPED", "숨김 쪽지"), ("SKIPPED", "차단 관계")])
        self.assertEqual([m["embeds"][0]["title"] for m in p.fake.bot_messages()][-1], TITLE)
        self.assertEqual(len(p.fake.bot_messages()), 2, "댓글 1 + 정상 쪽지 1")

    def test_off_after_claim_keeps_result_processing(self):
        """플래그 ON으로 선점·발행된 작업은 OFF로 다시 띄운 뒤에도 Worker가 보내고 결과가 반영된다 (취소하지 않음)."""
        nid = self.anon()[0]
        p = self.restart(self.lam(), True)
        with self.assertLogs("dm_share", level="INFO"):
            self.assertEqual(p.relay()["claimed"], 1)
        self.restart(p, False)
        p.run_worker()
        self.assertEqual(p.apply_results(), ["applied"])
        self.assertEqual((self.notif(nid)["status"], self.delivery(nid)["status"], self.delivery(nid)["sender"]),
                         ("SENT", "SENT", "LAMBDA"))

    def test_off_keeps_comment_retry(self):
        comment = self.notify()
        p = self.lam()
        p.fake.fail_post = ["429"]
        p.cycle()
        self.assertEqual((self.notif(comment)["status"], self.notif(comment)["retry_count"]), ("PENDING", 1))
        self.age_attempts()
        out, applied = p.at(T0 + timedelta(seconds=61)).cycle()
        self.assertEqual((out["claimed"], applied, self.notif(comment)["status"]), (1, ["applied"], "SENT"))

    def test_off_still_verifies_unknown_and_marks_sent(self):
        nid = self.anon()[0]
        p = self.restart(self.lam(), True)
        p.fake.fail_post = ["late500"]
        with self.assertLogs("dm_share", level="INFO"):
            p.cycle()
        self.assertEqual(self.delivery(nid)["status"], "UNKNOWN")
        self.restart(p, False)
        p.fake.release_delayed(T0 + timedelta(seconds=20))
        p.at(T0 + timedelta(minutes=31)).cycle()
        self.assertEqual((self.delivery(nid)["status"], self.notif(nid)["status"]), ("SENT", "SENT"))
        self.assertEqual(len(p.fake.bot_messages()), 1, "확인 작업은 재발송이 아님")

    def test_off_verification_absent_does_not_create_new_send_until_reenabled(self):
        nid = self.anon()[0]
        p = self.restart(self.lam(), True)
        p.fake.fail_post = ["500"]
        with self.assertLogs("dm_share", level="INFO"):
            p.cycle()
        self.assertEqual(self.delivery(nid)["status"], "UNKNOWN")
        self.restart(p, False)
        p.at(T0 + timedelta(minutes=31)).cycle()
        p.at(T0 + timedelta(minutes=42)).cycle()
        self.assertEqual((self.delivery(nid)["status"], self.notif(nid)["status"], self.notif(nid)["retry_count"]),
                         ("FAILED", "PENDING", 1), "확인 결과(전송 안 됨)는 OFF에서도 반영")
        self.age_attempts()
        self.age_retry()
        out, _ = p.at(T0 + timedelta(minutes=44)).cycle()
        self.assertEqual((out["claimed"], self.delivery(nid)["status"], self.notif(nid)["status"]), (0, "FAILED", "PENDING"),
                         "OFF면 새 send 작업을 선점하지 않음")
        self.assertEqual((p.fake.bot_messages(), [j for j in p.jobs() if j["type"] == contract.TYPE_SEND]), ([], []))
        self.restart(p, True)
        with self.assertLogs("dm_share", level="INFO"):
            out, applied = p.at(T0 + timedelta(minutes=45)).cycle()
        self.assertEqual((out["claimed"], applied, self.notif(nid)["status"]), (1, ["applied"], "SENT"))
        self.assertEqual(len(p.fake.bot_messages()), 1)

    def test_summary_when_off(self):
        self.anon()
        out = self.lam().service.summary()
        self.assertEqual((out["anonymous_pending"], out["anonymous_send_enabled"], out["anonymous_ready"],
                          out["anonymous_send_state"]), (1, False, None, "DISABLED"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
