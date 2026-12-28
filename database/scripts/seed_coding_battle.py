import argparse
import base64
import csv
import json
import subprocess
from collections import Counter
from pathlib import Path


CONTAINER = "playmate-aiven-restore-176"
DB_NAME = "playmate_battle_271"
DB_USER = "playmate_restore"

# DB 난이도, 대결 시간, 공개 TC, 비공개 TC
DIFFICULTIES = {
    "EASY": (1, 180, 2, 5),
    "MEDIUM": (3, 300, 3, 7),
    "HARD": (5, 600, 3, 10),
}


def load_problems(path: Path) -> list[dict]:
    if not path.is_file():
        raise FileNotFoundError(path)

    problems = []
    seen_codes = set()

    with path.open(
        encoding="utf-8-sig",
        newline="",
    ) as file:

        for row in csv.DictReader(file):
            code = row["problem_code"]
            level = row["difficulty"]

            if code in seen_codes:
                raise ValueError(f"Duplicate problem: {code}")

            seen_codes.add(code)

            difficulty, duration, public_count, hidden_count = (
                DIFFICULTIES[level]
            )

            if row["language"] != "python":
                raise ValueError(f"Invalid language: {code}")

            if row["is_active"].lower() != "false":
                raise ValueError(f"Expected inactive problem: {code}")

            if int(row["game_duration_seconds"]) != duration:
                raise ValueError(f"Invalid duration: {code}")

            cases = json.loads(row["test_cases"])

            public_tests = []
            hidden_tests = []
            seen_inputs = set()

            for case in cases:
                if type(case["is_public"]) is not bool:
                    raise ValueError(f"Invalid TC visibility: {code}")

                if case["input"] in seen_inputs:
                    raise ValueError(f"Duplicate TC input: {code}")

                seen_inputs.add(case["input"])

                test_case = {
                    "case_id": case["case_id"],
                    "input": case["input"],
                    "output": case["expected_output"],
                }

                if case["is_public"]:
                    public_tests.append(test_case)
                else:
                    hidden_tests.append(test_case)

            if len(public_tests) != public_count:
                raise ValueError(f"Invalid public TC count: {code}")

            if len(hidden_tests) != hidden_count:
                raise ValueError(f"Invalid hidden TC count: {code}")

            if not any(
                case["input"] == row["sample_input"]
                and case["output"] == row["sample_output"]
                for case in public_tests
            ):
                raise ValueError(f"Sample mismatch: {code}")

            problems.append({
                "difficulty": difficulty,
                "prompt": row["description"],
                "public_payload": {
                    "problem_code": code,
                    "problem_family": row["problem_family"],
                    "title": row["title"],
                    "category": row["category"],
                    "input_description": row["input_format"],
                    "output_description": row["output_format"],
                    "constraints": row["constraints"],
                    "sample_input": row["sample_input"],
                    "sample_output": row["sample_output"],
                    "starter_code": row["starter_code"],
                    "public_tests": public_tests,
                    "version": int(row["version"]),
                },
                "answer_key": {
                    "solution_code": row["solution_code"],
                    "explanation": row["explanation"],
                    "hidden_tests": hidden_tests,
                },
                "judge_config": {
                    "language": "python",
                    "time_limit_ms": int(row["time_limit_ms"]),
                    "memory_limit_kb": (
                        int(row["memory_limit_mb"]) * 1024
                    ),
                },
            })

    distribution = Counter(
        item["difficulty"] for item in problems
    )

    if distribution != {1: 800, 3: 800, 5: 400}:
        raise ValueError(
            f"Unexpected difficulty distribution: {distribution}"
        )

    return problems


def build_sql(problems: list[dict]) -> str:
    # Base64로 전달하여 SQL 문자열 삽입 및 이스케이프 문제 방지
    payload = base64.b64encode(
        json.dumps(
            problems,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    ).decode("ascii")

    return f"""
BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '120s';

DO $$
BEGIN
    IF current_database() <> 'playmate_battle_271'
       OR current_user <> 'playmate_restore' THEN
        RAISE EXCEPTION 'Isolated test database only';
    END IF;
END;
$$;

-- 적재 중 다른 문제 등록 방지
LOCK TABLE public.game_questions
IN SHARE ROW EXCLUSIVE MODE;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM public.games
        WHERE slug = 'code-challenge'
          AND 'DUEL' = ANY(supported_modes)
          AND status = 'DRAFT'
          AND rules ? 'coding_battle'
    ) THEN
        RAISE EXCEPTION 'Coding battle configuration missing';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM public.game_questions q
        JOIN public.games g ON g.game_id = q.game_id
        WHERE g.slug = 'code-challenge'
    ) THEN
        RAISE EXCEPTION 'Existing problems found. Import aborted';
    END IF;
END;
$$;

INSERT INTO public.game_questions (
    game_id,
    category_code,
    question_type,
    difficulty,
    prompt,
    public_payload,
    answer_key,
    judge_config,
    answer_updated_at,
    status
)
SELECT
    g.game_id,
    'PYTHON',
    'CODE',
    source.difficulty,
    source.prompt,
    source.public_payload,
    source.answer_key,
    source.judge_config,
    NOW(),
    'DRAFT'
FROM jsonb_to_recordset(
    convert_from(
        decode('{payload}', 'base64'),
        'UTF8'
    )::JSONB
) AS source (
    difficulty SMALLINT,
    prompt TEXT,
    public_payload JSONB,
    answer_key JSONB,
    judge_config JSONB
)
CROSS JOIN public.games g
WHERE g.slug = 'code-challenge';

-- 적재 건수 검증 후 커밋
DO $$
DECLARE
    v_count INTEGER;
    v_public BIGINT;
    v_hidden BIGINT;
BEGIN
    SELECT
        COUNT(*),
        SUM(jsonb_array_length(
            q.public_payload->'public_tests'
        )),
        SUM(jsonb_array_length(
            q.answer_key->'hidden_tests'
        ))
    INTO v_count, v_public, v_hidden
    FROM public.game_questions q
    JOIN public.games g ON g.game_id = q.game_id
    WHERE g.slug = 'code-challenge';

    IF v_count IS DISTINCT FROM 2000
       OR v_public IS DISTINCT FROM 5200
       OR v_hidden IS DISTINCT FROM 13600 THEN
        RAISE EXCEPTION 'Problem import validation failed';
    END IF;

    RAISE NOTICE 'PASS: 2000 PROBLEMS';
    RAISE NOTICE 'PASS: 5200 PUBLIC TEST CASES';
    RAISE NOTICE 'PASS: 13600 HIDDEN TEST CASES';
END;
$$;

COMMIT;
"""


def main() -> None:
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--csv",
        required=True,
        type=Path,
    )

    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply to isolated test database",
    )

    args = parser.parse_args()

    problems = load_problems(args.csv)

    print(f"Validated problems: {len(problems)}")

    if not args.apply:
        print("DRY RUN: PASS")
        print("Database changes: 0")
        return

    sql = build_sql(problems)

    subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            CONTAINER,
            "psql",
            "-X",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            DB_USER,
            "-d",
            DB_NAME,
        ],
        input=sql.encode("utf-8"),
        check=True,
    )

    print("IMPORT: PASS")


if __name__ == "__main__":
    try:
        main()

    except (
        OSError,
        ValueError,
        KeyError,
        subprocess.CalledProcessError,
    ) as error:
        raise SystemExit(f"IMPORT FAILED: {error}")