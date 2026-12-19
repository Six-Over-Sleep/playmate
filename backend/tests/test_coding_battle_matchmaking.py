import asyncio
import os
from uuid import uuid4

import pytest

from app.core.coding_battle_redis import (
    BattleRedisNotConfigured,
    create_battle_redis,
    open_battle_redis,
)
from app.services.coding_battle_matchmaking import (
    CodingBattleMatchmaking,
)


TEST_URL = "redis://127.0.0.1:56379/0"


def test_missing_redis_configuration(monkeypatch):
    monkeypatch.delenv(
        "PLAYMATE_BATTLE_REDIS_URL",
        raising=False,
    )

    with pytest.raises(BattleRedisNotConfigured):
        create_battle_redis()


def test_invalid_redis_url():
    with pytest.raises(ValueError):
        create_battle_redis("http://localhost:56379")


def run_scenario(scenario, *, ttl_seconds=120):
    if os.getenv("PLAYMATE_BATTLE_REDIS_TEST") != "1":
        pytest.skip("Local Redis integration test disabled")

    async def run():
        async with open_battle_redis(TEST_URL) as client:
            service = CodingBattleMatchmaking(
                client,
                prefix=f"playmate:battle:test:{uuid4()}",
                ttl_seconds=ttl_seconds,
            )

            try:
                await scenario(service)
            finally:
                await client.delete(*service.keys)

    asyncio.run(run())


def test_join_and_status():
    async def scenario(service):
        assert (await service.status(1))["state"] == "idle"

        ticket = await service.join(1, "easy")

        assert ticket["state"] == "waiting"
        assert ticket["member_id"] == "1"
        assert ticket["difficulty"] == "easy"

        assert await service.status(1) == ticket

    run_scenario(scenario)


def test_invalid_input():
    async def scenario(service):
        with pytest.raises(ValueError):
            await service.join(0, "easy")

        with pytest.raises(ValueError):
            await service.join(True, "easy")

        with pytest.raises(ValueError):
            await service.join(1, "invalid")

        with pytest.raises(ValueError):
            await service.cancel(1, "invalid")

    run_scenario(scenario)


def test_duplicate_join():
    async def scenario(service):
        first = await service.join(1, "easy")
        second = await service.join(1, "easy")

        assert first == second

        conflict = await service.join(1, "hard")

        assert conflict["state"] == "conflict"
        assert conflict["current"] == first

    run_scenario(scenario)


def test_cannot_match_self():
    async def scenario(service):
        await asyncio.gather(
            *[service.join(1, "easy") for _ in range(20)]
        )

        result = await service.reserve(
            "easy",
            str(uuid4()),
        )

        assert result["state"] == "empty"

    run_scenario(scenario)


def test_same_difficulty_only():
    async def scenario(service):
        await service.join(1, "easy")
        await service.join(2, "normal")

        result = await service.reserve(
            "easy",
            str(uuid4()),
        )

        assert result["state"] == "empty"

        await service.join(3, "easy")

        result = await service.reserve(
            "easy",
            str(uuid4()),
        )

        assert result["state"] == "reserved"

        assert [
            p["member_id"] for p in result["players"]
        ] == ["1", "3"]

        assert (await service.status(2))["state"] == "waiting"

    run_scenario(scenario)


def test_fifo_matchmaking():
    async def scenario(service):
        for member in [5, 3, 9, 1]:
            await service.join(member, "hard")

        first = await service.reserve(
            "hard",
            str(uuid4()),
        )

        second = await service.reserve(
            "hard",
            str(uuid4()),
        )

        assert [
            p["member_id"] for p in first["players"]
        ] == ["5", "3"]

        assert [
            p["member_id"] for p in second["players"]
        ] == ["9", "1"]

    run_scenario(scenario)


def test_cancel_ticket_validation():
    async def scenario(service):
        ticket = await service.join(1, "normal")

        result = await service.cancel(
            1,
            str(uuid4()),
        )

        assert result["state"] == "ticket_mismatch"

        result = await service.cancel(
            1,
            ticket["ticket_id"],
        )

        assert result["state"] == "cancelled"
        assert (await service.status(1))["state"] == "idle"

    run_scenario(scenario)


