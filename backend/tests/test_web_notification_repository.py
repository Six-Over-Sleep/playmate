"""Unit-level SQL contract tests, no shared database connection."""
from unittest.mock import Mock

import pytest

from backend.app.repositories import notification_repository as repo


CREATE = [repo.create_comment_notification, repo.create_post_like_notification,
          repo.create_comment_like_notification]
DELETE = [(repo.delete_post_like_notification, 'post-like', 'post_id'),
          (repo.delete_comment_like_notification, 'comment-like', 'comment_id')]


@pytest.mark.parametrize('operation', CREATE)
@pytest.mark.parametrize('rowcount', [0, 1])
def test_insert_contract(operation, rowcount):
    cursor = Mock(rowcount=rowcount)
    assert operation(cursor, 101, 501) is bool(rowcount)
    cursor.execute.assert_called_once()
    sql, params = cursor.execute.call_args.args
    assert params == {'target_id': 101, 'actor_id': 501}
    assert 'INSERT INTO public.user_notifications' in sql
    assert 'INSERT INTO public.notifications' not in sql
    assert 'ON CONFLICT (receiver_member_id, event_key) WHERE event_key IS NOT NULL DO NOTHING' in sql
    assert 'target.receiver_id <> target.actor_id' in sql
    assert 'COALESCE(pref.enabled, TRUE)' in sql
    assert "actor.member_status = 'ACTIVE'" in sql
    assert "receiver.member_status = 'ACTIVE'" in sql
    assert "p.post_type = 'BOARD'" in sql
    assert 'b.deleted_at IS NULL' in sql
    assert 'p.deleted_at IS NULL' in sql
    assert 'nickname' not in sql and 'c.body' not in sql
    assert '101' not in sql and '501' not in sql
    assert not cursor.commit.called


def test_comment_uses_actual_reply_target_and_only_one_fk():
    cursor = Mock(rowcount=1)
    repo.create_comment_notification(cursor, 101, 501)
    sql = cursor.execute.call_args.args[0]
    assert 'COALESCE(c.reply_to_comment_id, c.parent_comment_id)' in sql
    assert 'reply_target.post_id = c.post_id' in sql
    assert 'reply_target.deleted_at IS NULL' in sql
    assert 'reply_target.author_member_id' in sql
    assert 'NULL::bigint AS target_post_id' in sql
    assert "'board:comment:'" in sql and "'board:reply:'" in sql


@pytest.mark.parametrize('operation,key,source,null_column', [
    (repo.create_post_like_notification, 'board:post-like:', 'public.post_reactions', 'target_comment_id'),
    (repo.create_comment_like_notification, 'board:comment-like:', 'public.comment_likes', 'target_post_id'),
])
def test_like_uses_persisted_source(operation, key, source, null_column):
    cursor = Mock(rowcount=1)
    operation(cursor, 101, 501)
    sql = cursor.execute.call_args.args[0]
    assert source in sql and key in sql
    assert f'NULL::bigint AS {null_column}' in sql
    if source == 'public.post_reactions':
        assert "l.reaction_type = 'LIKE'" in sql


@pytest.mark.parametrize('operation,kind,column', DELETE)
@pytest.mark.parametrize('rowcount', [0, 1])
def test_unlike_is_exact_and_idempotent(operation, kind, column, rowcount):
    cursor = Mock(rowcount=rowcount)
    assert operation(cursor, 101, 501) is bool(rowcount)
    cursor.execute.assert_called_once()
    sql, params = cursor.execute.call_args.args
    assert params == {'target_id': 101, 'actor_id': 501,
                      'event_key': f'board:{kind}:101:501'}
    assert 'DELETE FROM public.user_notifications' in sql
    assert f'n.{column}' in sql and 'n.receiver_member_id' in sql
    assert 'n.actor_member_id = %(actor_id)s' in sql
    assert 'n.event_key = %(event_key)s' in sql
    assert "n.notification_type = 'REACTION'" in sql
    assert not cursor.commit.called


