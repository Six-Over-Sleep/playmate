import asyncio
import os

from uuid import uuid4

import pytest

from app.core.coding_battle_redis import open_battle_redis

from app.services.coding_battle_presence import (
    BattlePresence,
    HEARTBEAT_SECONDS,
    LEASE_SECONDS,
    RECONNECT_GRACE_SECONDS,
    RETENTION_SECONDS,
)


TEST_URL = "redis://127.0.0.1:56379/0"


def run_scenario(scenario):
    if os.getenv("PLAYMATE_BATTLE_REDIS_TEST") != "1":
        pytest.skip(
            "Local Redis integration test disabled"
        )

    async def run():
        async with open_battle_redis(TEST_URL) as client:

            presence = BattlePresence(
                client,
                prefix=(
                    "playmate:battle:presence:test:"
                    + uuid4().hex
                ),
            )

            try:
                await scenario(presence)
            finally:
                await client.delete(
                    presence.key(1),
                    presence.key(2),
                )

    asyncio.run(run())


async def redis_now(presence):
    seconds, microseconds = (
        await presence.client.time()
    )

    return seconds * 1000 + microseconds // 1000


def test_presence_configuration():
    assert HEARTBEAT_SECONDS < LEASE_SECONDS

    assert RECONNECT_GRACE_SECONDS == 60

    assert RETENTION_SECONDS > (
        LEASE_SECONDS + RECONNECT_GRACE_SECONDS
    )


def test_unknown_member():
    async def scenario(presence):
        assert await presence.status(1) == {
            "state": "unknown"
        }

    run_scenario(scenario)


def test_connect_and_retention():
    async def scenario(presence):
        connection_id = await presence.connect(1)

        assert connection_id

        assert await presence.status(1) == {
            "state": "connected"
        }

        ttl = await presence.client.ttl(
            presence.key(1)
        )

        assert RETENTION_SECONDS - 2 <= ttl
        assert ttl <= RETENTION_SECONDS

    run_scenario(scenario)


def test_heartbeat_refreshes_lease():
    async def scenario(presence):
        token = await presence.connect(1)

        before = await redis_now(presence)

        await presence.client.hset(
            presence.key(1),
            "lease_until",
            before + 10000,
        )

        assert await presence.heartbeat(1, token)

        refreshed = int(
            await presence.client.hget(
                presence.key(1),
                "lease_until",
            )
        )

        assert refreshed >= (
            before + LEASE_SECONDS * 1000
        )

    run_scenario(scenario)


def test_explicit_disconnect_starts_grace():
    async def scenario(presence):
        token = await presence.connect(1)

        assert await presence.disconnect(1, token)

        status = await presence.status(1)

        assert status["state"] == "reconnecting"

        assert 0 < status["remaining_ms"] <= 60000

        assert (
            status["grace_until_ms"]
            - status["disconnected_at_ms"]
        ) == 60000

    run_scenario(scenario)


def test_reconnect_replaces_old_connection():
    async def scenario(presence):
        old = await presence.connect(1)

        await presence.disconnect(1, old)

        current = await presence.connect(1)

        assert old != current

        assert not await presence.heartbeat(
            1, old
        )

        assert not await presence.disconnect(
            1, old
        )

        assert await presence.heartbeat(
            1, current
        )

        assert (
            await presence.status(1)
        )["state"] == "connected"

    run_scenario(scenario)


def test_concurrent_connections_single_owner():
    async def scenario(presence):
        tokens = await asyncio.gather(
            *[
                presence.connect(1)
                for _ in range(10)
            ]
        )

        assert len(set(tokens)) == 10

        valid = await asyncio.gather(
            *[
                presence.heartbeat(1, token)
                for token in tokens
            ]
        )

        assert sum(valid) == 1

        current = tokens[valid.index(True)]

        for token in tokens:
            if token != current:
                assert not await presence.disconnect(
                    1, token
                )

        assert await presence.heartbeat(
            1, current
        )

    run_scenario(scenario)


def test_heartbeat_expiration():
    async def scenario(presence):
        token = await presence.connect(1)

        deadline = (
            await redis_now(presence)
        ) - 1000

        await presence.client.hset(
            presence.key(1),
            "lease_until",
            deadline,
        )

        status = await presence.status(1)

        assert status["state"] == "reconnecting"

        assert not await presence.heartbeat(
            1, token
        )

        assert status["disconnected_at_ms"] == deadline

    run_scenario(scenario)


