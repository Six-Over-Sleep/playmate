"""Best-effort GameZone invalidation. PostgreSQL remains the source of truth.

No IDs, scores, session data or answers are sent over Redis. Only a refresh
signal is published, after the owning transaction commits and releases its lease.
"""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache

logger = logging.getLogger(__name__)
# Compatible with the existing battle ACL; separate from matchmaking channels.
CHANNEL = 'playmate:battle:game-overview:v1:changed'
MAX_CLIENTS = 100  # per ASGI worker
MAX_PER_MEMBER = 3


def redis_url():
    return os.getenv('PLAYMATE_GAME_OVERVIEW_REDIS_URL') or os.getenv('PLAYMATE_BATTLE_REDIS_URL')


def enabled():
    return os.getenv('PLAYMATE_GAME_OVERVIEW_LIVE_ENABLED') == '1' and bool(redis_url())


@dataclass
class Change:
    cursor: object
    changed: bool = False


_current: ContextVar[Change | None] = ContextVar('game_overview_change', default=None)


@contextmanager
def capture(cursor):
    change = Change(cursor)
    token = _current.set(change)
    try:
        yield change
    finally:
        _current.reset(token)


def mark_changed(cursor):
    change = _current.get()
    if change is not None and change.cursor is cursor:
        change.changed = True


@lru_cache(maxsize=1)
def _publisher(url):
    from redis import Redis
    from redis.backoff import NoBackoff
    from redis.retry import Retry
    return Redis.from_url(url, socket_connect_timeout=0.4, socket_timeout=0.4,
                          retry=Retry(NoBackoff(), 0), max_connections=4)


def publish_change():
    """A Redis failure must not turn an already committed game into an HTTP failure."""
    if not enabled():
        return
    try:
        _publisher(redis_url()).publish(CHANNEL, 'changed')
    except Exception as exc:
        logger.warning('Game overview Redis publish failed (%s)', type(exc).__name__)


class Hub:
    """One Redis subscriber per active ASGI worker, not per browser.

    Events are coalesced in one-slot asyncio Events. All DB reads are performed
    through the existing authenticated APIs; no private data is broadcast.
    """
    def __init__(self):
        self.clients = {}
        self.task = None

    def add(self, member_id):
        if len(self.clients) >= MAX_CLIENTS or sum(m == member_id for m in self.clients.values()) >= MAX_PER_MEMBER:
            return None
        event = asyncio.Event()
        self.clients[event] = member_id
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.listen())
        return event

    def remove(self, event):
        self.clients.pop(event, None)
        if not self.clients and self.task is not None:
            self.task.cancel()
            self.task = None

    def broadcast(self):
        for event in self.clients:
            event.set()

    async def listen(self):
        from redis.asyncio import Redis
        from redis.backoff import NoBackoff
        from redis.retry import Retry
        delay = 1
        while self.clients:
            client = None
            try:
                client = Redis.from_url(redis_url(), decode_responses=True,
                                        socket_connect_timeout=2, socket_timeout=3,
                                        retry=Retry(NoBackoff(), 0), max_connections=1)
                async with client.pubsub() as sub:
                    await sub.subscribe(CHANNEL)
                    while self.clients:
                        message = await sub.get_message(ignore_subscribe_messages=False, timeout=1)
                        if message and message['type'] in ('subscribe', 'message'):
                            # Subscription ACK also refreshes after any missed events.
                            self.broadcast()
                            delay = 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning('Game overview Redis subscription failed (%s)', type(exc).__name__)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)
            finally:
                if client is not None:
                    try:
                        await client.aclose()
                    except Exception as exc:
                        logger.warning('Game overview Redis close failed (%s)', type(exc).__name__)


# ASGI application uses one asyncio loop per worker; create lazily on first request.
def get_hub(app):
    hub = getattr(app.state, 'game_overview_live_hub', None)
    if hub is None:
        hub = Hub()
        app.state.game_overview_live_hub = hub
    return hub