def test_board_scope_guard_has_fail_closed_scope_and_enrollment_checks():
    sql = repo.BOARD_READ_GUARD
    for scope in ('LEGACY', 'NATIONAL', 'INSTITUTION', 'PROGRAM', 'COHORT', 'ALL_VERIFIED', 'SCOPE_ONLY'):
        assert f"'{scope}'" in sql
    assert "e.enrollment_status IN ('ACTIVE', 'COMPLETED')" in sql
    assert 'e.member_id = receiver.member_id' in sql
    assert "= 'ADMIN'" in sql
    for column in ('institution_id', 'program_id', 'cohort_id'):
        assert f'b.{column} = co.{column}' in sql


@pytest.mark.parametrize('category,fragment', [
    ('all', ''), ('comment', "AND n.notification_type IN ('COMMENT', 'REPLY')"),
    ('like', "AND n.notification_type = 'REACTION'"),
])
def test_list_visibility_and_pagination(category, fragment):
    cursor = Mock()
    cursor.fetchall.return_value = []
    assert repo.list_notifications(cursor, 7, category, 20, ('2026-12-10T00:00:00+00:00', 42)) == []
    sql, params = cursor.execute.call_args.args
    assert repo._VISIBLE_FROM in sql and fragment in sql
    assert '(n.created_at, n.notification_id) < (%(before_at)s, %(before_id)s)' in sql
    assert 'ORDER BY n.created_at DESC, n.notification_id DESC' in sql
    assert params == {'member_id': 7, 'limit': 21, 'before_at': '2026-12-10T00:00:00+00:00', 'before_id': 42}
    projection = sql.split(repo._VISIBLE_FROM)[0]
    assert 'actor_member_id' not in projection and 'event_key' not in projection
    assert 'c.is_anonymous IS DISTINCT FROM FALSE' in projection
    assert 'LEFT(c.body, 500)' in projection


def test_first_page_has_no_boundary():
    cursor = Mock()
    cursor.fetchall.return_value = []
    repo.list_notifications(cursor, 7, 'all', 10)
    sql, params = cursor.execute.call_args.args
    assert 'before_at' not in sql and params == {'member_id': 7, 'limit': 11}


def test_shared_visibility_excludes_other_modules_stale_likes_and_deleted_targets():
    sql = repo._VISIBLE_FROM
    for prefix in ('board:comment:', 'board:reply:', 'board:post-like:', 'board:comment-like:'):
        assert prefix in sql
    assert repo.BOARD_READ_GUARD in sql and repo.BOARD_POST_GUARD in sql
    assert 'n.dismissed_at IS NULL' in sql and 'c.deleted_at IS NULL' in sql
    assert "actor.member_status = 'ACTIVE'" in sql
    assert 'n.dm_message_id IS NULL AND n.achievement_id IS NULL' in sql
    assert "l.reaction_type = 'LIKE'" in sql and 'public.comment_likes' in sql
    assert 'reply_target.author_member_id = n.receiver_member_id' in sql


def test_count_uses_same_visibility():
    cursor = Mock()
    cursor.fetchone.return_value = {'total': 3, 'comment': 2, 'like': 1}
    assert repo.unread_counts(cursor, 7) == {'total': 3, 'comment': 2, 'like': 1}
    sql, params = cursor.execute.call_args.args
    assert repo._VISIBLE_FROM in sql and 'AND n.read_at IS NULL' in sql
    assert params == {'member_id': 7}


@pytest.mark.parametrize('rowcount', [0, 1])
def test_read_is_owner_scoped_and_idempotent(rowcount):
    cursor = Mock(rowcount=rowcount)
    assert repo.mark_read(cursor, 7, 42) is bool(rowcount)
    sql, params = cursor.execute.call_args.args
    assert repo._VISIBLE_FROM in sql
    assert 'target.receiver_member_id = %(member_id)s' in sql
    assert 'COALESCE(target.read_at,' in sql
    assert params == {'member_id': 7, 'notification_id': 42}


def test_read_all_updates_only_visible_unread():
    cursor = Mock(rowcount=2)
    assert repo.mark_all_read(cursor, 7) == 2
    sql, params = cursor.execute.call_args.args
    assert repo._VISIBLE_FROM in sql and 'target.read_at IS NULL' in sql
    assert 'target.receiver_member_id = %(member_id)s' in sql
    assert params == {'member_id': 7}
