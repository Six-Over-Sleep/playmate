"""Issue #275: 실제 PostgreSQL 승패 확정 및 경합 검증."""

import time

from contextlib import closing
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from psycopg2 import sql

import verify_coding_battle_submission_concurrency as harness

from app.repositories import (
    coding_battle_submission_repository as submission,
    coding_battle_result_repository as result,
    coding_battle_lobby_repository as lobby,
)


def new_match(members):
    with harness.test_cursor(commit=True) as cursor:

        created = harness.create_reserved_match(
            cursor,
            harness.make_reservation(members, "easy"),
        )

        match_id = int(created["match_id"])

        for member_id in members:
            lobby.mark_ready(
                cursor, match_id, member_id
            )

        cursor.execute(
            """
            SELECT rules_snapshot
            FROM public.game_matches
            WHERE match_id = %s
            """,
            (match_id,),
        )

        snapshot = cursor.fetchone()["rules_snapshot"]

    time.sleep(3.2)

    return match_id, snapshot


def submit(match_id, member_id):
    response, _ = submission.submit_code(
        match_id,
        member_id,
        str(uuid4()),
        "print(123)",
    )

    return response


def report(match_id, member_id, attempt, snapshot, status):
    response, _ = submission.save_judge_report(
        match_id,
        member_id,
        int(attempt["submission_id"]),
        harness.create_report(snapshot, status),
    )

    return response


def read_match(match_id, member_id):
    return lobby.read_lobby(match_id, member_id)


def assert_finished(
    match_id,
    member_id,
    winner,
    reason,
):
    match = read_match(match_id, member_id)

    assert match["state"] == "finished"

    expected = (
        str(winner)
        if winner is not None else None
    )

    assert match["winner_member_id"] == expected
    assert match["finish_reason"] == reason
    assert match["finished_at"] is not None

    return match


def assert_no_pending(match_id):
    with harness.test_cursor() as cursor:

        cursor.execute(
            """
            SELECT COUNT(*) AS total
            FROM public.game_attempts
            WHERE match_id = %s
              AND judge_status IN ('QUEUED', 'RUNNING')
            """,
            (match_id,),
        )

        assert cursor.fetchone()["total"] == 0



def verify_result_details(match_id, members, snapshot):
    from app.repositories import (
        coding_battle_history_repository as history,
    )

    first, second = members

    with patch.object(
        history,
        "db_cursor",
        harness.test_cursor,
    ):
        winner = history.read_result(match_id, first)
        loser = history.read_result(match_id, second)

        assert winner["outcome"] == "win"
        assert loser["outcome"] == "loss"

        assert winner["used_attempts"] == 1
        assert winner["passed_count"] == 7
        assert winner["total_count"] == 7

        assert winner["solve_elapsed_seconds"] is not None

        assert len(winner["submissions"]) == 1
        assert len(loser["submissions"]) == 1

        assert winner["code"] == "print(123)"
        assert winner["opponent_code"] == loser["code"]

        answer = snapshot["problem"]["answer_key"]

        assert winner["solution_code"] == answer["solution_code"]
        assert winner["explanation"] == answer["explanation"]

        def verify_private_fields(value):
            if isinstance(value, dict):
                assert not {
                    "hidden_tests",
                    "answer_key",
                    "rules_snapshot",
                    "stdout",
                    "judge_config",
                }.intersection(value)

                for child in value.values():
                    verify_private_fields(child)

            elif isinstance(value, list):
                for child in value:
                    verify_private_fields(child)

        verify_private_fields(winner)
        verify_private_fields(loser)

        try:
            history.read_result(match_id, 0)
        except lobby.LobbyNotFound:
            pass
        else:
            raise AssertionError(
                "Nonparticipant accessed result"
            )

    print("PASS: WINNER AND LOSER RESULT DETAILS")
    print("PASS: SUBMISSION HISTORY AND CODE REVIEW")
    print("PASS: SOLUTION AND EXPLANATION")
    print("PASS: HIDDEN TEST DATA NOT EXPOSED")
    print("PASS: NONPARTICIPANT RESULT BLOCKED")


