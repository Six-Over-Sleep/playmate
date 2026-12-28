import asyncio
import base64
import json
import os
import re
import secrets
import socket
import sys
import subprocess

from contextlib import closing
from pathlib import Path
from uuid import uuid4

import httpx
import uvicorn

from itsdangerous import TimestampSigner
from psycopg2 import sql
from websockets.asyncio.client import connect


ROOT = Path(__file__).resolve().parents[2]

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

TEST_ID = uuid4().hex[:12]
TEST_DB = "playmate_battle_278_test_" + TEST_ID
REDIS_CONTAINER = "playmate-battle-e2e-" + TEST_ID

ORIGIN = "http://localhost:5173"
SECRET = secrets.token_hex(32)
API = "/api/coding-battle"


def docker(*args):
    result = subprocess.run(
        ["docker", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )

    return result.stdout.strip()


def configure_environment(redis_port):
    password = os.environ["PLAYMATE_BATTLE_TEST_PASSWORD"]

    os.environ.update({
        "APP_ENV": "test",
        "DB_HOST": "127.0.0.1",
        "DB_PORT": "55440",
        "DB_USER": "playmate_restore",
        "DB_PASSWORD": password,
        "DB_NAME": TEST_DB,
        "DB_SSLMODE": "disable",
        "DB_POOL_MAX_CONNECTIONS": "2",
        "PLAYMATE_SCHEMA_CHECK": "off",
        "PLAYMATE_BATTLE_ENABLED": "1",
        "PLAYMATE_BATTLE_REDIS_URL": (
            f"redis://127.0.0.1:{redis_port}/0"
        ),
        "SESSION_SECRET_KEY": SECRET,
        "DISCORD_CLIENT_ID": "test",
        "DISCORD_CLIENT_SECRET": "test",
        "DISCORD_REDIRECT_URI": "http://localhost/test",
        "DISCORD_API_URL": "http://127.0.0.1:9",
        "FRONTEND_URL": ORIGIN,
        "FRONTEND_ORIGINS": ORIGIN,
    })


def make_cookie(member):
    session = {
        "member_id": member["member_id"],
        "session_version": member["session_version"],
        "user": {
            "discord_id": member["discord_id"],
        },
    }

    payload = base64.b64encode(
        json.dumps(session).encode("utf-8")
    )

    return TimestampSigner(SECRET).sign(
        payload
    ).decode("utf-8")


def prepare_members(harness):
    with harness.test_cursor(commit=True) as cursor:

        cursor.execute(
            "SELECT current_database() AS name"
        )

        assert cursor.fetchone()["name"] == TEST_DB

        cursor.execute("""
            UPDATE public.games
            SET status = 'PUBLISHED'
            WHERE slug = 'code-challenge'
              AND status = 'DRAFT'
            RETURNING game_id
        """)

        game_id = cursor.fetchone()["game_id"]

        cursor.execute("""
            UPDATE public.game_questions
            SET status = 'PUBLISHED'
            WHERE game_id = %s
              AND status = 'DRAFT'
        """, (game_id,))

        assert cursor.rowcount == 2000

        ids = harness.select_members(cursor)

        cursor.execute("""
            SELECT member_id, discord_id, session_version
            FROM public.members
            WHERE member_id = ANY(%s)
            ORDER BY member_id
        """, (ids,))

        members = cursor.fetchall()

        assert len(members) == 2

        return members


async def request(client, method, path, expected=200, **kwargs):
    response = await client.request(
        method,
        API + path,
        **kwargs,
    )

    assert response.status_code == expected, (
        f"{method} {path}: "
        f"expected={expected}, "
        f"actual={response.status_code}"
    )

    return response.json()


async def wait_event(ws, event_type, match_id=None):
    async with asyncio.timeout(20):
        while True:
            event = json.loads(await ws.recv())

            if event["type"] != event_type:
                continue

            if (
                match_id is not None
                and str(event.get("match_id")) != str(match_id)
            ):
                continue

            return event


async def resume(ws):
    await ws.send(json.dumps({
        "type": "session.resume",
    }))


def load_snapshot(harness, match_id):
    with harness.test_cursor() as cursor:
        cursor.execute("""
            SELECT rules_snapshot
            FROM public.game_matches
            WHERE match_id = %s
        """, (match_id,))

        return cursor.fetchone()["rules_snapshot"]


async def play_match(harness, members, http_url, ws_url):
    first, second = members

    cookies_a = {
        "playmate_session": make_cookie(first),
    }

    cookies_b = {
        "playmate_session": make_cookie(second),
    }

    headers = {"Origin": ORIGIN}

    async with (
        httpx.AsyncClient(
            base_url=http_url,
            headers=headers,
            cookies=cookies_a,
            timeout=10,
        ) as a,

        httpx.AsyncClient(
            base_url=http_url,
            headers=headers,
            cookies=cookies_b,
            timeout=10,
        ) as b,

        httpx.AsyncClient(
            base_url=http_url,
            headers=headers,
            timeout=10,
        ) as anonymous,
    ):
        await request(
            anonymous, "GET", "/queue", expected=401
        )

        print("PASS: ANONYMOUS ACCESS BLOCKED")

        await request(a, "GET", "/queue")
        await request(b, "GET", "/queue")

        print("PASS: TWO AUTHENTICATED SESSIONS")

        async with (
            connect(
                ws_url,
                origin=ORIGIN,
                additional_headers={
                    "Cookie": (
                        "playmate_session="
                        + cookies_a["playmate_session"]
                    ),
                },
                open_timeout=10,
                close_timeout=3,
            ) as ws_a,

            connect(
                ws_url,
                origin=ORIGIN,
                additional_headers={
                    "Cookie": (
                        "playmate_session="
                        + cookies_b["playmate_session"]
                    ),
                },
                open_timeout=10,
                close_timeout=3,
            ) as ws_b,
        ):
            await wait_event(ws_a, "queue.snapshot")
            await wait_event(ws_b, "queue.snapshot")

            print("PASS: TWO REAL WEBSOCKET CONNECTIONS")

            waiting = await request(
                a,
                "POST",
                "/queue",
                json={"difficulty": "easy"},
            )

            assert waiting["state"] == "waiting"

            matched = await request(
                b,
                "POST",
                "/queue",
                json={"difficulty": "easy"},
            )

            assert matched["state"] == "matched"

            match_id = matched["match_id"]

            state_a = await request(
                a, "GET", "/queue"
            )

            assert state_a["match_id"] == match_id

            print("PASS: TWO USERS MATCHED TO SAME GAME")

            await resume(ws_a)
            await resume(ws_b)

            await asyncio.gather(
                wait_event(ws_a, "match.found", match_id),
                wait_event(ws_b, "match.found", match_id),
            )

            print("PASS: MATCH FOUND EVENTS DELIVERED")

            match_path = f"/matches/{match_id}"

            lobby_a = await request(
                a, "GET", match_path
            )

            assert lobby_a["state"] == "waiting"
            assert lobby_a["problem"] is None

            await request(
                a,
                "POST",
                match_path + "/ready",
                expected=409,
                json={"runtime_ready": False},
            )

            print("PASS: UNREADY RUNTIME BLOCKED")

            await request(
                a,
                "POST",
                match_path + "/ready",
                json={"runtime_ready": True},
            )

            ready_b = await request(
                b,
                "POST",
                match_path + "/ready",
                json={"runtime_ready": True},
            )

            assert ready_b["state"] == "countdown"
            assert ready_b["problem"] is None

            print("PASS: BOTH READY AND COUNTDOWN")

            await asyncio.gather(
                wait_event(
                    ws_a, "battle.countdown", match_id
                ),
                wait_event(
                    ws_b, "battle.countdown", match_id
                ),
            )

            started_a, started_b = await asyncio.gather(
                wait_event(
                    ws_a, "battle.started", match_id
                ),
                wait_event(
                    ws_b, "battle.started", match_id
                ),
            )

            problem_a = started_a["payload"]["problem"]
            problem_b = started_b["payload"]["problem"]

            assert problem_a == problem_b
            assert problem_a["difficulty"] == "easy"

            assert "answer_key" not in problem_a
            assert "hidden_tests" not in problem_a
            assert "solution_code" not in problem_a

            print("PASS: SAME PROBLEM AND PRIVATE DATA PROTECTED")

            await request(
                a,
                "GET",
                match_path + "/result",
                expected=409,
            )

            print("PASS: UNFINISHED RESULT BLOCKED")

            # 실제 브라우저 채점 대신 검증용 결과를 생성한다.
            snapshot = load_snapshot(
                harness, int(match_id)
            )

            code = "print(123)"
            request_id = str(uuid4())

            submitted = await request(
                a,
                "POST",
                match_path + "/submissions",
                json={
                    "request_id": request_id,
                    "code": code,
                },
            )

            submission_id = submitted["submission_id"]

            assert submitted["remaining_attempts"] == 2

            repeated = await request(
                a,
                "POST",
                match_path + "/submissions",
                json={
                    "request_id": request_id,
                    "code": code,
                },
            )

            assert (
                repeated["submission_id"] == submission_id
            )

            print("PASS: IDEMPOTENT OFFICIAL SUBMISSION")

            submission_path = (
                match_path
                + f"/submissions/{submission_id}"
            )

            await request(
                b,
                "GET",
                submission_path,
                expected=404,
            )

            print("PASS: OPPONENT SUBMISSION ACCESS BLOCKED")

            report = harness.create_report(
                snapshot,
                "correct",
            ).model_dump(mode="json")

            await request(
                a,
                "POST",
                submission_path + "/report",
                json=report,
            )

            result_a = await request(
                a, "GET", match_path + "/result"
            )

            result_b = await request(
                b, "GET", match_path + "/result"
            )

            assert result_a["outcome"] == "win"
            assert result_b["outcome"] == "loss"

            assert (
                result_a["winner_member_id"]
                == str(first["member_id"])
            )

            assert (
                result_a["winner_member_id"]
                == result_b["winner_member_id"]
            )

            print("PASS: AUTHORITATIVE WIN AND LOSS")

            await asyncio.gather(
                wait_event(
                    ws_a, "battle.finished", match_id
                ),
                wait_event(
                    ws_b, "battle.finished", match_id
                ),
            )

            print("PASS: BOTH FINAL RESULT EVENTS DELIVERED")

            await request(
                a,
                "POST",
                match_path + "/submissions",
                expected=409,
                json={
                    "request_id": str(uuid4()),
                    "code": code,
                },
            )

            print("PASS: FINISHED MATCH BLOCKS NEW SUBMISSIONS")

            with harness.test_cursor() as cursor:
                cursor.execute("""
                    SELECT
                        status,
                        winner_member_id,
                        finish_reason
                    FROM public.game_matches
                    WHERE match_id = %s
                """, (match_id,))

                row = cursor.fetchone()

                assert row["status"] == "FINISHED"
                assert row["finish_reason"] == "ACCEPTED"
                assert (
                    row["winner_member_id"]
                    == first["member_id"]
                )

                cursor.execute("""
                    SELECT COUNT(*) AS total
                    FROM public.game_attempts
                    WHERE match_id = %s
                """, (match_id,))

                assert cursor.fetchone()["total"] == 1

            print("PASS: DATABASE RESULT AND ATTEMPT INTEGRITY")


async def run_server(harness, members, scenario=play_match):
    from backend.app.main import app

    with socket.socket(
        socket.AF_INET, socket.SOCK_STREAM
    ) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)

        port = sock.getsockname()[1]

        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=port,
                log_level="warning",
                access_log=False,
                lifespan="on",
                timeout_graceful_shutdown=10,
            )
        )

        task = asyncio.create_task(
            server.serve(sockets=[sock])
        )

        try:
            async with asyncio.timeout(20):
                while not server.started:
                    if task.done():
                        raise RuntimeError(
                            "FastAPI startup failed"
                        )

                    await asyncio.sleep(0.1)

            print("PASS: REAL FASTAPI SERVER STARTED")

            await scenario(
                harness,
                members,
                f"http://127.0.0.1:{port}",
                f"ws://127.0.0.1:{port}/ws/coding-battle",
            )

        finally:
            server.should_exit = True

            await asyncio.wait_for(
                task,
                timeout=30,
            )

            print("PASS: FASTAPI SERVER STOPPED")


