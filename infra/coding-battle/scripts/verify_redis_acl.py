import asyncio
import os
import sys

from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from redis.exceptions import (
    AuthenticationError,
    NoPermissionError,
)

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.coding_battle_redis import open_battle_redis
from app.services.coding_battle_matchmaking import (
    CodingBattleMatchmaking,
)
from app.services.coding_battle_presence import (
    BattlePresence,
)
from app.services.coding_battle_rate_limit import (
    BattleRateLimiter,
)


async def expect_denied(operation):
    try:
        await operation()
    except NoPermissionError:
        return

    raise AssertionError("Forbidden operation was allowed")


async def main():
    url = os.environ["PLAYMATE_BATTLE_ACL_TEST_URL"]
    parsed = urlsplit(url)

    # 운영 서버 및 기존 개발 Redis 접근 차단
    if (
        parsed.scheme != "redis"
        or parsed.hostname != "127.0.0.1"
        or parsed.port in (None, 6379, 6380, 56379)
        or parsed.username != "battle"
    ):
        raise RuntimeError(
            "Isolated local Redis required"
        )

    prefix = (
        "playmate:battle:deployment-test:"
        + uuid4().hex
    )

    async with open_battle_redis(url) as client:

        assert await client.ping()

        print("PASS: AUTHENTICATED CONNECTION")

        # Matchmaking
        matchmaking = CodingBattleMatchmaking(
            client,
            prefix=prefix + ":queue",
        )

        await matchmaking.join(1, "easy")
        await matchmaking.join(2, "easy")

        reservation_id = str(uuid4())

        reservation = await matchmaking.reserve(
            "easy",
            reservation_id,
        )

        assert reservation["state"] == "reserved"

        matched = await matchmaking.confirm(
            reservation_id,
            500,
        )

        assert matched["state"] == "matched"

        assert (
            await matchmaking.status(1)
        )["state"] == "matched"

        _, identifiers = (
            await matchmaking.scan_reservations()
        )

        assert reservation_id in identifiers

        print("PASS: MATCHMAKING LUA AND HSCAN")

        # Pub/Sub
        async with client.pubsub() as pubsub:
            await pubsub.subscribe(
                matchmaking.event_channel(1)
            )

            acknowledgement = (
                await pubsub.get_message(timeout=2)
            )

            assert acknowledgement is not None

            await matchmaking.notify_members([1])

            message = await pubsub.get_message(
                ignore_subscribe_messages=True,
                timeout=2,
            )

            assert message is not None
            assert message["data"] == "changed"

        print("PASS: AUTHORIZED PUBSUB")

        # Presence
        presence = BattlePresence(
            client,
            prefix=prefix + ":presence",
        )

        token = await presence.connect(1)

        assert await presence.heartbeat(1, token)

        assert (
            await presence.ownership(1, token)
        ) == "owned"

        assert (
            await presence.status(1)
        )["state"] == "connected"

        assert await presence.disconnect(1, token)

        assert (
            await presence.status(1)
        )["state"] == "reconnecting"

        print("PASS: PRESENCE AND HEARTBEAT")

        # Rate limit
        limiter = BattleRateLimiter(
            client,
            prefix=prefix + ":rate",
        )

        allowed, retry_after = (
            await limiter.consume(1, "submit")
        )

        assert allowed
        assert 1 <= retry_after <= 60

        print("PASS: RATE LIMIT LUA")

        # Unauthorized operations
        await expect_denied(
            lambda: client.get("unrelated:key")
        )

        await expect_denied(
            lambda: client.publish(
                "unrelated:channel",
                "test",
            )
        )

        await expect_denied(
            lambda: client.config_get("maxmemory")
        )

        await expect_denied(
            lambda: client.acl_list()
        )

        print("PASS: EXTERNAL KEY ACCESS BLOCKED")
        print("PASS: EXTERNAL CHANNEL ACCESS BLOCKED")
        print("PASS: CONFIG ACCESS BLOCKED")
        print("PASS: ACL ADMINISTRATION BLOCKED")

        # Reservation retirement
        retired = await matchmaking.retire_reservation(
            reservation_id
        )

        assert retired["state"] == "retired"

        print("PASS: RESERVATION CLEANUP")

    # Verify default user is disabled
    anonymous_url = (
        f"redis://127.0.0.1:{parsed.port}/0"
    )

    try:
        async with open_battle_redis(anonymous_url):
            raise AssertionError(
                "Unauthenticated connection allowed"
            )
    except AuthenticationError:
        pass

    print("PASS: UNAUTHENTICATED ACCESS BLOCKED")
    print("REDIS DEPLOYMENT ACL VERIFICATION: PASS")


if __name__ == "__main__":
    asyncio.run(main())
