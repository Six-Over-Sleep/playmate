"""Opt-in PostgreSQL notification contract tests, dedicated disposable DB only."""
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import psycopg2
from psycopg2.extras import RealDictCursor
import pytest

from backend.app.repositories import notification_repository as repo
from backend.app.repositories import board_repository as board_repo
from backend.tests.local_test_db import require_local_test_db_url

DB_ENV = 'PLAYMATE_NOTIFICATION_TEST_DB_URL'
ROOT = Path(__file__).resolve().parents[3]

# Only the columns read by the notification repository are modeled here.
# Notification tables and indexes are taken from 035, with the 059 cutover.
SOURCE_DDL = """
CREATE TABLE public.members (member_id bigint PRIMARY KEY, nickname varchar(50), member_status varchar(24), role_code varchar(24));
CREATE TABLE public.boards (board_id bigint PRIMARY KEY, deleted_at timestamp, scope_type varchar(24), read_policy varchar(24), institution_id bigint, program_id bigint, cohort_id bigint);
CREATE TABLE public.posts (post_id bigint PRIMARY KEY, board_id bigint REFERENCES public.boards, author_member_id bigint REFERENCES public.members, post_type varchar(24), post_status varchar(24), deleted_at timestamp, title varchar(150));
CREATE TABLE public.comments (comment_id bigint PRIMARY KEY, post_id bigint REFERENCES public.posts, author_member_id bigint REFERENCES public.members, body text, deleted_at timestamp, is_anonymous boolean NOT NULL DEFAULT false, parent_comment_id bigint REFERENCES public.comments, reply_to_comment_id bigint REFERENCES public.comments);
CREATE TABLE public.recruits (post_id bigint REFERENCES public.posts);
CREATE TABLE public.cohorts (cohort_id bigint PRIMARY KEY, institution_id bigint, program_id bigint);
CREATE TABLE public.member_enrollments (member_id bigint REFERENCES public.members, cohort_id bigint REFERENCES public.cohorts, enrollment_status varchar(24));
CREATE TABLE public.post_reactions (post_id bigint REFERENCES public.posts, member_id bigint REFERENCES public.members, reaction_type varchar(24), PRIMARY KEY(post_id,reaction_type,member_id));
CREATE TABLE public.comment_likes (comment_id bigint REFERENCES public.comments, member_id bigint REFERENCES public.members, PRIMARY KEY(comment_id,member_id));
CREATE TABLE public.dm_messages (message_id bigint PRIMARY KEY);
CREATE TABLE public.achievement_definitions (achievement_id bigint PRIMARY KEY);
CREATE TABLE public.game_badges (badge_id bigint PRIMARY KEY);
"""
SEED = """
INSERT INTO public.members VALUES (1,'owner','ACTIVE','USER'),(2,'writer','ACTIVE','USER'),(3,'replyer','ACTIVE','USER'),(4,'admin','ACTIVE','ADMIN'),(5,'inactive','WITHDRAWN','USER');
INSERT INTO public.boards VALUES (10,NULL,'LEGACY','SCOPE_ONLY',NULL,NULL,NULL),(11,NULL,'COHORT','SCOPE_ONLY',100,200,300);
INSERT INTO public.cohorts VALUES (300,100,200),(301,100,200);
INSERT INTO public.posts VALUES (20,10,1,'BOARD','PUBLISHED',NULL,'post'),(21,11,1,'BOARD','PUBLISHED',NULL,'private'),(22,10,1,'CAREER','PUBLISHED',NULL,'career'),(23,10,1,'BOARD','PUBLISHED',NULL,'recruit');
INSERT INTO public.recruits VALUES (23);
INSERT INTO public.comments VALUES (101,20,2,'hello',NULL,false,NULL,NULL),(102,20,3,'anonymous reply',NULL,true,101,101),(103,20,1,'direct reply',NULL,false,101,102),(104,21,2,'scoped',NULL,false,NULL,NULL),(105,20,1,'self',NULL,false,NULL,NULL),(106,22,2,'career',NULL,false,NULL,NULL),(107,23,2,'recruit',NULL,false,NULL,NULL),(108,20,5,'withdrawn',NULL,false,NULL,NULL);
INSERT INTO public.post_reactions VALUES (20,2,'LIKE');
INSERT INTO public.comment_likes VALUES (101,3);
"""


