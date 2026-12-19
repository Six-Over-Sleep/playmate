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