def test_expired_waiting_ticket():
    async def scenario(service):
        original = await service.join(1, "easy")

        await asyncio.sleep(1.1)

        assert (await service.status(1))["state"] == "idle"

        updated = await service.join(1, "hard")

        assert updated["state"] == "waiting"
        assert updated["ticket_id"] != original["ticket_id"]

    run_scenario(scenario, ttl_seconds=1)


def test_reservation_is_idempotent():
    async def scenario(service):
        await service.join(1, "easy")
        await service.join(2, "easy")

        reservation_id = str(uuid4())

        first = await service.reserve(
            "easy",
            reservation_id,
        )

        retry = await service.reserve(
            "easy",
            reservation_id,
        )

        assert first == retry

    run_scenario(scenario)


def test_reserved_member_cannot_rejoin():
    async def scenario(service):
        ticket = await service.join(1, "easy")
        await service.join(2, "easy")

        await service.reserve(
            "easy",
            str(uuid4()),
        )

        current = await service.join(1, "easy")

        assert current["state"] == "reserved"

        conflict = await service.join(1, "normal")

        assert conflict["state"] == "conflict"

        cancel = await service.cancel(
            1,
            ticket["ticket_id"],
        )

        assert cancel["state"] == "reserved"

    run_scenario(scenario)


def test_concurrent_reservations():
    async def scenario(service):
        await asyncio.gather(
            *[
                service.join(member, "easy")
                for member in range(1, 21)
            ]
        )

        results = await asyncio.gather(
            *[
                service.reserve("easy", str(uuid4()))
                for _ in range(12)
            ]
        )

        matched = [
            result
            for result in results
            if result["state"] == "reserved"
        ]

        assert len(matched) == 10

        members = [
            player["member_id"]
            for result in matched
            for player in result["players"]
        ]

        assert len(members) == 20
        assert len(set(members)) == 20

        assert set(members) == {
            str(member)
            for member in range(1, 21)
        }

    run_scenario(scenario)


def test_concurrent_cancel_and_reserve():
    async def scenario(service):
        ticket = await service.join(1, "easy")
        await service.join(2, "easy")

        cancelled, reserved = await asyncio.gather(
            service.cancel(1, ticket["ticket_id"]),
            service.reserve("easy", str(uuid4())),
        )

        if reserved["state"] == "reserved":
            assert cancelled["state"] == "reserved"
            assert (await service.status(1))["state"] == "reserved"
        else:
            assert cancelled["state"] == "cancelled"
            assert reserved["state"] == "empty"
            assert (await service.status(1))["state"] == "idle"
            assert (await service.status(2))["state"] == "waiting"

    run_scenario(scenario)


def test_confirm_reservation():
    async def scenario(service):
        await service.join(1, "easy")
        await service.join(2, "easy")

        identifier = str(uuid4())

        await service.reserve(
            "easy",
            identifier,
        )

        result = await service.confirm(
            identifier,
            500,
        )

        assert result["state"] == "matched"
        assert result["match_id"] == "500"

        for member in (1, 2):
            current = await service.status(member)

            assert current["state"] == "matched"
            assert current["match_id"] == "500"

        retry = await service.confirm(
            identifier,
            500,
        )

        assert retry == result

        conflict = await service.confirm(
            identifier,
            501,
        )

        assert conflict["state"] == "conflict"

    run_scenario(scenario)


def test_release_reservation():
    async def scenario(service):
        await service.join(1, "normal")
        await service.join(2, "normal")

        identifier = str(uuid4())

        await service.reserve(
            "normal",
            identifier,
        )

        released = await service.release(identifier)

        assert released["state"] == "released"

        assert (
            await service.status(1)
        )["state"] == "idle"

        assert (
            await service.status(2)
        )["state"] == "idle"

        assert await service.release(identifier) == released

        assert (
            await service.join(1, "hard")
        )["state"] == "waiting"

    run_scenario(scenario)