def verify_unfinished_result(match_id, member_id):
    from app.repositories import (
        coding_battle_history_repository as history,
    )

    with patch.object(
        history,
        "db_cursor",
        harness.test_cursor,
    ):
        try:
            history.read_result(match_id, member_id)
        except lobby.LobbyConflict:
            print("PASS: UNFINISHED RESULT BLOCKED")
        else:
            raise AssertionError(
                "Unfinished result exposed"
            )


def verify_outcomes(match_id, members, snapshot):
    first, second = members

    # 1. 후순위 정답이 먼저 채점된 경우
    a = submit(match_id, first)
    b = submit(match_id, second)

    assert a["accepted_seq"] == "1"
    assert b["accepted_seq"] == "2"

    report(
        match_id, second, b, snapshot, "correct"
    )

    assert read_match(
        match_id, first
    )["state"] == "playing"

    print("PASS: LATER CORRECT WAITS FOR EARLIER SUBMISSION")

    verify_unfinished_result(match_id, first)

    report(
        match_id, first, a, snapshot, "correct"
    )

    assert_finished(
        match_id, first, first, "ACCEPTED"
    )

    print("PASS: EARLIEST CORRECT SUBMISSION WINS")

    verify_result_details(match_id, members, snapshot)

    # 2. 선순위 오답, 후순위 정답
    match_id, snapshot = new_match(members)

    a = submit(match_id, first)
    b = submit(match_id, second)

    report(
        match_id, second, b, snapshot, "correct"
    )

    report(
        match_id, first, a, snapshot, "wrong"
    )

    assert_finished(
        match_id, first, second, "ACCEPTED"
    )

    print("PASS: EARLIER WRONG ALLOWS LATER CORRECT")

    # 3. 두 참가자가 정답을 동시에 보고
    match_id, snapshot = new_match(members)

    a = submit(match_id, first)
    b = submit(match_id, second)

    responses = harness.concurrent(
        lambda: report(
            match_id, first, a, snapshot, "correct"
        ),
        lambda: report(
            match_id, second, b, snapshot, "correct"
        ),
    )

    assert all(
        item["error"] is None
        for item in responses
    )

    assert_finished(
        match_id, first, first, "ACCEPTED"
    )

    assert_no_pending(match_id)

    print("PASS: CONCURRENT CORRECT REPORTS")

    # 4. 확정된 승리 이후 후순위 채점 취소
    match_id, snapshot = new_match(members)

    a = submit(match_id, first)
    b = submit(match_id, second)

    report(
        match_id, first, a, snapshot, "correct"
    )

    cancelled, _ = submission.read_submission(
        match_id,
        second,
        int(b["submission_id"]),
    )

    assert cancelled["judge_status"] == "CANCELLED"
    assert cancelled["remaining_attempts"] == 3

    late = report(
        match_id, second, b, snapshot, "correct"
    )

    assert late["judge_status"] == "CANCELLED"

    assert_finished(
        match_id, second, first, "ACCEPTED"
    )

    print("PASS: LATER PENDING CANCELLED WITHOUT CHARGE")
    print("PASS: LATE REPORT CANNOT CHANGE WINNER")

    # 5. 양쪽 제출 기회 소진
    match_id, snapshot = new_match(members)

    for index in range(3):

        if index > 0:
            time.sleep(2.1)

        a = submit(match_id, first)
        b = submit(match_id, second)

        report(
            match_id, first, a, snapshot, "wrong"
        )

        report(
            match_id, second, b, snapshot, "wrong"
        )

    assert_finished(
        match_id, first, None, "BOTH_EXHAUSTED"
    )

    assert_no_pending(match_id)

    print("PASS: BOTH EXHAUSTED DRAW")

    # 6. 제출 없이 제한 시간 종료
    match_id, snapshot = new_match(members)

    with harness.test_cursor(commit=True) as cursor:

        cursor.execute(
            """
            UPDATE public.game_matches
            SET deadline_at = clock_timestamp()
            WHERE match_id = %s
            """,
            (match_id,),
        )

    assert_finished(
        match_id, first, None, "TIMEOUT"
    )

    print("PASS: TIMEOUT DRAW")

    # 7. 채점 예약 만료 후 후순위 정답 확정
    match_id, snapshot = new_match(members)

    a = submit(match_id, first)
    b = submit(match_id, second)

    report(
        match_id, second, b, snapshot, "correct"
    )

    # 실제 210초를 기다리지 않고 테스트용 시각을 전달.
    with harness.test_cursor(commit=True) as cursor:

        match = lobby.load_match(
            cursor, match_id, first, write=True
        )

        future = submission.get_server_now(
            cursor
        ) + timedelta(seconds=211)

        settled = result.settle_locked_match(
            cursor,
            match,
            now=future,
        )

        assert settled["status"] == "FINISHED"
        assert settled["winner_member_id"] == second

    expired, _ = submission.read_submission(
        match_id,
        first,
        int(a["submission_id"]),
    )

    assert expired["judge_status"] == "SYSTEM_ERROR"
    assert expired["remaining_attempts"] == 3

    print("PASS: EXPIRED EARLIER ATTEMPT RELEASES WINNER")

    # 8. 중도 포기 및 중복 요청
    match_id, snapshot = new_match(members)

    a = submit(match_id, first)

    result.forfeit(match_id, first)

    initial = assert_finished(
        match_id, second, second, "FORFEIT"
    )

    result.forfeit(match_id, first)
    result.forfeit(match_id, second)

    repeated = assert_finished(
        match_id, first, second, "FORFEIT"
    )

    assert repeated["finished_at"] == (
        initial["finished_at"]
    )

    with harness.test_cursor() as cursor:

        players = lobby.load_players(
            cursor, match_id
        )

        states = {
            player["member_id"]:
                player["player_status"]
            for player in players
        }

        assert states[first] == "LEFT"
        assert states[second] == "FINISHED"

    cancelled, _ = submission.read_submission(
        match_id,
        first,
        int(a["submission_id"]),
    )

    assert cancelled["judge_status"] == "CANCELLED"

    print("PASS: FORFEIT AWARDS OPPONENT WIN")
    print("PASS: DUPLICATE FORFEIT PRESERVES RESULT")

    # 9. 본인의 정답 보고와 기권이 동시에 실행되는 경우
    match_id, snapshot = new_match(members)

    a = submit(match_id, first)

    responses = harness.concurrent(
        lambda: report(
            match_id, first, a, snapshot, "correct"
        ),
        lambda: result.forfeit(
            match_id, first
        ),
    )

    assert all(
        item["error"] is None
        for item in responses
    )

    final = read_match(match_id, first)

    assert final["state"] == "finished"

    if final["finish_reason"] == "ACCEPTED":
        assert final["winner_member_id"] == str(first)

    elif final["finish_reason"] == "FORFEIT":
        assert final["winner_member_id"] == str(second)

    else:
        raise AssertionError("Unexpected finish reason")

    verdict, _ = submission.read_submission(
        match_id,
        first,
        int(a["submission_id"]),
    )

    expected_status = (
        "ACCEPTED"
        if final["finish_reason"] == "ACCEPTED"
        else "CANCELLED"
    )

    assert verdict["judge_status"] == expected_status

    result.forfeit(match_id, second)

    repeated = read_match(match_id, first)

    for key in (
        "winner_member_id",
        "finish_reason",
        "finished_at",
    ):
        assert repeated[key] == final[key]

    assert_no_pending(match_id)

    print("PASS: REPORT AND FORFEIT RACE")
    print("PASS: FINAL OUTCOME REMAINS IMMUTABLE")




