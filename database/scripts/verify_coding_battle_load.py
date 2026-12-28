import asyncio
import math
import time

from collections import Counter
from statistics import mean

import httpx

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

import verify_coding_battle_e2e as e2e


LEVELS = (2, 10, 20, 50)
WS_LIMIT = 12


def prepare_load_members(harness):
    # 기존 검증된 문제 공개 로직을 재사용한다.
    e2e.prepare_members(harness)

    with harness.test_cursor() as cursor:
        cursor.execute("""
            SELECT
                m.member_id,
                m.discord_id,
                m.session_version
            FROM public.members m
            JOIN public.member_enrollments e
                ON e.member_id = m.member_id
            WHERE m.member_status = 'ACTIVE'
              AND e.enrollment_status = 'ACTIVE'
              AND NOT EXISTS (
                  SELECT 1
                  FROM public.game_match_players p
                  JOIN public.game_matches gm
                    ON gm.match_id = p.match_id
                  JOIN public.games g
                    ON g.game_id = gm.game_id
                  WHERE p.member_id = m.member_id
                    AND g.slug = 'code-challenge'
                    AND gm.status IN ('WAITING', 'RUNNING')
              )
            GROUP BY
                m.member_id,
                m.discord_id,
                m.session_version
            HAVING COUNT(*) = 1
            ORDER BY m.member_id
            LIMIT 50
        """)

        members = cursor.fetchall()

    if len(members) < 2:
        raise RuntimeError(
            "At least two eligible members required"
        )

    print(f"ELIGIBLE TEST MEMBERS: {len(members)}")

    return members


def member_headers(member):
    return {
        "Origin": e2e.ORIGIN,
        "Cookie": (
            "playmate_session="
            + e2e.make_cookie(member)
        ),
    }


def percentile(values, percent):
    ordered = sorted(values)

    index = max(
        0,
        math.ceil(len(ordered) * percent) - 1,
    )

    return ordered[index]


async def measure_http(client, members, count):
    async def send(index):
        member = members[index % len(members)]

        started = time.perf_counter()

        try:
            response = await client.get(
                e2e.API + "/queue",
                headers=member_headers(member),
            )

            status = response.status_code

        except httpx.RequestError:
            status = "NETWORK_ERROR"

        elapsed = (
            time.perf_counter() - started
        ) * 1000

        return status, elapsed

    started = time.perf_counter()

    results = await asyncio.gather(
        *(send(index) for index in range(count))
    )

    duration = time.perf_counter() - started

    statuses = Counter(
        status for status, _ in results
    )

    latencies = [
        latency for _, latency in results
    ]

    print(f"HTTP CLIENTS: {count}")
    print(f"HTTP STATUS: {dict(statuses)}")
    print(f"AVG: {mean(latencies):.2f} ms")
    print(f"P95: {percentile(latencies, 0.95):.2f} ms")
    print(f"MAX: {max(latencies):.2f} ms")
    print(f"RPS: {count / max(duration, 0.001):.2f}")

    unexpected = set(statuses) - {200, 429, 503}

    assert not unexpected, (
        f"Unexpected HTTP failures: {unexpected}"
    )

    if count <= 10:
        assert statuses[200] == count, (
            "Normal load failed"
        )

    assert statuses[200] > 0, (
        "Service unavailable under load"
    )


async def open_socket(ws_url, member, opened):
    try:
        ws = await connect(
            ws_url,
            origin=e2e.ORIGIN,
            additional_headers={
                "Cookie": (
                    "playmate_session="
                    + e2e.make_cookie(member)
                )
            },
            open_timeout=10,
            close_timeout=3,
        )

    except InvalidStatus as exc:
        return exc.response.status_code

    opened.append((ws, member))

    await e2e.wait_event(
        ws,
        "queue.snapshot",
    )

    return 101