def main(
    *,
    prepare=prepare_members,
    scenario=play_match,
    success_label="TWO PLAYER API AND WEBSOCKET E2E: PASS",
):
    redis_created = False
    db_created = False
    harness = None

    try:
        docker(
            "run",
            "--detach",
            "--name", REDIS_CONTAINER,
            "--memory", "256m",
            "--publish", "127.0.0.1::6379",
            "redis:7.4-alpine",
            "redis-server",
            "--save", "",
            "--appendonly", "no",
            "--maxmemory", "128mb",
            "--maxmemory-policy", "noeviction",
        )

        redis_created = True

        binding = docker(
            "port",
            REDIS_CONTAINER,
            "6379/tcp",
        )

        match = re.fullmatch(
            r"127\.0\.0\.1:(\d+)",
            binding,
        )

        if not match:
            raise RuntimeError("Unsafe Redis binding")

        redis_port = int(match.group(1))

        if redis_port in {6379, 6380, 56379}:
            raise RuntimeError("Reserved Redis port")

        configure_environment(redis_port)

        import verify_coding_battle_submission_concurrency as harness

        harness.TEST_DB = TEST_DB
        harness.verify_source()

        with closing(
            harness.connect("postgres")
        ) as admin:

            admin.autocommit = True

            with admin.cursor() as cursor:
                cursor.execute(
                    sql.SQL(
                        "CREATE DATABASE {} TEMPLATE {}"
                    ).format(
                        sql.Identifier(TEST_DB),
                        sql.Identifier(harness.SOURCE_DB),
                    )
                )

                db_created = True

        print("PASS: ISOLATED E2E DATABASE CREATED")

        members = prepare(harness)

        asyncio.run(
            run_server(harness, members, scenario)
        )

    finally:
        try:
            if db_created:
                with closing(
                    harness.connect("postgres")
                ) as admin:

                    admin.autocommit = True

                    with admin.cursor() as cursor:
                        cursor.execute(
                            sql.SQL(
                                "DROP DATABASE {} WITH (FORCE)"
                            ).format(
                                sql.Identifier(TEST_DB)
                            )
                        )

                print("PASS: TEMPORARY DATABASE REMOVED")

        finally:
            if redis_created:
                docker("rm", "-f", REDIS_CONTAINER)

                print("PASS: TEMPORARY REDIS REMOVED")

        if harness is not None:
            harness.verify_source()

            print("PASS: ORIGINAL 2000 DRAFT PROBLEMS PRESERVED")

    print("=" * 55)
    print(success_label)
    print("Production resources modified: 0")
    print("=" * 55)


if __name__ == "__main__":
    main()
