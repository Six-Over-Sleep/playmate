import os
from contextlib import asynccontextmanager

from redis.asyncio import Redis


class BattleRedisNotConfigured(RuntimeError):
    pass


def create_battle_redis(url: str | None = None) -> Redis:
    redis_url = url or os.getenv("PLAYMATE_BATTLE_REDIS_URL")

    if not redis_url:
        raise BattleRedisNotConfigured(
            "PLAYMATE_BATTLE_REDIS_URL is not configured"
        )

    if not redis_url.startswith(("redis://", "rediss://")):
        raise ValueError("Invalid Redis URL scheme")

    return Redis.from_url(
        redis_url,
        decode_responses=True,
        socket_connect_timeout=3,
        socket_timeout=3,
        health_check_interval=30,
        max_connections=30,
    )


@asynccontextmanager
async def open_battle_redis(url: str | None = None):
    client = create_battle_redis(url)

    try:
        await client.ping()
        yield client
    finally:
        await client.aclose()