async def verify_match_pairs(client, opened):
    pairable = [
        member for _, member in opened
    ]

    # Holes are excluded rather than creating duplicate users.
    pairable = pairable[:len(pairable) // 2 * 2]

    if len(pairable) < 2:
        print("MATCH PAIR TEST SKIPPED")
        return

    async def send(member, method, path, **kwargs):
        response = await client.request(
            method,
            e2e.API + path,
            headers=member_headers(member),
            **kwargs,
        )

        assert response.status_code == 200, (
            f"{method} {path}: "
            f"HTTP {response.status_code}"
        )

        return response.json()

    await asyncio.gather(*(
        send(
            member,
            "POST",
            "/queue",
            json={"difficulty": "easy"},
        )
        for member in pairable
    ))

    states = []

    for _ in range(10):
        states = await asyncio.gather(*(
            send(member, "GET", "/queue")
            for member in pairable
        ))

        if all(
            item["state"] == "matched"
            for item in states
        ):
            break

        waiting = [
            member
            for member, item in zip(pairable, states)
            if item["state"] == "waiting"
        ]

        if waiting:
            await asyncio.gather(*(
                send(member, "POST", "/queue/reconcile")
                for member in waiting
            ))

        await asyncio.sleep(0.5)

    assert all(
        item["state"] == "matched"
        for item in states
    ), "Matchmaking did not finish"

    matches = Counter(
        item["match_id"]
        for item in states
    )

    assert len(matches) == len(pairable) // 2

    assert all(
        total == 2 for total in matches.values()
    ), "Duplicate or incomplete match"

    print(f"UNIQUE MATCHED PLAYERS: {len(pairable)}")
    print(f"CONCURRENT MATCHES: {len(matches)}")
    print("PASS: NO DUPLICATE MATCHES")

    hosts = {}

    for member, item in zip(pairable, states):
        hosts.setdefault(
            item["match_id"],
            member,
        )

    await asyncio.gather(*(
        send(
            member,
            "POST",
            f"/matches/{match_id}/cancel",
        )
        for match_id, member in hosts.items()
    ))

    print("PASS: WAITING MATCHES CANCELLED")


async def wait_slots_released():
    from backend.app.main import app

    async with asyncio.timeout(15):
        while (
            app.state.battle_ws_slots._value
            != WS_LIMIT
        ):
            await asyncio.sleep(0.1)


async def verify_level(client, members, ws_url, count):
    opened = []

    try:
        # Distinct sessions occupy the WebSocket slots.
        distinct_count = min(
            count,
            WS_LIMIT,
            len(members),
        )

        statuses = await asyncio.gather(
            *(
                open_socket(ws_url, member, opened)
                for member in members[:distinct_count]
            ),
            return_exceptions=True,
        )

        errors = [
            item for item in statuses
            if isinstance(item, BaseException)
        ]

        if errors:
            raise errors[0]

        assert statuses.count(101) == distinct_count

        print(f"WS DISTINCT ADMITTED: {len(opened)}")

        # Keep the accepted sockets open during overload.
        if count > WS_LIMIT and len(opened) == WS_LIMIT:
            extra = count - WS_LIMIT

            rejected = await asyncio.gather(
                *(
                    open_socket(
                        ws_url,
                        members[
                            (WS_LIMIT + i) % len(members)
                        ],
                        opened,
                    )
                    for i in range(extra)
                ),
                return_exceptions=True,
            )

            errors = [
                item for item in rejected
                if isinstance(item, BaseException)
            ]

            if errors:
                raise errors[0]

            print(
                f"WS EXCESS HANDSHAKES: {extra}"
            )

            print(
                f"WS EXCESS STATUS: "
                f"{dict(Counter(rejected))}"
            )

            assert all(
                status == 403 for status in rejected
            ), "Unexpected admission result"

            assert len(opened) == WS_LIMIT

            print("PASS: WEBSOCKET LIMIT ENFORCED")

        elif count > len(members):
            print(
                "WS CAPACITY TEST PARTIAL: "
                "insufficient distinct members"
            )

        # HTTP burst while WebSocket sessions remain connected.
        await measure_http(
            client,
            members,
            count,
        )

        await verify_match_pairs(
            client,
            opened,
        )

    finally:
        await asyncio.gather(
            *(
                ws.close(code=1000)
                for ws, _ in opened
            ),
            return_exceptions=True,
        )

        await wait_slots_released()

        print("PASS: WEBSOCKET SLOTS RELEASED")


async def run_load(harness, members, http_url, ws_url):
    async with httpx.AsyncClient(
        base_url=http_url,
        timeout=15,
        trust_env=False,
        limits=httpx.Limits(
            max_connections=50,
            max_keepalive_connections=50,
        ),
    ) as client:

        for count in LEVELS:
            print()
            print("=" * 50)
            print(f"LOAD LEVEL: {count}")
            print(
                f"AVAILABLE DISTINCT MEMBERS: "
                f"{len(members)}"
            )

            await verify_level(
                client,
                members,
                ws_url,
                count,
            )

            print(f"PASS: LOAD LEVEL {count}")

        await measure_http(
            client,
            members,
            2,
        )

        print("PASS: POST-LOAD SERVICE RECOVERY")

    with harness.test_cursor() as cursor:
        cursor.execute("""
            SELECT COUNT(*) AS total
            FROM public.game_matches gm
            JOIN public.games g
              ON g.game_id = gm.game_id
            WHERE g.slug = 'code-challenge'
              AND gm.game_mode = 'DUEL'
              AND gm.status IN ('WAITING', 'RUNNING')
        """)

        assert cursor.fetchone()["total"] == 0

    print("PASS: NO ACTIVE TEST MATCHES REMAIN")


if __name__ == "__main__":
    e2e.main(
        prepare=prepare_load_members,
        scenario=run_load,
        success_label="CODING BATTLE LOAD TEST: PASS",
    )
