import asyncio
from unittest.mock import Mock

from app.core import game_overview_live as live


def test_dirty_is_scoped_to_the_exact_cursor_and_nested_transaction():
    outer, inner = object(), object()
    with live.capture(outer) as a:
        live.mark_changed(inner)
        assert not a.changed
        with live.capture(inner) as b:
            live.mark_changed(inner)
            assert b.changed and not a.changed
        live.mark_changed(outer)
        assert a.changed
    live.mark_changed(outer)  # no active transaction


def test_publish_uses_one_signal_and_is_best_effort(monkeypatch):
    monkeypatch.setenv('PLAYMATE_GAME_OVERVIEW_LIVE_ENABLED', '1')
    monkeypatch.setenv('PLAYMATE_BATTLE_REDIS_URL', 'redis://localhost:6379/0')
    monkeypatch.delenv('PLAYMATE_GAME_OVERVIEW_REDIS_URL', raising=False)
    client = Mock()
    monkeypatch.setattr(live, '_publisher', lambda url: client)
    live.publish_change()
    client.publish.assert_called_once_with(live.CHANNEL, 'changed')
    client.publish.side_effect = RuntimeError('secret')
    live.publish_change()  # a Redis outage does not fail a committed result
    monkeypatch.setenv('PLAYMATE_GAME_OVERVIEW_LIVE_ENABLED', '0')
    live.publish_change()
    assert client.publish.call_count == 2


def test_hub_shares_listener_coalesces_events_and_limits_members(monkeypatch):
    async def run():
        hub = live.Hub()
        monkeypatch.setattr(hub, 'listen', lambda: asyncio.sleep(60))
        first = hub.add(1)
        task = hub.task
        second = hub.add(2)
        assert hub.task is task
        third, fourth = hub.add(1), hub.add(1)
        assert hub.add(1) is None
        hub.broadcast(); hub.broadcast()
        assert first.is_set() and second.is_set()
        for e in (first, second, third, fourth):
            hub.remove(e)
        assert hub.task is None
        await asyncio.gather(task, return_exceptions=True)
    asyncio.run(run())


def test_commit_only_publishes_after_lease_release(monkeypatch):
    import pytest
    pytest.importorskip('psycopg2')
    from app.core import db_connect

    class Cursor:
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            return False

    order = []
    cursor = Cursor()
    connection = Mock()
    connection.cursor.return_value = cursor
    connection.commit.side_effect = lambda: order.append('commit')
    connection.rollback.side_effect = lambda: order.append('rollback')
    lease = Mock(connection=connection)
    lease.release.side_effect = lambda **kw: order.append('release')
    monkeypatch.setattr(db_connect, '_acquire_connection', lambda: lease)
    monkeypatch.setattr(live, 'publish_change', lambda: order.append('publish'))
    with db_connect.db_cursor(commit=True) as cur:
        live.mark_changed(cur)
        live.mark_changed(cur)
    assert order == ['commit', 'release', 'publish']
    order.clear()
    with pytest.raises(ValueError):
        with db_connect.db_cursor(commit=True) as cur:
            live.mark_changed(cur)
            raise ValueError('rollback')
    assert order == ['rollback', 'release']
    order.clear()
    with db_connect.db_cursor(commit=True):
        pass
    assert order == ['commit', 'release']


def test_real_local_redis_pubsub(monkeypatch):
    """Optional: use only an explicitly supplied disposable localhost Redis."""
    import os
    import pytest
    from urllib.parse import urlsplit
    from uuid import uuid4
    url = os.getenv('PLAYMATE_GAME_OVERVIEW_TEST_REDIS_URL', '')
    if not url or urlsplit(url).hostname not in ('localhost', '127.0.0.1', '::1'):
        pytest.skip('disposable localhost Redis URL required')
    pytest.importorskip('redis')
    monkeypatch.setenv('PLAYMATE_GAME_OVERVIEW_REDIS_URL', url)
    monkeypatch.setenv('PLAYMATE_GAME_OVERVIEW_LIVE_ENABLED', '1')
    monkeypatch.setattr(live, 'CHANNEL', f'playmate:battle:game-overview:test:{uuid4()}')

    async def run():
        hub = live.Hub()
        event = hub.add(1)
        task = hub.task
        try:
            await asyncio.wait_for(event.wait(), timeout=5)  # subscribe ACK
            event.clear()
            await asyncio.to_thread(live.publish_change)
            await asyncio.wait_for(event.wait(), timeout=5)
        finally:
            hub.remove(event)
            await asyncio.gather(task, return_exceptions=True)
            live._publisher(url).close()
            live._publisher.cache_clear()
    asyncio.run(run())
