"""Issue #274: PostgreSQL 실제 커밋 및 동시 제출 검증."""

import os
import time

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from threading import Barrier
from uuid import uuid4

import psycopg2
from psycopg2 import sql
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
)

from app.repositories import (
    coding_battle_submission_repository as repo,
)

from app.services.coding_battle_judge import (
    BrowserJudgeReport,
)


SOURCE_DB = "playmate_battle_271"

TEST_DB = (
    "playmate_battle_274_test_"
    + uuid4().hex[:12]
)

CODE = "print(123)"


def connect(database):
    config = {
        **DB_CONFIG,
        "dbname": database,
        "password": os.environ[
            "PLAYMATE_BATTLE_TEST_PASSWORD"
        ],
        "application_name": "playmate-battle-274-test",
        "options": (
            "-c statement_timeout=15000 "
            "-c lock_timeout=5000"
        ),
    }

    return psycopg2.connect(**config)


@contextmanager
def test_cursor(*, commit=False, read_only=False):
    # 모든 작업은 서로 독립적인 로컬 DB 연결을 사용한다.
    with closing(connect(TEST_DB)) as conn:
        with conn.cursor(
            cursor_factory=RealDictCursor,
        ) as cursor:

            try:
                yield cursor

                if commit:
                    conn.commit()
                else:
                    conn.rollback()

            except BaseException:
                conn.rollback()
                raise


def verify_source():
    with closing(connect(SOURCE_DB)) as conn:
        with conn.cursor(
            cursor_factory=RealDictCursor,
        ) as cursor:

            verify_baseline(cursor)

        conn.rollback()


def setup_match():
    with test_cursor(commit=True) as cursor:

        cursor.execute("""
            SELECT current_database() AS db
        """)

        assert cursor.fetchone()["db"] == TEST_DB

        cursor.execute("""
            UPDATE public.games
            SET status = 'PUBLISHED'
            WHERE slug = 'code-challenge'
              AND status = 'DRAFT'
            RETURNING game_id
        """)

        game = cursor.fetchone()

        assert game is not None

        cursor.execute("""
            UPDATE public.game_questions
            SET status = 'PUBLISHED'
            WHERE game_id = %s
              AND status = 'DRAFT'
        """, (game["game_id"],))

        assert cursor.rowcount == 2000

        members = select_members(cursor)

        result = create_reserved_match(
            cursor,
            make_reservation(members, "easy"),
        )

        match_id = int(result["match_id"])

        for member_id in members:
            mark_ready(cursor, match_id, member_id)

        cursor.execute("""
            SELECT rules_snapshot
            FROM public.game_matches
            WHERE match_id = %s
        """, (match_id,))

        snapshot = cursor.fetchone()["rules_snapshot"]

    # 경기 생성과 준비 상태가 실제 커밋된 후 테스트한다.
    time.sleep(3.2)

    print("PASS: COMMITTED TEST MATCH")

    return match_id, members, snapshot


def concurrent(*operations):
    barrier = Barrier(len(operations))

    def invoke(operation):
        barrier.wait(timeout=10)

        try:
            return {
                "result": operation(),
                "error": None,
            }

        except repo.SubmissionConflict as exc:
            return {
                "result": None,
                "error": str(exc),
            }

    with ThreadPoolExecutor(
        max_workers=len(operations),
    ) as executor:

        futures = [
            executor.submit(invoke, operation)
            for operation in operations
        ]

        return [
            future.result(timeout=30)
            for future in futures
        ]


def create_report(snapshot, status="wrong"):
    problem = snapshot["problem"]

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

    if status == "wrong":
        results[0]["stdout"] += "__TEST_WRONG__"

    elif status == "system":
        results[0]["status"] = "worker_error"
        results[0]["stdout"] = ""

    return BrowserJudgeReport.model_validate({
        "results": results,
    })