def test_grace_period_expiration():
    async def scenario(presence):
        await presence.connect(1)

        deadline = (
            await redis_now(presence)
        ) - 61000

        await presence.client.hset(
            presence.key(1),
            "lease_until",
            deadline,
        )

        status = await presence.status(1)

        assert status["state"] == "expired"
        assert status["remaining_ms"] == 0

    run_scenario(scenario)


def test_late_disconnect_cannot_extend_grace():
    async def scenario(presence):
        token = await presence.connect(1)

        deadline = (
            await redis_now(presence)
        ) - 20000

        await presence.client.hset(
            presence.key(1),
            "lease_until",
            deadline,
        )

        assert await presence.disconnect(1, token)

        status = await presence.status(1)

        assert status["disconnected_at_ms"] == deadline

        assert (
            status["grace_until_ms"]
            == deadline + 60000
        )

        assert not await presence.disconnect(
            1, token
        )

    run_scenario(scenario)


def test_two_member_atomic_snapshot():
    async def scenario(presence):
        await presence.connect(1)
        token = await presence.connect(2)

        await presence.disconnect(2, token)

        result = await presence.snapshot([1, 2])

        assert result[1]["state"] == "connected"
        assert result[2]["state"] == "reconnecting"

        for status in result.values():
            assert "connection_id" not in status

    run_scenario(scenario)


def test_missing_record_is_not_expired():
    async def scenario(presence):
        token = await presence.connect(1)

        await presence.client.delete(
            presence.key(1)
        )

        assert await presence.status(1) == {
            "state": "unknown"
        }

        assert not await presence.heartbeat(
            1, token
        )

        assert not await presence.disconnect(
            1, token
        )

    run_scenario(scenario)


def test_invalid_member():
    presence = BattlePresence(None)

    for invalid in (
        0,
        -1,
        True,
        "1",
        None,
        2**63,
    ):
        with pytest.raises(ValueError):
            presence.key(invalid)


def test_invalid_connection_id():
    with pytest.raises(ValueError):
        BattlePresence.validate_connection_id(
            "invalid"
        )


def test_invalid_snapshot():
    async def scenario():
        presence = BattlePresence(None)

        for invalid in (
            [],
            [1, 1],
            [1, 2, 3],
        ):
            with pytest.raises(ValueError):
                await presence.snapshot(invalid)

    asyncio.run(scenario())


def test_ownership_states():
    async def scenario(presence):
        first = await presence.connect(1)

        assert await presence.ownership(
            1, first
        ) == "owned"

        second = await presence.connect(1)

        assert await presence.ownership(
            1, first
        ) == "superseded"

        assert await presence.ownership(
            1, second
        ) == "owned"

        await presence.disconnect(1, second)

        assert await presence.ownership(
            1, second
        ) == "lost"

    run_scenario(scenario)


def test_ownership_does_not_renew_lease():
    async def scenario(presence):
        token = await presence.connect(1)

        key = presence.key(1)

        before = await presence.client.hget(
            key, "lease_until"
        )

        assert await presence.ownership(
            1, token
        ) == "owned"

        after = await presence.client.hget(
            key, "lease_until"
        )

        assert before == after

    run_scenario(scenario)


def test_ownership_after_redis_record_loss():
    async def scenario(presence):
        token = await presence.connect(1)

        await presence.client.delete(
            presence.key(1)
        )

        assert await presence.ownership(
            1, token
        ) == "lost"

    run_scenario(scenario)



def test_confirmed_disconnect_is_recorded():
    async def scenario(presence):
        token = await presence.connect(1)

        assert await presence.disconnect(
            1, token, confirmed=True
        )

        state = await presence.status(1)

        assert state["confirmed_disconnect"] is True

        current = await presence.connect(1)

        await presence.disconnect(1, current)

        state = await presence.status(1)

        assert state["confirmed_disconnect"] is False

    run_scenario(scenario)


def test_expired_lease_cannot_become_confirmed():
    async def scenario(presence):
        token = await presence.connect(1)

        now = await redis_now(presence)

        await presence.client.hset(
            presence.key(1),
            "lease_until",
            now - 65000,
        )

        assert await presence.disconnect(
            1, token, confirmed=True
        )

        state = await presence.status(1)

        assert state["state"] == "expired"
        assert state["confirmed_disconnect"] is False

    run_scenario(scenario)


def test_lease_expiry_without_close_is_uncertain():
    async def scenario(presence):
        await presence.connect(1)

        now = await redis_now(presence)

        await presence.client.hset(
            presence.key(1),
            "lease_until",
            now - 65000,
        )

        state = await presence.status(1)

        assert state["state"] == "expired"
        assert state["confirmed_disconnect"] is False

    run_scenario(scenario)
