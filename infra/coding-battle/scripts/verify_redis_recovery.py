import asyncio
import re
import subprocess
import sys
import time

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from redis.exceptions import RedisError


ROOT = Path(__file__).resolve().parents[3]

sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app.core.coding_battle_redis import create_battle_redis

from app.services import (
    coding_battle_presence as presence_module,
    coding_battle_disconnect_policy as policy,
)

from app.services.coding_battle_matchmaking import (
    CodingBattleMatchmaking,
)


CONTAINER = "playmate-redis-recovery-" + uuid4().hex[:8]


def docker(*args):
    result = subprocess.run(
        ["docker", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )

    return result.stdout.strip()


async def wait_ready(client):
    for _ in range(30):
        try:
            if await asyncio.wait_for(
                client.ping(), timeout=2
            ):
                return

        except (RedisError, TimeoutError):
            await asyncio.sleep(0.5)

    raise RuntimeError("Redis readiness timeout")


async def redis_now(client):
    seconds, micros = await client.time()

    return datetime.fromtimestamp(
        seconds + micros / 1_000_000,
        tz=timezone.utc,
    )


async def verify(url):
    client = create_battle_redis(url)

    prefix = "playmate:battle:recovery-test:" + uuid4().hex

    presence = presence_module.BattlePresence(
        client,
        prefix=prefix + ":presence",
    )

    matchmaking = CodingBattleMatchmaking(
        client,
        prefix=prefix + ":queue",
    )

    try:
        await wait_ready(client)

        print("PASS: ISOLATED REDIS CONNECTION")

        with (
            patch.object(
                presence_module, "LEASE_SECONDS", 2
            ),
            patch.object(
                presence_module,
                "RECONNECT_GRACE_SECONDS", 2
            ),
            patch.object(
                policy, "RECONNECT_GRACE_SECONDS", 2
            ),
        ):
            started_at = (
                await redis_now(client)
                - timedelta(seconds=10)
            )

            deadline_at = (
                started_at + timedelta(seconds=180)
            )

            async def decide():
                snapshot = await presence.snapshot([1, 2])

                return policy.decide_disconnect(
                    [1, 2],
                    snapshot,
                    started_at=started_at,
                    deadline_at=deadline_at,
                    now=await redis_now(client),
                )

            # 1. 두 사용자 정상 연결
            await presence.connect(1)
            await presence.connect(2)

            assert await decide() is None

            print("PASS: BOTH PLAYERS CONNECTED")

            # 2. 실제 Redis 프로세스 일시 정지
            docker("pause", CONTAINER)
            paused_at = time.monotonic()

            try:
                try:
                    await asyncio.wait_for(
                        client.ping(),
                        timeout=1.5,
                    )

                except (RedisError, TimeoutError):
                    print("PASS: ACTUAL REDIS OUTAGE DETECTED")

                else:
                    raise AssertionError(
                        "Paused Redis unexpectedly responded"
                    )

                remaining = (
                    4.5 - (time.monotonic() - paused_at)
                )

                await asyncio.sleep(max(0, remaining))

            finally:
                docker("unpause", CONTAINER)

            await wait_ready(client)

            print("PASS: REDIS PROCESS RECOVERED")

            # 3. 기존 Lease가 실제로 만료되었는지 확인
            snapshot = await presence.snapshot([1, 2])

            for member in (1, 2):
                assert snapshot[member]["state"] == "expired"

                assert (
                    snapshot[member]["confirmed_disconnect"]
                    is False
                )

            assert await decide() is None

            print("PASS: BOTH UNCERTAIN EXPIRATIONS SAFE")

            # 4. 상대방만 먼저 재접속하는 상황
            await presence.connect(2)

            assert await decide() is None

            print("PASS: EARLY RECONNECT CANNOT AWARD WIN")

            # 5. 원래 사용자도 재접속
            token = await presence.connect(1)

            assert await presence.heartbeat(1, token)

            assert await decide() is None

            print("PASS: BOTH PLAYERS RECOVERED")

            # 6. 확인된 정상 종료는 기존 이탈 정책 유지
            assert await presence.disconnect(
                1,
                token,
                confirmed=True,
            )

            await asyncio.sleep(2.2)

            await presence.connect(2)

            outcome = await decide()

            assert outcome is not None
            assert outcome.finish_reason == "DISCONNECT"
            assert outcome.winner_member_id == 2

            print("PASS: CONFIRMED DISCONNECT POLICY PRESERVED")

            # 7. Redis 재시작 전 임시 상태 생성
            await presence.connect(1)
            await presence.connect(2)

            ticket = await matchmaking.join(1, "easy")

            assert ticket["state"] == "waiting"

            # 8. 실제 Redis 종료 및 재시작
            docker("stop", "--time", "2", CONTAINER)

            try:
                await asyncio.wait_for(
                    client.ping(),
                    timeout=2,
                )

            except (RedisError, TimeoutError):
                print("PASS: REDIS STOP DETECTED")

            else:
                raise AssertionError(
                    "Stopped Redis unexpectedly responded"
                )

            docker("start", CONTAINER)

            # Docker 재시작 후 실제 할당 포트를 확인한다.
            binding = docker(
                "port", CONTAINER, "6379/tcp"
            )

            match = re.fullmatch(
                r"127\.0\.0\.1:(\d+)",
                binding,
            )

            if not match:
                raise RuntimeError(
                    f"Unsafe restarted Redis binding: {binding}"
                )

            port = int(match.group(1))

            if port in {6379, 6380, 56379}:
                raise RuntimeError("Reserved Redis port")

            restarted_url = (
                f"redis://127.0.0.1:{port}/0"
            )

            print(f"REDIS RESTART BINDING: {binding}")

            print(
                "PORT CHANGED:",
                restarted_url != url,
            )

            # 종료된 Redis의 Connection Pool을 재사용하지 않는다.
            await client.aclose()

            client = create_battle_redis(
                restarted_url
            )

            presence = presence_module.BattlePresence(
                client,
                prefix=prefix + ":presence",
            )

            matchmaking = CodingBattleMatchmaking(
                client,
                prefix=prefix + ":queue",
            )

            try:
                await wait_ready(client)

            except RuntimeError:
                print(
                    docker(
                        "inspect",
                        "--format",
                        "{{.State.Status}} {{.State.ExitCode}}",
                        CONTAINER,
                    )
                )

                print(
                    docker(
                        "logs",
                        "--tail",
                        "30",
                        CONTAINER,
                    )
                )

                raise

            print("PASS: REDIS RESTART SUCCESSFUL")

            # Persistence가 없는 임시 상태는 유실된다.
            snapshot = await presence.snapshot([1, 2])

            assert snapshot[1]["state"] == "unknown"
            assert snapshot[2]["state"] == "unknown"

            assert await decide() is None

            print("PASS: LOST PRESENCE CANNOT DECIDE OUTCOME")

            assert (
                await matchmaking.status(1)
            )["state"] == "idle"

            print("PASS: LOST QUEUE STATE IS SAFE")

            # 9. 재시작 이후 매칭 기능 정상 복구
            await matchmaking.join(1, "easy")
            await matchmaking.join(2, "easy")

            reservation = await matchmaking.reserve(
                "easy",
                str(uuid4()),
            )

            assert reservation["state"] == "reserved"
            assert len(reservation["players"]) == 2

            print("PASS: MATCHMAKING RECOVERS AFTER RESTART")

    finally:
        await client.aclose()


def main():
    created = False

    try:
        docker("image", "inspect", "redis:7.0.15-alpine")

        docker(
            "run",
            "--detach",
            "--name", CONTAINER,
            "--memory", "256m",
            "--publish", "127.0.0.1::6379",
            "redis:7.0.15-alpine",
            "redis-server",
            "--save", "",
            "--appendonly", "no",
            "--maxmemory", "64mb",
            "--maxmemory-policy", "noeviction",
        )

        created = True

        binding = docker(
            "port", CONTAINER, "6379/tcp"
        )

        match = re.fullmatch(
            r"127\.0\.0\.1:(\d+)", binding
        )

        if not match:
            raise RuntimeError("Unsafe test port binding")

        port = int(match.group(1))

        if port in {6379, 6380, 56379}:
            raise RuntimeError("Reserved Redis port")

        asyncio.run(
            verify(f"redis://127.0.0.1:{port}/0")
        )

    finally:
        if created:
            docker("rm", "-f", CONTAINER)

            print("PASS: TEMPORARY REDIS REMOVED")

    print("=" * 55)
    print("REDIS OUTAGE AND RECOVERY VERIFICATION: PASS")
    print("Production resources modified: 0")
    print("=" * 55)


if __name__ == "__main__":
    main()