def verify_concurrency(match_id, members, snapshot):
    first, second = members

    first_request = str(uuid4())
    second_request = str(uuid4())

    def submit(member_id, request_id):
        result, _ = repo.submit_code(
            match_id,
            member_id,
            request_id,
            CODE,
        )

        return result

    def report(member_id, submission_id, status="wrong"):
        result, _ = repo.save_judge_report(
            match_id,
            member_id,
            int(submission_id),
            create_report(snapshot, status),
        )

        return result

    # 1. 동일 회원의 동일 요청 2개와 상대방 요청을 동시에 실행.
    results = concurrent(
        lambda: submit(first, first_request),
        lambda: submit(first, first_request),
        lambda: submit(second, second_request),
    )

    assert all(
        item["error"] is None
        for item in results
    )

    first_a = results[0]["result"]
    first_b = results[1]["result"]
    opponent = results[2]["result"]

    assert first_a["submission_id"] == (
        first_b["submission_id"]
    )

    assert first_a["remaining_attempts"] == 2
    assert first_b["remaining_attempts"] == 2

    assert opponent["submission_id"] != (
        first_a["submission_id"]
    )

    assert {
        first_a["accepted_seq"],
        opponent["accepted_seq"],
    } == {"1", "2"}

    print("PASS: CONCURRENT IDEMPOTENT REQUESTS")
    print("PASS: TWO PLAYERS UNIQUE ACCEPTED SEQUENCES")

    # 2. 채점 중인 참가자의 새 요청 차단.
    blocked = concurrent(
        lambda: submit(first, str(uuid4())),
        lambda: submit(first, str(uuid4())),
    )

    assert all(
        item["error"] == "SUBMISSION_PENDING"
        for item in blocked
    )

    print("PASS: CONCURRENT PENDING SUBMISSION BLOCKED")

    # 3. 동일 제출의 결과 보고를 동시에 실행한다.
    verdicts = concurrent(
        lambda: report(
            first,
            first_a["submission_id"],
        ),
        lambda: report(
            first,
            first_a["submission_id"],
        ),
    )

    assert all(
        item["error"] is None
        for item in verdicts
    )

    assert verdicts[0]["result"] == (
        verdicts[1]["result"]
    )

    assert verdicts[0]["result"]["judge_status"] == (
        "WRONG_ANSWER"
    )

    assert verdicts[0]["result"]["remaining_attempts"] == 2

    print("PASS: CONCURRENT REPORT IDEMPOTENCY")

    # 4. 상대 참가자의 제출 조회 차단.
    try:
        repo.read_submission(
            match_id,
            second,
            int(first_a["submission_id"]),
        )

    except repo.SubmissionNotFound:
        print("PASS: OPPONENT SUBMISSION ACCESS BLOCKED")

    else:
        raise AssertionError(
            "Opponent submission exposed"
        )

    # 5. 상대방 시스템 오류는 제출 기회를 복원한다.
    system_error = report(
        second,
        opponent["submission_id"],
        status="system",
    )

    assert system_error["judge_status"] == "SYSTEM_ERROR"
    assert system_error["remaining_attempts"] == 3

    print("PASS: COMMITTED SYSTEM ERROR RESTORES ATTEMPT")

    # 6. 첫 번째 참가자의 두 번째 유효 제출.
    time.sleep(2.1)

    second_attempt = submit(first, str(uuid4()))

    assert second_attempt["remaining_attempts"] == 1

    verdict = report(
        first,
        second_attempt["submission_id"],
    )

    assert verdict["remaining_attempts"] == 1

    # 7. 남은 제출 기회가 1회인 상태에서 동시 요청.
    time.sleep(2.1)

    final_race = concurrent(
        lambda: submit(first, str(uuid4())),
        lambda: submit(first, str(uuid4())),
    )

    successes = [
        item["result"]
        for item in final_race
        if item["error"] is None
    ]

    failures = [
        item["error"]
        for item in final_race
        if item["error"] is not None
    ]

    assert len(successes) == 1
    assert failures == ["SUBMISSION_PENDING"]

    final_attempt = successes[0]

    assert final_attempt["remaining_attempts"] == 0

    print("PASS: LAST ATTEMPT CONCURRENT RESERVATION")

    verdict = report(
        first,
        final_attempt["submission_id"],
    )

    assert verdict["remaining_attempts"] == 0

    # 8. 유효 제출 3회 소진 이후 추가 요청 차단.
    exhausted = concurrent(
        lambda: submit(first, str(uuid4())),
        lambda: submit(first, str(uuid4())),
    )

    assert all(
        item["error"] == "ATTEMPTS_EXHAUSTED"
        for item in exhausted
    )

    print("PASS: CONCURRENT FOURTH ATTEMPT BLOCKED")

    # 9. 별도의 새 DB 연결에서 최종 커밋 상태 검증.
    with test_cursor() as cursor:

        first_summary = repo.get_attempt_summary(
            cursor,
            match_id,
            first,
        )

        second_summary = repo.get_attempt_summary(
            cursor,
            match_id,
            second,
        )

        assert first_summary["total"] == 3
        assert first_summary["charged"] == 3
        assert first_summary["pending"] == 0

        assert second_summary["total"] == 1
        assert second_summary["charged"] == 0
        assert second_summary["pending"] == 0

        cursor.execute("""
            SELECT
                COUNT(*) AS total,
                ARRAY_AGG(
                    accepted_seq ORDER BY accepted_seq
                ) AS sequences
            FROM public.game_attempts
            WHERE match_id = %s
        """, (match_id,))

        records = cursor.fetchone()

        assert records["total"] == 4

        assert records["sequences"] == [
            1, 2, 3, 4,
        ]

    print("PASS: FOUR COMMITTED UNIQUE RECORDS")
    print("PASS: NO PENDING OR DUPLICATE RECORDS")


def main():
    verify_source()

    print("PASS: ORIGINAL DATABASE BASELINE")

    created = False
    original_cursor = repo.db_cursor

    try:
        # 매 실행마다 고유한 임시 데이터베이스를 생성한다.
        with closing(connect("postgres")) as admin:

            admin.autocommit = True

            with admin.cursor() as cursor:

                cursor.execute(
                    sql.SQL(
                        "CREATE DATABASE {} TEMPLATE {}"
                    ).format(
                        sql.Identifier(TEST_DB),
                        sql.Identifier(SOURCE_DB),
                    )
                )

                created = True

        print("PASS: ISOLATED TEST DATABASE CREATED")

        # 이 테스트 프로세스 내부에서만 DB 연결을 교체한다.
        # Repository의 실제 트랜잭션 처리 로직은 그대로 사용한다.
        repo.db_cursor = test_cursor

        match_id, members, snapshot = setup_match()

        verify_concurrency(
            match_id,
            members,
            snapshot,
        )

    finally:
        repo.db_cursor = original_cursor

        # 이 실행에서 생성한 DB만 삭제한다.
        if created:
            with closing(connect("postgres")) as admin:

                admin.autocommit = True

                with admin.cursor() as cursor:

                    cursor.execute(
                        sql.SQL(
                            "DROP DATABASE {}"
                        ).format(
                            sql.Identifier(TEST_DB)
                        )
                    )

            print("PASS: TEMPORARY TEST DATABASE REMOVED")

        verify_source()

        print("PASS: ORIGINAL 2000 DRAFT PROBLEMS PRESERVED")

    print("=" * 50)
    print("POSTGRESQL SUBMISSION CONCURRENCY: PASS")
    print("Persistent test databases: 0")
    print("=" * 50)


if __name__ == "__main__":
    main()