def verify_disconnect_outcomes(members):
    from app.repositories import (
        coding_battle_disconnect_repository as disconnect,
        coding_battle_history_repository as history,
    )

    first, second = members

    def age_match(match_id):
        with harness.test_cursor(commit=True) as cursor:

            cursor.execute(
                """
                UPDATE public.game_matches
                SET
                    started_at = clock_timestamp()
                        - interval '90 seconds',
                    deadline_at = clock_timestamp()
                        + interval '90 seconds'
                WHERE match_id = %s
                """,
                (match_id,),
            )

    def settle(match_id, states):
        with harness.test_cursor(commit=True) as cursor:

            now = submission.get_server_now(cursor)

            now_ms = int(now.timestamp() * 1000)

            def presence(member_ids):
                values = {}

                for member_id in member_ids:
                    state = states.get(
                        member_id, "unknown"
                    )

                    if state in {"connected", "unknown"}:
                        values[member_id] = {
                            "state": state
                        }
                        continue

                    elapsed_ms = (
                        120000 if state == "stale"
                        else 10000 if state == "reconnecting"
                        else 65000
                    )

                    disconnected_at = (
                        now_ms - elapsed_ms
                    )

                    values[member_id] = {
                        "state": (
                            "expired"
                            if state in {"stale", "unconfirmed"}
                            else state
                        ),
                        "confirmed_disconnect": (
                            state != "unconfirmed"
                        ),
                        "disconnected_at_ms": disconnected_at,
                        "grace_until_ms": (
                            disconnected_at + 60000
                        ),
                    }

                return values

            return disconnect.settle_disconnected_match(
                cursor,
                match_id,
                first,
                presence,
            )

    # 1. 기록 유실 및 이전 경기 접속 정보는 무시한다.
    match_id, snapshot = new_match(members)

    age_match(match_id)

    current = settle(match_id, {
        first: "unknown",
        second: "connected",
    })

    assert current["status"] == "RUNNING"

    current = settle(match_id, {
        first: "stale",
        second: "connected",
    })

    assert current["status"] == "RUNNING"

    print("PASS: UNKNOWN AND STALE PRESENCE IGNORED")

    current = settle(match_id, {
        first: "unconfirmed",
        second: "connected",
    })

    assert current["status"] == "RUNNING"

    print("PASS: UNCERTAIN PRESENCE CANNOT AWARD WIN")

    # 2. 한쪽 유예시간 초과는 상대방 승리.
    final = settle(match_id, {
        first: "expired",
        second: "connected",
    })

    assert final["status"] == "FINISHED"
    assert final["finish_reason"] == "DISCONNECT"
    assert final["winner_member_id"] == second

    initial = assert_finished(
        match_id,
        first,
        second,
        "DISCONNECT",
    )

    repeated = settle(match_id, {
        first: "connected",
        second: "expired",
    })

    assert repeated["winner_member_id"] == second
    assert repeated["finished_at"].isoformat() == (
        initial["finished_at"]
    )

    print("PASS: DISCONNECT AWARDS OPPONENT WIN")
    print("PASS: RECONNECT CANNOT CHANGE FINAL RESULT")

    # 3. 양쪽 이탈은 무효 경기로 처리한다.
    match_id, snapshot = new_match(members)

    age_match(match_id)

    current = settle(match_id, {
        first: "expired",
        second: "reconnecting",
    })

    assert current["status"] == "RUNNING"

    final = settle(match_id, {
        first: "expired",
        second: "expired",
    })

    assert final["status"] == "CANCELLED"
    assert final["finish_reason"] == "VOID"
    assert final["winner_member_id"] is None

    with harness.test_cursor() as cursor:

        players = lobby.load_players(
            cursor, match_id
        )

        assert all(
            p["player_status"] == "LEFT"
            for p in players
        )

        review = history.get_match_result(
            cursor, match_id, first
        )

        assert review["outcome"] == "cancelled"
        assert review["finish_reason"] == "VOID"
        assert review["solution_code"] is None
        assert review["opponent_code"] is None

    assert_no_pending(match_id)

    print("PASS: BOTH DISCONNECTED MATCH IS VOID")
    print("PASS: VOID MATCH DOES NOT EXPOSE ANSWER")

    # 4. 공식 채점이 진행 중인 경우 이탈 판정을 보류한다.
    match_id, snapshot = new_match(members)

    age_match(match_id)

    attempt = submit(
        match_id, first
    )

    current = settle(match_id, {
        first: "expired",
        second: "connected",
    })

    assert current["status"] == "RUNNING"

    print("PASS: PENDING JUDGE HAS PRIORITY")

    report(
        match_id,
        first,
        attempt,
        snapshot,
        "correct",
    )

    final = settle(match_id, {
        first: "expired",
        second: "connected",
    })

    assert final["finish_reason"] == "ACCEPTED"
    assert final["winner_member_id"] == first

    print("PASS: ACCEPTED RESULT HAS PRIORITY")




