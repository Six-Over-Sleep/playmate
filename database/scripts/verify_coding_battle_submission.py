"""Issue #274: 실제 PostgreSQL 제출 접수 통합 검증."""

import os

from contextlib import closing
from datetime import timedelta
from getpass import getpass
from uuid import uuid4

import psycopg2
from psycopg2.extras import RealDictCursor

from verify_coding_battle_selection import (
    DB_CONFIG,
    verify_baseline,
)

from verify_coding_battle_match_creation import (
    select_members,
    make_reservation,
)

from app.repositories.coding_battle_match_repository import (
    create_reserved_match,
)

from app.repositories.coding_battle_lobby_repository import (
    mark_ready,
    get_lobby,
    LobbyNotFound,
)

from app.services.coding_battle_judge import (
    BrowserJudgeReport,
)

from app.repositories import (
    coding_battle_submission_repository as repo,
)


def expect_conflict(operation, expected):
    try:
        operation()

    except repo.SubmissionConflict as exc:
        assert str(exc) == expected, str(exc)

    else:
        raise AssertionError(
            f"Expected conflict: {expected}"
        )

    print(f"PASS: {expected}")



def finalize(cursor, submission, status):
    """실제 서버 채점 Repository를 통해 결과를 저장한다."""

    cursor.execute(
        """
        SELECT
            a.match_id,
            a.member_id,
            m.rules_snapshot
        FROM public.game_attempts a
        JOIN public.game_matches m
            ON m.match_id = a.match_id
        WHERE a.attempt_id = %s
        """,
        (int(submission["submission_id"]),),
    )

    row = cursor.fetchone()

    problem = row["rules_snapshot"]["problem"]

    cases = (
        problem["public_payload"]["public_tests"]
        + problem["answer_key"]["hidden_tests"]
    )

    results = [
        {
            "case_index": index,
            "status": "ok",
            "stdout": case["output"],
        }
        for index, case in enumerate(cases)
    ]

    if status == "WRONG_ANSWER":
        results[0]["stdout"] += "__TEST_WRONG_ANSWER__"

    elif status == "SYSTEM_ERROR":
        results[0]["status"] = "worker_error"

    report = BrowserJudgeReport.model_validate({
        "results": results,
    })

    args = (
        cursor,
        row["match_id"],
        row["member_id"],
        int(submission["submission_id"]),
        report,
    )

    result = repo.report_submission(*args)

    assert result["judge_status"] == status
    assert result["pending"] is False
    assert result["cases"] == []
    assert result["total_count"] == len(cases)

    # 결과 재보고는 기존 확정 결과를 반환한다.
    retry = repo.report_submission(*args)

    assert retry == result

    cursor.execute(
        """
        SELECT submission
        FROM public.game_attempts
        WHERE attempt_id = %s
        """,
        (int(submission["submission_id"]),),
    )

    stored = cursor.fetchone()["submission"]

    assert set(stored) == {
        "source_code",
        "language",
        "verdict",
    }

    assert set(stored["verdict"]) == {
        "passed_count",
        "total_count",
        "charge_attempt",
    }

    print(
        f"PASS: SERVER VERDICT {status} "
        "AND IDEMPOTENT REPORT"
    )