@pytest.fixture(scope='module')
def dsn():
    url = require_local_test_db_url(DB_ENV)
    # A new DB with a random suffix is required, not the regular shared test DB.
    conn = psycopg2.connect(url, connect_timeout=5)
    try:
        with conn, conn.cursor() as cur:
            cur.execute('SELECT current_database()')
            if not re.fullmatch(r'pm_notification_test_[0-9a-f]{12}', cur.fetchone()[0]):
                pytest.fail('Dedicated randomly named notification test database required')
            cur.execute("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f','S')")
            if cur.fetchone()[0]:
                pytest.fail('Test database public schema must be empty; no existing tables will be modified')
            cur.execute(SOURCE_DDL)
            source = (ROOT/'database/sql/035_member_achievements_notifications.sql').read_text(encoding='utf-8-sig')
            start = source.index('CREATE TABLE IF NOT EXISTS public.notification_preferences')
            end = source.index('-- GameZone', start)
            cur.execute(source[start:end])
            cur.execute('''ALTER TABLE public.user_notifications DROP CONSTRAINT chk_user_notifications_one_target;
                ALTER TABLE public.user_notifications DROP COLUMN game_badge_id;
                ALTER TABLE public.user_notifications ADD CONSTRAINT chk_user_notifications_one_target
                CHECK (num_nonnulls(post_id, comment_id, dm_message_id, achievement_id) <= 1);''')
        yield url
    finally:
        conn.close()


@pytest.fixture
def cursor(dsn):
    conn = psycopg2.connect(dsn, connect_timeout=5)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SET LOCAL statement_timeout='10s'")
            cur.execute(SEED)
            yield cur
    finally:
        conn.rollback()
        conn.close()


def rows(cur, member=1, category='all'):
    return repo.list_notifications(cur, member, category, 50)


def test_four_event_types_and_direct_reply_recipient(cursor):
    c = cursor
    assert repo.create_comment_notification(c,101,2)
    assert repo.create_comment_notification(c,102,3)
    assert repo.create_comment_notification(c,103,1)
    assert repo.create_post_like_notification(c,20,2)
    assert repo.create_comment_like_notification(c,101,3)
    assert {r['type'] for r in rows(c,1)} == {'POST_COMMENT','POST_LIKE'}
    assert {r['type'] for r in rows(c,2)} == {'COMMENT_REPLY','COMMENT_LIKE'}
    assert [r['comment_id'] for r in rows(c,3)] == [103]
    assert repo.unread_counts(c,1) == {'total':2,'comment':1,'like':1}
    assert repo.unread_counts(c,2) == {'total':2,'comment':1,'like':1}
    c.execute('SELECT body,title FROM public.user_notifications')
    assert all(r['body'] is None and 'writer' not in r['title'] for r in c.fetchall())


def test_anonymity_edits_and_deleted_target(cursor):
    c = cursor
    assert repo.create_comment_notification(c,101,2)
    assert rows(c)[0]['display_name'] == 'writer'
    c.execute("UPDATE public.comments SET is_anonymous=true,body=repeat('x',600) WHERE comment_id=101")
    result = rows(c)[0]
    assert result['display_name'] == '익명' and len(result['preview_text']) == 500
    assert not {'actor_member_id','event_key'} & result.keys()
    c.execute('UPDATE public.comments SET deleted_at=now() WHERE comment_id=101')
    assert rows(c) == [] and repo.unread_counts(c,1)['total'] == 0


def test_preferences_self_out_of_scope_and_inactive(cursor):
    c = cursor
    c.execute("INSERT INTO public.notification_preferences(member_id,notification_type,enabled) VALUES (1,'COMMENT',false)")
    assert not repo.create_comment_notification(c,101,2)
    c.execute('DELETE FROM public.notification_preferences')
    for target, actor in [(105,1),(106,2),(107,2),(108,5),(101,3)]:
        assert not repo.create_comment_notification(c,target,actor)
    assert not repo.create_comment_notification(c,104,2)
    assert rows(c) == []


