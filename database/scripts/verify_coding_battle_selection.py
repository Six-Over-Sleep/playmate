"""Issue #271: 실제 PostgreSQL 랜덤 출제 통합 검증."""

import sys
from contextlib import closing
from getpass import getpass
from pathlib import Path

import psycopg2
from psycopg2.extras import RealDictCursor


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.repositories import coding_battle_repository as repo
from app.services import coding_battle_service as service


DB_CONFIG = {
    "host": "127.0.0.1",
    "port": 55440,
    "dbname": "playmate_battle_271",
    "user": "playmate_restore",
    "sslmode": "disable",
    "connect_timeout": 5,
}

# DB 난이도, 공개 TC, 비공개 TC
DIFFICULTIES = {
    "easy": (1, 2, 5),
    "normal": (3, 3, 7),
    "hard": (5, 3, 10),
}

PUBLIC_FIELDS = {
    "question_id",
    "difficulty",
    "title",
    "description",
    "input_description",
    "output_description",
    "constraints",
    "starter_code",
    "public_tests",
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def verify_baseline(cursor) -> dict:
    cursor.execute("""
        SELECT
            current_database() AS database_name,
            current_user AS database_user
    """)

    target = cursor.fetchone()

    require(
        target["database_name"] == DB_CONFIG["dbname"]
        and target["database_user"] == DB_CONFIG["user"],
        "Invalid test database",
    )

    cursor.execute("""
        SELECT game_id, status, rules
        FROM public.games
        WHERE slug = 'code-challenge'
    """)

    game = cursor.fetchone()

    require(game is not None, "Coding game missing")
    require(game["status"] == "DRAFT", "Game must be DRAFT")

    cursor.execute("""
        SELECT
            COUNT(*) AS total,
            COUNT(*) FILTER (
                WHERE status = 'DRAFT'
            ) AS draft_count
        FROM public.game_questions
        WHERE game_id = %s
    """, (game["game_id"],))

    counts = cursor.fetchone()

    require(
        counts["total"] == 2000
        and counts["draft_count"] == 2000,
        "Expected 2000 DRAFT problems",
    )

    return dict(game)


def verify_unavailable(cursor) -> None:
    for difficulty in DIFFICULTIES:
        result = repo.select_random_problem(
            cursor,
            difficulty,
        )

        require(
            result is None,
            f"Unpublished problem exposed: {difficulty}",
        )


def verify_selection(
    cursor,
    game: dict,
    difficulty: str,
) -> None:
    level, public_count, hidden_count = DIFFICULTIES[difficulty]

    # 난이도별로 20회 반복 조회
    for _ in range(20):
        selected = service.prepare_match_problem(
            cursor,
            difficulty,
        )

        require(
            selected["game_id"] == game["game_id"],
            "Unexpected game ID",
        )

        snapshot = selected["rules_snapshot"]
        problem = snapshot["problem"]

        require(
            snapshot["rules"] == game["rules"]["coding_battle"],
            "Game rules mismatch",
        )

        require(
            problem["difficulty"] == level,
            "Incorrect difficulty",
        )

        require(
            len(problem["public_payload"]["public_tests"])
            == public_count,
            "Invalid public test count",
        )

        require(
            len(problem["answer_key"]["hidden_tests"])
            == hidden_count,
            "Invalid hidden test count",
        )

        # 실제 원본 문제와 스냅샷 일치 여부
        cursor.execute("""
            SELECT
                question_id,
                difficulty,
                prompt,
                public_payload,
                answer_key,
                judge_config,
                status
            FROM public.game_questions
            WHERE question_id = %s
              AND game_id = %s
        """, (
            problem["question_id"],
            game["game_id"],
        ))

        original = dict(cursor.fetchone())

        require(
            original.pop("status") == "PUBLISHED",
            "Unpublished question selected",
        )

        require(
            original == problem,
            "Problem snapshot mismatch",
        )

        # 클라이언트에 전달 가능한 공개 필드만 검증
        public = service.build_public_problem(
            snapshot,
        ).model_dump()

        require(
            set(public) == PUBLIC_FIELDS,
            "Unexpected public response fields",
        )

        require(
            public["difficulty"] == difficulty,
            "Public difficulty mismatch",
        )

        require(
            public["question_id"] == problem["question_id"],
            "Public question ID mismatch",
        )

        expected_tests = [
            {
                "input": case["input"],
                "output": case["output"],
            }
            for case in problem["public_payload"]["public_tests"]
        ]

        require(
            public["public_tests"] == expected_tests,
            "Invalid public test response",
        )


def main() -> None:
    password = getpass("Docker PostgreSQL password: ")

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
                game_id = game["game_id"]

                print("PASS 01: TEST_DATABASE_BASELINE")

                # 게임과 문제 모두 비공개
                verify_unavailable(cursor)

                print("PASS 02: DRAFT_GAME_AND_PROBLEMS")

                # 게임만 공개
                cursor.execute("""
                    UPDATE public.games
                    SET status = 'PUBLISHED'
                    WHERE game_id = %s
                """, (game_id,))

                verify_unavailable(cursor)

                print("PASS 03: DRAFT_PROBLEMS_BLOCKED")

                # 문제만 공개
                cursor.execute("""
                    UPDATE public.games
                    SET status = 'DRAFT'
                    WHERE game_id = %s
                """, (game_id,))

                cursor.execute("""
                    UPDATE public.game_questions
                    SET status = 'PUBLISHED'
                    WHERE game_id = %s
                """, (game_id,))

                verify_unavailable(cursor)

                print("PASS 04: DRAFT_GAME_BLOCKED")

                # 게임과 문제 모두 임시 공개
                cursor.execute("""
                    UPDATE public.games
                    SET status = 'PUBLISHED'
                    WHERE game_id = %s
                """, (game_id,))

                for index, difficulty in enumerate(
                    DIFFICULTIES,
                    start=5,
                ):
                    verify_selection(
                        cursor,
                        game,
                        difficulty,
                    )

                    print(
                        f"PASS {index:02}: "
                        f"{difficulty.upper()} SELECTION 20/20"
                    )

        finally:
            # 성공·실패에 관계없이 변경사항 원복
            conn.rollback()

        try:
            with conn.cursor(
                cursor_factory=RealDictCursor,
            ) as cursor:

                verify_baseline(cursor)

                print("PASS 08: DRAFT_STATUS_RESTORED")

        finally:
            conn.rollback()

    print("=" * 50)
    print("CODING BATTLE DB INTEGRATION: 8/8 PASS")
    print("Random selections: 60/60 PASS")
    print("Database changes: 0")
    print("=" * 50)


if __name__ == "__main__":
    try:
        main()

    except (psycopg2.Error, RuntimeError, ValueError) as error:
        raise SystemExit(
            f"INTEGRATION TEST FAILED: {error}"
        )