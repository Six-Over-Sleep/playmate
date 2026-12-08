"""모임장 회원 탈퇴(Issue #211)와 Discord Bot 채널 생성·관리의 잠금 경합 테스트.

실제 Backend member_service.withdraw_member와 Bot PostgresMeetingRepository를 같은 일회용 로컬 PostgreSQL에서
동시에 실행한다 (public 스키마를 다시 만든다). 실제 Discord에는 접속하지 않는다 (채널 ID는 가짜 값).
  PLAYMATE_TEST_PG_DSN="host=127.0.0.1 port=55432 user=postgres password=test dbname=pm" python tests/test_host_withdrawal.py

확인하는 것:
  - 탈퇴가 먼저 확정되면 뒤늦은 채널 생성 확정(complete_provisioning)이 거부된다 (방금 만든 채널만 정리하는 기존 경로).
  - 채널 확정이 먼저면 기존 채널로 유지된다 (웹 삭제 정리 대상 아님, 권한 동기화 대상).
  - Bot이 recruits 행 락(무활동 삭제의 meeting_lock)을 잡고 있으면 탈퇴가 교착 없이 기다렸다가 끝난다.
잠금 대기는 pg_stat_activity의 wait_event_type='Lock'으로 실제로 확인한다.
"""
import asyncio
import os
import sys
import threading
import time
import unittest
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
sys.path.insert(0, str(ROOT))
os.environ["DISCORD_BOT_TOKEN"] = "verification-only"
os.environ["DISCORD_GUILD_ID"] = "1"
for _name in ("PLAYMATE_WEB_BASE_URL", "PLAYMATE_TEST_MODE", "DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD",
              "DB_NAME", "DB_SSLMODE"):
    os.environ[_name] = ""

from config import KST  # noqa: E402
from repositories.meeting_repository import (  # noqa: E402
    PostgresMeetingRepository,
    ProvisioningRejected,
    kst_naive_now,
)

DSN = os.environ.get("PLAYMATE_TEST_PG_DSN")
HOST, GUEST = 1, 2
DISCORD = {HOST: "1001", GUEST: "1002"}
MEETUP = 10
FAKE_CHANNEL_ID = 900000000000000010

SCHEMA = """
CREATE TABLE members (member_id BIGINT PRIMARY KEY, discord_id VARCHAR(64) UNIQUE, nickname VARCHAR(50),
    member_status VARCHAR(20) DEFAULT 'ACTIVE', role_code VARCHAR(20) DEFAULT 'USER', course VARCHAR(40), cohort INT,
    profile_image_url TEXT, external_dm_opt_in BOOLEAN, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE posts (post_id BIGINT PRIMARY KEY, author_member_id BIGINT NOT NULL REFERENCES members, title VARCHAR(100),
    post_type VARCHAR(30), post_status VARCHAR(20), deleted_at TIMESTAMP, updated_at TIMESTAMP);
CREATE TABLE recruits (recruit_id BIGINT PRIMARY KEY, post_id BIGINT NOT NULL UNIQUE REFERENCES posts,
    recruit_mode VARCHAR(20) NOT NULL, state VARCHAR(20) NOT NULL, deadline_at TIMESTAMP, regular_start_date DATE,
    meeting_start TIMESTAMP, updated_at TIMESTAMP);
CREATE TABLE recruit_members (recruit_id BIGINT REFERENCES recruits, member_id BIGINT REFERENCES members,
    role VARCHAR(20), status VARCHAR(20), PRIMARY KEY (recruit_id, member_id));
CREATE TABLE recruit_programs (recruit_id BIGINT PRIMARY KEY REFERENCES recruits);
CREATE TABLE member_enrollments (enrollment_id BIGINT PRIMARY KEY, member_id BIGINT);
CREATE TABLE enrollment_verifications (verification_id BIGINT PRIMARY KEY,
    enrollment_id BIGINT REFERENCES member_enrollments(enrollment_id));
CREATE TABLE member_career_specs (member_id BIGINT PRIMARY KEY);
CREATE TABLE notifications (notification_id BIGINT PRIMARY KEY, receiver_member_id BIGINT, actor_member_id BIGINT);
CREATE TABLE post_reactions (post_id BIGINT, member_id BIGINT, reaction_type VARCHAR(10));
-- tests/test_db_integration.py와 같은 Bot 채널 테이블 (022 마이그레이션은 notifications 전체 구조를 요구한다)
CREATE TABLE recruit_discord_channels (
  recruit_id bigint NOT NULL PRIMARY KEY REFERENCES recruits(recruit_id),
  discord_category_id varchar(32) UNIQUE, discord_text_channel_id varchar(32) UNIQUE,
  discord_voice_channel_id varchar(32) UNIQUE,
  sync_status varchar(20) NOT NULL DEFAULT 'PENDING' CHECK (sync_status IN ('PENDING','SUCCESS','FAILED')),
  sync_error text, synced_at timestamptz, last_activity_at timestamptz,
  inactivity_warned_at timestamptz, scheduled_delete_at timestamptz, discord_deleted_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now());
INSERT INTO members (member_id, discord_id, nickname) VALUES (1, '1001', 'host'), (2, '1002', 'guest');
INSERT INTO posts (post_id, author_member_id, title, post_type) VALUES (10, 1, '모임', 'RECRUIT');
INSERT INTO recruits (recruit_id, post_id, recruit_mode, state, deadline_at)
    VALUES (10, 10, 'regular', 'OPEN', (now() AT TIME ZONE 'Asia/Seoul') - interval '30 days');
INSERT INTO recruit_members VALUES (10, 1, 'HOST', 'JOINED'), (10, 2, 'MEMBER', 'JOINED');
"""