def verify_submissions(cursor, match_id, members):
    first, second = members

    code = "print(123)"
    request_id = str(uuid4())

    def submit(member, identifier=None, source=code):
        return repo.create_submission(
            cursor,
            match_id,
            member,
            identifier or str(uuid4()),
            source,
        )

    # 1. 대기실 및 카운트다운 중 제출 차단
    expect_conflict(
        lambda: submit(first),
        "PLAYER_NOT_READY",
    )

    mark_ready(cursor, match_id, first)
    mark_ready(cursor, match_id, second)

    expect_conflict(
        lambda: submit(first),
        "MATCH_NOT_STARTED",
    )

    cursor.execute("SELECT pg_sleep(3.1)")

    # 2. 정상 제출
    result = submit(first, request_id)

    assert result["judge_status"] == "QUEUED"
    assert result["remaining_attempts"] == 2
    assert result["accepted_seq"] == "1"

    assert len(result["cases"]) == 7

    assert all(
        set(case) == {"case_index", "input"}
        for case in result["cases"]
    )

    print("PASS: FIRST SUBMISSION")
    print("PASS: ATTEMPT RESERVED")
    print("PASS: JUDGE INPUTS ONLY")

    restored = repo.get_submission(
        cursor,
        match_id,
        first,
        int(result["submission_id"]),
    )

    assert restored["source_code"] == code
    assert restored["request_id"] == request_id
    assert restored["submission_id"] == result["submission_id"]
    assert restored["remaining_attempts"] == 2

    try:
        repo.get_submission(
            cursor,
            match_id,
            second,
            int(result["submission_id"]),
        )
    except repo.SubmissionNotFound:
        pass
    else:
        raise AssertionError(
            "Opponent accessed original source code"
        )

    print("PASS: ORIGINAL SUBMISSION CODE RECOVERY")
    print("PASS: OPPONENT SOURCE CODE ACCESS BLOCKED")

    snapshot = get_lobby(
        cursor, match_id, first
    )

    me = next(
        p for p in snapshot["players"]
        if p["is_me"]
    )

    assert me["remaining_attempts"] == 2
    assert me["submission_pending"] is True
    assert me["pending_submission_id"] == result["submission_id"]

    opponent_view = get_lobby(
        cursor, match_id, second
    )

    opponent = next(
        p for p in opponent_view["players"]
        if not p["is_me"]
    )

    assert opponent["remaining_attempts"] == 2
    assert opponent["submission_pending"] is True
    assert "pending_submission_id" not in opponent
    assert "source_code" not in opponent

    print("PASS: REALTIME SUBMISSION SNAPSHOT")
    print("PASS: OPPONENT SUBMISSION PRIVACY")

    # 3. 동일 요청 재전송
    retry = submit(first, request_id)

    assert retry["submission_id"] == (
        result["submission_id"]
    )

    assert retry["remaining_attempts"] == 2

    print("PASS: IDEMPOTENT REQUEST")

    # 4. 동일 요청 ID에 다른 코드 전달
    expect_conflict(
        lambda: submit(
            first,
            request_id,
            "print(456)",
        ),
        "IDEMPOTENCY_CONFLICT",
    )

    # 5. 채점 중 중복 제출 차단
    expect_conflict(
        lambda: submit(first),
        "SUBMISSION_PENDING",
    )

    # 6. 상대 참가자의 제출
    opponent = submit(second)

    assert opponent["accepted_seq"] == "2"

    assert opponent["remaining_attempts"] == 2

    print("PASS: MATCH SUBMISSION SEQUENCE")

    # 7. 참가자가 아닌 사용자 접근 차단
    try:
        submit(0)

    except LobbyNotFound:
        print("PASS: NONPARTICIPANT BLOCKED")

    else:
        raise AssertionError(
            "Unauthorized submission allowed"
        )

    # 8. 첫 번째 사용자의 오답 확정
    finalize(cursor, result, "WRONG_ANSWER")

    summary = repo.get_attempt_summary(
        cursor, match_id, first
    )

    assert summary["charged"] == 1
    assert summary["pending"] == 0

    assert repo.remaining_attempts(summary) == 2

    print("PASS: WRONG ANSWER CHARGED")

    expect_conflict(
        lambda: submit(first),
        "SUBMISSION_TOO_FREQUENT",
    )

    # 9. 상대방 채점 예약 만료
    # 210초 경과 상황을 테스트에서만 모의한다.
    future = repo.get_server_now(cursor) + timedelta(
        seconds=211
    )

    expired = repo.expire_pending(
        cursor,
        match_id,
        future,
    )

    assert expired == 1

    summary = repo.get_attempt_summary(
        cursor, match_id, second
    )

    assert summary["pending"] == 0
    assert summary["charged"] == 0
    assert repo.remaining_attempts(summary) == 3

    print("PASS: EXPIRED RESERVATION RELEASED")
    print("PASS: SYSTEM ERROR NOT CHARGED")

    # 10. 제출 기회 3회 소진
    for expected_remaining in (1, 0):
        cursor.execute("SELECT pg_sleep(2.1)")

        result = submit(first)

        assert result["remaining_attempts"] == (
            expected_remaining
        )

        finalize(
            cursor,
            result,
            "WRONG_ANSWER",
        )

    summary = repo.get_attempt_summary(
        cursor, match_id, first
    )

    assert summary["charged"] == 3
    assert summary["pending"] == 0
    assert repo.remaining_attempts(summary) == 0

    print("PASS: THREE CHARGED ATTEMPTS")

    snapshot = get_lobby(
        cursor, match_id, first
    )

    me = next(
        p for p in snapshot["players"]
        if p["is_me"]
    )

    assert me["remaining_attempts"] == 0
    assert me["used_attempts"] == 3
    assert me["can_submit"] is False
    assert me["submission_status"] == "WRONG_ANSWER"

    print("PASS: EXHAUSTED PLAYER SNAPSHOT")

    expect_conflict(
        lambda: submit(first),
        "ATTEMPTS_EXHAUSTED",
    )

    # 11. 시스템 오류 이후 상대방 재제출
    result = submit(second)

    assert result["attempt_no"] == 2
    assert result["accepted_seq"] == "5"
    assert result["remaining_attempts"] == 2


    # 마감 전 제출은 마감 후에도 결과 보고가 가능해야 한다.
    cursor.execute("SAVEPOINT deadline_test")

    cursor.execute(
        """
        UPDATE public.game_matches
        SET deadline_at = clock_timestamp()
        WHERE match_id = %s
        """,
        (match_id,),
    )

    expect_conflict(
        lambda: submit(first),
        "DEADLINE_EXCEEDED",
    )

    finalize(cursor, result, "ACCEPTED")

    cursor.execute(
        """
        SELECT status, winner_member_id, finish_reason
        FROM public.game_matches
        WHERE match_id = %s
        """,
        (match_id,),
    )

    finished = cursor.fetchone()

    assert finished["status"] == "FINISHED"
    assert finished["winner_member_id"] == second
    assert finished["finish_reason"] == "ACCEPTED"

    print("PASS: PRE-DEADLINE SUBMISSION WINS AFTER DEADLINE")

    cursor.execute(
        "ROLLBACK TO SAVEPOINT deadline_test"
    )

    cursor.execute(
        "RELEASE SAVEPOINT deadline_test"
    )

    finalize(cursor, result, "ACCEPTED")

    expect_conflict(
        lambda: submit(second),
        "MATCH_NOT_RUNNING",
    )

    print("PASS: FINISHED MATCH BLOCKS NEW SUBMISSIONS")
    print("PASS: PHYSICAL AND CHARGED COUNTS SEPARATED")

    # 13. 최종 DB 기록 검증
    cursor.execute(
        """
        SELECT
            COUNT(*) AS total,
            ARRAY_AGG(
                accepted_seq ORDER BY accepted_seq
            ) AS sequences
        FROM public.game_attempts
        WHERE match_id = %s
        """,
        (match_id,),
    )

    records = cursor.fetchone()

    assert records["total"] == 5
    assert records["sequences"] == [1, 2, 3, 4, 5]

    print("PASS: FIVE UNIQUE SUBMISSION RECORDS")