def test_confirmed_reservation_cannot_release():
    async def scenario(service):
        await service.join(1, "easy")
        await service.join(2, "easy")

        identifier = str(uuid4())

        await service.reserve(
            "easy",
            identifier,
        )

        await service.confirm(
            identifier,
            500,
        )

        result = await service.release(identifier)

        assert result["state"] == "conflict"

        assert (
            await service.status(1)
        )["state"] == "matched"

    run_scenario(scenario)


def test_unknown_reservation():
    async def scenario(service):
        identifier = str(uuid4())

        confirmed = await service.confirm(
            identifier,
            500,
        )

        released = await service.release(identifier)

        assert confirmed["state"] == "not_found"
        assert released["state"] == "not_found"

    run_scenario(scenario)


def test_get_reservation_and_clear_match():
    async def scenario(service):
        await service.join(1, "easy")
        await service.join(2, "easy")

        identifier = str(uuid4())

        reserved = await service.reserve(
            "easy",
            identifier,
        )

        assert await service.get_reservation(
            identifier
        ) == reserved

        await service.confirm(identifier, 500)

        invalid = await service.clear_match(
            1,
            501,
        )

        assert invalid["state"] == "conflict"

        cleared = await service.clear_match(
            1,
            500,
        )

        assert cleared["state"] == "idle"

        assert (
            await service.status(2)
        )["state"] == "matched"

        assert (
            await service.join(1, "normal")
        )["state"] == "waiting"

    run_scenario(scenario)


def test_pubsub_member_isolation():
    async def scenario(service):
        async with service.client.pubsub() as pubsub:
            await pubsub.subscribe(
                service.event_channel(1)
            )

            acknowledgement = await pubsub.get_message(
                timeout=2.0
            )

            assert acknowledgement["type"] == "subscribe"

            # 다른 사용자의 이벤트는 수신하지 않는다.
            await service.join(2, "easy")

            event = await pubsub.get_message(
                ignore_subscribe_messages=True,
                timeout=0.2,
            )

            assert event is None

            await service.join(1, "easy")

            event = await pubsub.get_message(
                ignore_subscribe_messages=True,
                timeout=2.0,
            )

            assert event is not None
            assert event["data"] == "changed"

            assert event["channel"] == (
                service.event_channel(1)
            )

    run_scenario(scenario)


def test_missing_reservation_clears_orphan_members():
    async def scenario(service):
        await service.join(1, "easy")
        await service.join(2, "easy")

        identifier = str(uuid4())

        await service.reserve("easy", identifier)

        await service.client.hdel(
            service.keys[3],
            identifier,
        )

        assert (await service.status(1))["state"] == "idle"
        assert (await service.status(2))["state"] == "idle"

        ticket = await service.join(1, "hard")
        assert ticket["state"] == "waiting"

    run_scenario(scenario)


def test_retire_reservation_preserves_new_ticket():
    async def scenario(service):
        await service.join(1, "easy")
        await service.join(2, "easy")

        identifier = str(uuid4())

        await service.reserve("easy", identifier)
        await service.confirm(identifier, 500)

        await service.clear_match(1, 500)

        new_ticket = await service.join(1, "hard")

        result = await service.retire_reservation(
            identifier
        )

        assert result["state"] == "retired"

        assert await service.status(1) == new_ticket

        assert (
            await service.status(2)
        )["state"] == "idle"

        assert await service.get_reservation(
            identifier
        ) is None

    run_scenario(scenario)


def test_retire_reservation_is_idempotent():
    async def scenario(service):
        await service.join(1, "normal")
        await service.join(2, "normal")

        identifier = str(uuid4())

        await service.reserve("normal", identifier)

        assert (
            await service.retire_reservation(identifier)
        )["state"] == "retired"

        assert (
            await service.retire_reservation(identifier)
        )["state"] == "not_found"

        for member in (1, 2):
            assert (
                await service.status(member)
            )["state"] == "idle"

    run_scenario(scenario)


def test_scan_reservations():
    async def scenario(service):
        await service.join(1, "easy")
        await service.join(2, "easy")

        identifier = str(uuid4())

        await service.reserve("easy", identifier)

        cursor, identifiers = (
            await service.scan_reservations()
        )

        assert type(cursor) is int
        assert identifier in identifiers

    run_scenario(scenario)