def run_in_thread(target):
    box = {}

    def runner():
        try:
            box["result"] = target()
        except BaseException as error:  # noqa: BLE001 - 메인 스레드에서 검사한다
            box["error"] = error
    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    return thread, box


@unittest.skipUnless(DSN, "PLAYMATE_TEST_PG_DSN 없음: PostgreSQL 통합 테스트 미실시")
class HostWithdrawalRace(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        if conninfo_to_dict(DSN).get("host") not in ("127.0.0.1", "localhost"):
            self.fail("일회용 로컬 DB(127.0.0.1/localhost)에서만 실행합니다.")
        self.psycopg = psycopg
        self.admin = psycopg.connect(DSN, autocommit=True, options="-c TimeZone=Asia/Seoul")
        self.admin.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
        self.admin.execute(SCHEMA)
        self.repo = PostgresMeetingRepository(self.bot_connect)
        self._events = []

    def tearDown(self):
        for event in self._events:
            event.set()
        self.repo._reset_connection()
        self.admin.close()

    def bot_connect(self):
        return self.psycopg.connect(DSN, autocommit=True, options="-c TimeZone=Asia/Seoul",
                                    application_name="bot211")

    def event(self):
        event = threading.Event()
        self._events.append(event)
        return event

    # -- Backend 탈퇴 (실제 코드, db_cursor만 테스트 DB로) ------------------------------------------
    def withdraw(self, member_id=HOST, pause=None, paused=None):
        sys.path.insert(0, str(REPO / "backend"))
        from app.services import member_service

        @contextmanager
        def cursor_factory(commit=False, **_):
            import psycopg2
            from psycopg2.extras import RealDictCursor
            conn = psycopg2.connect(DSN, application_name="withdraw211", options="-c TimeZone=Asia/Seoul")
            try:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    yield cur
                if pause is not None:  # 정리(잠금 포함)를 마친 뒤 commit 직전에 멈춘다
                    paused.set()
                    assert pause.wait(15)
                if commit:
                    conn.commit()
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.close()

        original = member_service.db_cursor
        member_service.db_cursor = cursor_factory
        try:
            return member_service.withdraw_member(member_id, DISCORD[member_id])
        finally:
            member_service.db_cursor = original

    def waiting(self, app):
        for _ in range(200):
            n = self.admin.execute("SELECT count(*) FROM pg_stat_activity "
                                   "WHERE application_name = %s AND wait_event_type = 'Lock'", (app,)).fetchone()[0]
            if n:
                return True
            time.sleep(0.05)
        return False

    def row(self):
        cur = self.admin.execute("SELECT * FROM recruit_discord_channels WHERE recruit_id = %s", (MEETUP,))
        found = cur.fetchone()
        return None if found is None else dict(zip([d.name for d in cur.description], found))

    def post_status(self):
        return self.admin.execute("SELECT post_status FROM posts WHERE post_id = %s", (MEETUP,)).fetchone()[0]

    # -- 시나리오 ---------------------------------------------------------------------------------
    def test_withdraw_committed_while_complete_waits_rejects_channel(self):
        self.assertTrue(self.repo.claim_provisioning(MEETUP, kst_naive_now()), "탈퇴 전: 생성 선점")
        pause, paused = self.event(), self.event()
        tw, wbox = run_in_thread(lambda: self.withdraw(pause=pause, paused=paused))
        self.assertTrue(paused.wait(10), "탈퇴가 정리 후 commit 직전에 멈추지 않았습니다")
        tc, cbox = run_in_thread(
            lambda: self.repo.complete_provisioning(MEETUP, FAKE_CHANNEL_ID, datetime.now(KST)))
        self.assertTrue(self.waiting("bot211"), "채널 확정이 탈퇴의 recruits 행 잠금을 기다리지 않았습니다")
        pause.set()
        tw.join(15)
        tc.join(15)
        self.assertIs(wbox.get("result"), True)
        self.assertIsInstance(cbox.get("error"), ProvisioningRejected,
                              "락을 기다린 뒤 최신 글 상태(HOST_WITHDRAWN)로 다시 판정해 확정을 거부해야 한다")
        self.assertEqual(cbox["error"].reason, "state")
        self.assertNotEqual(self.row()["sync_status"], "SUCCESS")
        self.assertEqual(self.post_status(), "HOST_WITHDRAWN")
        self.assertFalse(self.repo.claim_provisioning(MEETUP, kst_naive_now()), "이후 재선점도 거부")

    def test_channel_confirmed_before_withdraw_is_kept(self):
        self.assertTrue(self.repo.claim_provisioning(MEETUP, kst_naive_now()))
        self.repo.complete_provisioning(MEETUP, FAKE_CHANNEL_ID, datetime.now(KST))
        self.assertTrue(self.withdraw())
        self.assertEqual(self.post_status(), "HOST_WITHDRAWN")
        row = self.row()
        self.assertEqual((row["sync_status"], row["discord_deleted_at"]), ("SUCCESS", None))
        self.assertEqual(self.repo.list_deleted_meeting_channels(100), [], "웹 삭제 정리 대상이 아니다")
        self.assertEqual(self.repo.participant_status(MEETUP, int(DISCORD[GUEST])), "JOINED", "기존 참여자 권한 유지 대상")
        self.assertEqual({s["recruit_id"] for s in self.repo.list_participant_states()}, {MEETUP},
                         "권한 동기화 대상에 남는다")

    def test_withdraw_waits_for_bot_meeting_lock_without_deadlock(self):
        self.assertTrue(self.repo.claim_provisioning(MEETUP, kst_naive_now()))
        self.repo.complete_provisioning(MEETUP, FAKE_CHANNEL_ID, datetime.now(KST))
        lock_repo = PostgresMeetingRepository(self.bot_connect)
        held, release = self.event(), self.event()

        async def hold_lock():
            async with lock_repo.meeting_lock(MEETUP):  # 무활동 삭제가 Discord 호출 동안 잡는 recruits FOR SHARE
                held.set()
                while not release.is_set():
                    await asyncio.sleep(0.05)
        tl, lbox = run_in_thread(lambda: asyncio.run(hold_lock()))
        self.assertTrue(held.wait(10), "Bot 락을 잡지 못했습니다")
        tw, wbox = run_in_thread(self.withdraw)
        self.assertTrue(self.waiting("withdraw211"), "탈퇴가 Bot의 recruits 행 락을 기다리지 않았습니다")
        release.set()
        tl.join(15)
        tw.join(15)
        self.assertNotIn("error", lbox)
        self.assertIs(wbox.get("result"), True, wbox)
        self.assertEqual(self.post_status(), "HOST_WITHDRAWN")
        lock_repo._reset_connection()


if __name__ == "__main__":
    unittest.main(verbosity=1)