def verify_cleanup_worker(members):
    import asyncio

    from fastapi.concurrency import run_in_threadpool

    from app.core.coding_battle_redis import open_battle_redis

    from app.services import (
        coding_battle_cleanup as cleanup,
    )

    from app.services.coding_battle_presence import (
        BattlePresence,
    )

    from app.repositories import (
        coding_battle_disconnect_repository as disconnect,
    )

    first, second = members

    def age_match(match_id):
        with harness.test_cursor(commit=True) as cursor:
            cursor.execute(
                """
                UPDATE public.game_matches
                SET
                    started_at = clock_timestamp()
                        - interval '90 seconds',
                    deadline_at = clock_timestamp()
                        + interval '90 seconds'
                WHERE match_id = %s
                """,
                (match_id,),
            )

    def create_waiting():
        with harness.test_cursor(commit=True) as cursor:
            created = harness.create_reserved_match(
                cursor,
                harness.make_reservation(
                    members, "easy"
                ),
            )

            match_id = int(created["match_id"])

            cursor.execute(
                """
                UPDATE public.game_matches
                SET created_at = clock_timestamp()
                    - interval '121 seconds'
                WHERE match_id = %s
                """,
                (match_id,),
            )

            return match_id

    async def scenario():
        async with open_battle_redis(
            "redis://127.0.0.1:56379/0"
        ) as client:

            presence = BattlePresence(
                client,
                prefix=(
                    "playmate:battle:cleanup:test:"
                    + uuid4().hex
                ),
            )

            async def expire(member, confirmed=True):
                token = await presence.connect(member)

                if confirmed:
                    assert await presence.disconnect(
                        member,
                        token,
                        confirmed=True,
                    )

                seconds, microseconds = await client.time()

                now_ms = (
                    seconds * 1000
                    + microseconds // 1000
                )

                await client.hset(
                    presence.key(member),
                    "lease_until",
                    now_ms - 65000,
                )

            async def clean(match_id):
                return await run_in_threadpool(
                    cleanup.cleanup_match,
                    presence,
                    match_id,
                    first,
                )

            try:
                # 1. 실제 Redis 이탈 상태로 자동 패배.
                match_id, _ = await run_in_threadpool(
                    new_match, members
                )

                await run_in_threadpool(
                    age_match, match_id
                )

                # Redis 장애로 첫 참가자의 lease만 만료되고
                # 상대가 먼저 재연결한 상황을 재현한다.
                await expire(first, confirmed=False)
                await presence.connect(second)

                assert await clean(match_id) == []

                current = await run_in_threadpool(
                    read_match,
                    match_id,
                    first,
                )

                assert current["state"] == "playing"

                print("PASS: REDIS LEASE EXPIRY DOES NOT AWARD WIN")

                # 정상 종료가 확인된 이탈은 기존 정책 유지.
                await expire(first, confirmed=True)

                recipients = await clean(match_id)

                assert set(recipients) == set(members)

                await run_in_threadpool(
                    assert_finished,
                    match_id,
                    first,
                    second,
                    "DISCONNECT",
                )

                assert await clean(match_id) == []

                print("PASS: REAL REDIS DISCONNECT CLEANUP")
                print("PASS: REPEATED CLEANUP IS IDEMPOTENT")

                # 2. 재접속 완료 상태에서는 패배시키지 않는다.
                match_id, _ = await run_in_threadpool(
                    new_match, members
                )

                await run_in_threadpool(
                    age_match, match_id
                )

                await expire(first)
                await presence.connect(second)

                await run_in_threadpool(
                    disconnect.register_connection,
                    presence,
                    first,
                )

                assert await clean(match_id) == []

                current = await run_in_threadpool(
                    read_match,
                    match_id,
                    first,
                )

                assert current["state"] == "playing"

                print("PASS: RECONNECTED PLAYER PRESERVED")

                # 3. 두 참가자 모두 이탈한 경우 무효 처리.
                await expire(first)
                await expire(second)

                assert set(
                    await clean(match_id)
                ) == set(members)

                current = await run_in_threadpool(
                    read_match,
                    match_id,
                    first,
                )

                assert current["state"] == "cancelled"
                assert current["finish_reason"] == "VOID"

                print("PASS: REAL REDIS BOTH DISCONNECTED VOID")

                # 4. 방치된 대기실 정리.
                match_id = await run_in_threadpool(
                    create_waiting
                )

                candidates = await run_in_threadpool(
                    cleanup.list_candidates, 0
                )

                assert match_id in {
                    row["match_id"]
                    for row in candidates
                }

                assert set(
                    await clean(match_id)
                ) == set(members)

                current = await run_in_threadpool(
                    read_match,
                    match_id,
                    first,
                )

                assert current["state"] == "cancelled"
                assert current["finish_reason"] == "CANCELLED"

                print("PASS: ABANDONED WAITING ROOM CLEANUP")

            finally:
                await client.delete(
                    presence.key(first),
                    presence.key(second),
                )

                assert not await client.exists(
                    presence.key(first),
                    presence.key(second),
                )

                print("PASS: TEST REDIS KEYS REMOVED")

    with (
        patch.object(
            cleanup,
            "db_cursor",
            harness.test_cursor,
        ),
        patch.object(
            disconnect,
            "db_cursor",
            harness.test_cursor,
        ),
    ):
        asyncio.run(scenario())