def main():
    password = (
        os.getenv("PLAYMATE_BATTLE_TEST_PASSWORD")
        or getpass("Docker PostgreSQL password: ")
    )

    match_id = None

    with closing(psycopg2.connect(
        **DB_CONFIG,
        password=password,
    )) as conn:

        try:
            with conn.cursor(
                cursor_factory=RealDictCursor,
            ) as cursor:

                cursor.execute(
                    "SET LOCAL statement_timeout = '60s'"
                )

                cursor.execute(
                    "SET LOCAL lock_timeout = '5s'"
                )

                game = verify_baseline(cursor)
                members = select_members(cursor)

                print("PASS: TEST DATABASE BASELINE")
                print("PASS: ELIGIBLE PLAYERS")

                # 테스트 트랜잭션에서만 문제 공개
                cursor.execute(
                    """
                    UPDATE public.games
                    SET status = 'PUBLISHED'
                    WHERE game_id = %s
                    """,
                    (game["game_id"],),
                )

                cursor.execute(
                    """
                    UPDATE public.game_questions
                    SET status = 'PUBLISHED'
                    WHERE game_id = %s
                    """,
                    (game["game_id"],),
                )

                reservation = make_reservation(
                    members,
                    "easy",
                )

                result = create_reserved_match(
                    cursor,
                    reservation,
                )

                match_id = int(result["match_id"])

                verify_submissions(
                    cursor,
                    match_id,
                    members,
                )

        finally:
            conn.rollback()
            print("ROLLBACK: COMPLETE")

        with conn.cursor(
            cursor_factory=RealDictCursor,
        ) as cursor:

            verify_baseline(cursor)

            cursor.execute(
                """
                SELECT COUNT(*) AS total
                FROM public.game_attempts
                WHERE match_id = %s
                """,
                (match_id,),
            )

            assert cursor.fetchone()["total"] == 0

            cursor.execute(
                """
                SELECT COUNT(*) AS total
                FROM public.game_matches
                WHERE match_id = %s
                """,
                (match_id,),
            )

            assert cursor.fetchone()["total"] == 0

            print("PASS: TEST SUBMISSIONS REMOVED")
            print("PASS: TEST MATCH REMOVED")
            print("PASS: 2000 DRAFT PROBLEMS RESTORED")

        conn.rollback()

    print("=" * 50)
    print("POSTGRESQL SUBMISSION INTEGRATION: PASS")
    print("Persistent test rows: 0")
    print("=" * 50)


if __name__ == "__main__":
    main()