@pytest.mark.parametrize('scope,policy,enrollment,role,allowed', [
    ('COHORT','SCOPE_ONLY',300,'USER',True),('COHORT','SCOPE_ONLY',301,'USER',False),
    ('COHORT','ALL_VERIFIED',301,'USER',True),('NATIONAL','SCOPE_ONLY',None,'USER',False),
    ('NATIONAL','SCOPE_ONLY',300,'USER',True),('PROGRAM','SCOPE_ONLY',301,'USER',True),
    ('INSTITUTION','SCOPE_ONLY',301,'USER',True),('COHORT','SCOPE_ONLY',None,'ADMIN',True),
])
def test_board_scope(cursor,scope,policy,enrollment,role,allowed):
    c = cursor
    c.execute('UPDATE public.boards SET scope_type=%s,read_policy=%s WHERE board_id=11',(scope,policy))
    c.execute('UPDATE public.members SET role_code=%s WHERE member_id=1',(role,))
    if enrollment is not None:
        c.execute("INSERT INTO public.member_enrollments VALUES (1,%s,'COMPLETED')",(enrollment,))
    assert repo.create_comment_notification(c,104,2) is allowed
    assert bool(rows(c)) is allowed
    c.execute('UPDATE public.boards SET deleted_at=now() WHERE board_id=11')
    assert not rows(c) and repo.unread_counts(c,1)['total']==0


def test_idempotency_unlike_and_relike(cursor):
    c=cursor
    assert repo.create_post_like_notification(c,20,2)
    assert not repo.create_post_like_notification(c,20,2)
    first=rows(c)[0]['notification_id']
    assert rows(c)[0]['display_name']=='익명'
    assert board_repo.unlike_post(c,20,2)
    assert not rows(c)  # stale notification cannot leak before cleanup
    assert repo.delete_post_like_notification(c,20,2)
    assert not repo.delete_post_like_notification(c,20,2)
    assert board_repo.like_post(c,20,2)
    assert repo.create_post_like_notification(c,20,2)
    assert rows(c)[0]['notification_id'] != first
    assert repo.create_comment_like_notification(c,101,3)
    assert board_repo.unlike_comment(c,101,3)
    assert repo.delete_comment_like_notification(c,101,3)
    assert not rows(c,2)


def test_read_owner_scope_pagination_and_read_all(cursor):
    c=cursor
    assert repo.create_comment_notification(c,101,2)
    assert repo.create_post_like_notification(c,20,2)
    page=repo.list_notifications(c,1,'all',1)
    assert len(page)==2  # repository fetches limit+1
    first,second=page
    assert first['notification_id']>second['notification_id']
    assert repo.list_notifications(c,1,'all',1,(first['created_at'],first['notification_id']))==[second]
    assert not repo.mark_read(c,2,first['notification_id'])
    assert repo.mark_read(c,1,first['notification_id'])
    at=rows(c)[0]['read_at']
    assert repo.mark_read(c,1,first['notification_id']) and rows(c)[0]['read_at']==at
    assert repo.mark_all_read(c,1)==1 and repo.mark_all_read(c,1)==0
    assert repo.unread_counts(c,1)['total']==0
    assert len(rows(c,1,'comment'))==len(rows(c,1,'like'))==1


def test_activity_and_notification_roll_back_together(cursor):
    c=cursor
    c.execute('SAVEPOINT activity')
    assert board_repo.like_post(c,20,3)
    assert repo.create_post_like_notification(c,20,3)
    c.execute('ROLLBACK TO SAVEPOINT activity')
    assert not rows(c)
    c.execute('SELECT count(*) AS n FROM public.post_reactions WHERE member_id=3')
    assert c.fetchone()['n']==0


def test_two_concurrent_like_requests_create_one_event(dsn):
    # Separate committed fixture on the dedicated DB. All other tests roll back.
    conn=psycopg2.connect(dsn,connect_timeout=5)
    try:
        with conn,conn.cursor() as c:
            c.execute(SEED)
            c.execute('DELETE FROM public.post_reactions')
        barrier=Barrier(2,timeout=10)
        def request():
            db=psycopg2.connect(dsn,connect_timeout=5)
            try:
                with db,db.cursor(cursor_factory=RealDictCursor) as c:
                    c.execute("SET LOCAL statement_timeout='10s'")
                    barrier.wait()
                    created=board_repo.like_post(c,20,2)
                    if created:
                        assert repo.create_post_like_notification(c,20,2)
                    return created
            finally:
                db.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            result=list(pool.map(lambda _: request(), range(2)))
        assert sorted(result)==[False,True]
        with conn,conn.cursor(cursor_factory=RealDictCursor) as c:
            assert len(rows(c))==1
            assert repo.unread_counts(c,1)['total']==1
    finally:
        # Only rows seeded by this test in its own empty, disposable DB.
        with conn,conn.cursor() as c:
            c.execute('TRUNCATE public.members,public.boards,public.cohorts CASCADE')
        conn.close()