def verify_reservation_recovery(members):
    import asyncio
    import json

    from fastapi.concurrency import run_in_threadpool

    from app.core.coding_battle_redis import open_battle_redis

    from app.services.coding_battle_matchmaking import (
        CodingBattleMatchmaking,
    )

    from app.services import (
        coding_battle_reservation_recovery as recovery,
        coding_battle_queue_service as queue,
    )

    first, second = members

    def cancel_match(match_id):
        with harness.test_cursor(commit=True) as cursor:
            return lobby.cancel_waiting_match(
                cursor,
                match_id,
                first,
            )

    async def scenario():
        async with open_battle_redis(
            "redis://127.0.0.1:56379/0"
        ) as client:

            service = CodingBattleMatchmaking(
                client,
                prefix=(
                    "playmate:battle:recovery:test:"
                    + uuid4().hex
                ),
            )

            async def reserve():
                await service.join(first, "easy")
                await service.join(second, "easy")

                identifier = str(uuid4())

                result = await service.reserve(
                    "easy",
                    identifier,
                )

                assert result["state"] == "reserved"

                return identifier

            async def recover(identifier):
                return await run_in_threadpool(
                    recovery.reconcile_reservation,
                    service,
                    identifier,
                )

            async def expire(identifier):
                reservation = await service.get_reservation(
                    identifier
                )

                reservation["created_at"] = 0

                await client.hset(
                    service.keys[3],
                    identifier,
                    json.dumps(reservation),
                )

            try:
                # 1. DB 저장은 성공했지만 Redis confirm이
                # 실행되지 않은 상황을 재현한다.
                identifier = await reserve()

                created = await run_in_threadpool(
                    queue._persist_reservation,
                    service,
                    identifier,
                )

                match_id = int(created["match_id"])

                assert (
                    await service.status(first)
                )["state"] == "reserved"

                restored = await recover(identifier)

                assert restored["state"] == "recovered"

                assert restored["match_id"] == str(match_id)

                for member in members:
                    state = await service.status(member)

                    assert state["state"] == "matched"

                    assert state["match_id"] == str(match_id)

                print("PASS: LOST REDIS CONFIRMATION RECOVERED")

                # 같은 예약 ID는 기존 DB 경기만 반환한다.
                retry = await run_in_threadpool(
                    queue._persist_reservation,
                    service,
                    identifier,
                )

                assert retry["match_id"] == str(match_id)

                assert (
                    await recover(identifier)
                )["state"] == "active"

                print("PASS: RECOVERY DOES NOT DUPLICATE MATCH")

                # 2. 종료된 경기의 Redis 예약 정리.
                await run_in_threadpool(
                    cancel_match,
                    match_id,
                )

                result = await recover(identifier)

                assert result["state"] == "retired"

                assert await service.get_reservation(
                    identifier
                ) is None

                for member in members:
                    assert (
                        await service.status(member)
                    )["state"] == "idle"

                print("PASS: TERMINAL RESERVATION REMOVED")

                # 3. DB에 경기 없는 신규 예약은 보존.
                identifier = await reserve()

                assert (
                    await recover(identifier)
                )["state"] == "pending"

                print("PASS: FRESH RESERVATION PRESERVED")

                # 4. DB에 경기 없는 만료 예약만 정리.
                await expire(identifier)

                assert (
                    await recover(identifier)
                )["state"] == "retired"

                for member in members:
                    assert (
                        await service.status(member)
                    )["state"] == "idle"

                print("PASS: EXPIRED UNCOMMITTED RESERVATION REMOVED")

                # 5. DB 저장과 만료 정리가 동시에 발생.
                identifier = await reserve()
                await expire(identifier)

                persisted, cleaned = await asyncio.gather(
                    run_in_threadpool(
                        queue._persist_reservation,
                        service,
                        identifier,
                    ),
                    recover(identifier),
                )

                if persisted["state"] == "matched":
                    match_id = int(persisted["match_id"])

                    assert cleaned["state"] == "recovered"

                    await run_in_threadpool(
                        cancel_match, match_id
                    )

                    await recover(identifier)

                else:
                    assert persisted["state"] == "not_found"
                    assert cleaned["state"] == "retired"

                print("PASS: DB PERSIST AND RESERVATION CLEANUP RACE")

            finally:
                await client.delete(*service.keys)

                assert not await client.exists(
                    *service.keys
                )

                print("PASS: RESERVATION TEST REDIS KEYS REMOVED")

    with (
        patch.object(
            queue,
            "db_cursor",
            harness.test_cursor,
        ),
        patch.object(
            recovery,
            "db_cursor",
            harness.test_cursor,
        ),
    ):
        asyncio.run(scenario())


def main():
    harness.verify_source()

    harness.TEST_DB = (
        "playmate_battle_275_test_"
        + uuid4().hex[:12]
    )

    created = False

    try:
        with closing(
            harness.connect("postgres")
        ) as admin:

            admin.autocommit = True

            with admin.cursor() as cursor:

                cursor.execute(
                    sql.SQL(
                        "CREATE DATABASE {} TEMPLATE {}"
                    ).format(
                        sql.Identifier(harness.TEST_DB),
                        sql.Identifier(harness.SOURCE_DB),
                    )
                )

                created = True

        print("PASS: ISOLATED RESULT TEST DATABASE")

        with (
            patch.object(
                submission,
                "db_cursor",
                harness.test_cursor,
            ),
            patch.object(
                result,
                "db_cursor",
                harness.test_cursor,
            ),
            patch.object(
                lobby,
                "db_cursor",
                harness.test_cursor,
            ),
        ):
            match_id, members, snapshot = (
                harness.setup_match()
            )

            verify_outcomes(
                match_id,
                members,
                snapshot,
            )

            verify_disconnect_outcomes(members)

            verify_cleanup_worker(members)

            verify_reservation_recovery(members)

    finally:
        if created:
            with closing(
                harness.connect("postgres")
            ) as admin:

                admin.autocommit = True

                with admin.cursor() as cursor:

                    cursor.execute(
                        sql.SQL(
                            "DROP DATABASE {}"
                        ).format(
                            sql.Identifier(harness.TEST_DB)
                        )
                    )

            print("PASS: TEMPORARY DATABASE REMOVED")

        harness.verify_source()

        print("PASS: ORIGINAL 2000 DRAFT PROBLEMS PRESERVED")

    print("=" * 55)
    print("POSTGRESQL BATTLE OUTCOME INTEGRATION: PASS")
    print("Persistent test databases: 0")
    print("=" * 55)


if __name__ == "__main__":
    main()
