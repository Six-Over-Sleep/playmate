-- Issue #271: Coding Battle data verification
-- PostgreSQL 18 / Read-only

BEGIN TRANSACTION READ ONLY;

SET LOCAL statement_timeout = '60s';

DO $$
DECLARE
    v_game_id BIGINT;
BEGIN
    IF current_database() <> 'playmate_battle_271'
       OR current_user <> 'playmate_restore' THEN
        RAISE EXCEPTION 'Isolated test database only';
    END IF;

    SELECT game_id
    INTO STRICT v_game_id
    FROM public.games
    WHERE slug = 'code-challenge';

    -- 1. 전체 문제 건수
    IF (
        SELECT COUNT(*)
        FROM public.game_questions
        WHERE game_id = v_game_id
    ) <> 2000 THEN
        RAISE EXCEPTION 'Invalid problem count';
    END IF;

    RAISE NOTICE 'PASS 01: PROBLEM_COUNT';

    -- 2. 난이도별 문제 건수
    IF EXISTS (
        SELECT difficulty, expected_count
        FROM (VALUES
            (1, 800),
            (3, 800),
            (5, 400)
        ) AS expected(difficulty, expected_count)

        EXCEPT

        SELECT difficulty, COUNT(*)::INTEGER
        FROM public.game_questions
        WHERE game_id = v_game_id
        GROUP BY difficulty
    ) THEN
        RAISE EXCEPTION 'Invalid difficulty distribution';
    END IF;

    RAISE NOTICE 'PASS 02: DIFFICULTY_DISTRIBUTION';

    -- 3. 문제 코드 중복
    IF EXISTS (
        SELECT public_payload->>'problem_code'
        FROM public.game_questions
        WHERE game_id = v_game_id
        GROUP BY public_payload->>'problem_code'
        HAVING COUNT(*) > 1
            OR public_payload->>'problem_code' IS NULL
    ) THEN
        RAISE EXCEPTION 'Duplicate or missing problem code';
    END IF;

    RAISE NOTICE 'PASS 03: UNIQUE_PROBLEM_CODE';

    -- 4. 문제 제목 중복
    IF EXISTS (
        SELECT public_payload->>'title'
        FROM public.game_questions
        WHERE game_id = v_game_id
        GROUP BY public_payload->>'title'
        HAVING COUNT(*) > 1
            OR public_payload->>'title' IS NULL
    ) THEN
        RAISE EXCEPTION 'Duplicate or missing title';
    END IF;

    RAISE NOTICE 'PASS 04: UNIQUE_PROBLEM_TITLE';

    -- 5. 문제 분류 및 상태
    IF EXISTS (
        SELECT 1
        FROM public.game_questions
        WHERE game_id = v_game_id
          AND (
              category_code <> 'PYTHON'
              OR question_type <> 'CODE'
              OR difficulty NOT IN (1, 3, 5)
              OR status <> 'DRAFT'
          )
    ) THEN
        RAISE EXCEPTION 'Invalid question classification';
    END IF;

    RAISE NOTICE 'PASS 05: QUESTION_CLASSIFICATION';

    -- 6. 공개 테스트 케이스 개수
    IF EXISTS (
        SELECT 1
        FROM public.game_questions
        WHERE game_id = v_game_id
          AND jsonb_array_length(
              public_payload->'public_tests'
          ) IS DISTINCT FROM
              CASE difficulty
                  WHEN 1 THEN 2
                  WHEN 3 THEN 3
                  WHEN 5 THEN 3
              END
    ) THEN
        RAISE EXCEPTION 'Invalid public test count';
    END IF;

    RAISE NOTICE 'PASS 06: PUBLIC_TEST_COUNT';

    -- 7. 비공개 테스트 케이스 개수
    IF EXISTS (
        SELECT 1
        FROM public.game_questions
        WHERE game_id = v_game_id
          AND jsonb_array_length(
              answer_key->'hidden_tests'
          ) IS DISTINCT FROM
              CASE difficulty
                  WHEN 1 THEN 5
                  WHEN 3 THEN 7
                  WHEN 5 THEN 10
              END
    ) THEN
        RAISE EXCEPTION 'Invalid hidden test count';
    END IF;

    RAISE NOTICE 'PASS 07: HIDDEN_TEST_COUNT';

    -- 8. 공개 데이터에 정답 및 비공개 TC 포함 방지
    IF EXISTS (
        SELECT 1
        FROM public.game_questions
        WHERE game_id = v_game_id
          AND public_payload ?| ARRAY[
              'answer_key',
              'hidden_tests',
              'solution',
              'solution_code',
              'explanation',
              'judge_config',
              'test_cases'
          ]
    ) THEN
        RAISE EXCEPTION 'Private data in public payload';
    END IF;

    RAISE NOTICE 'PASS 08: PUBLIC_PAYLOAD_SEPARATION';

    -- 9. 정답 및 해설 존재 여부
    IF EXISTS (
        SELECT 1
        FROM public.game_questions
        WHERE game_id = v_game_id
          AND (
              NULLIF(
                  BTRIM(answer_key->>'solution_code'), ''
              ) IS NULL
              OR NULLIF(
                  BTRIM(answer_key->>'explanation'), ''
              ) IS NULL
              OR answer_updated_at IS NULL
          )
    ) THEN
        RAISE EXCEPTION 'Missing answer or explanation';
    END IF;

    RAISE NOTICE 'PASS 09: ANSWER_COMPLETENESS';

    -- 10. 채점 설정
    IF EXISTS (
        SELECT 1
        FROM public.game_questions
        WHERE game_id = v_game_id
          AND (
              judge_config->>'language'
                  IS DISTINCT FROM 'python'
              OR COALESCE(
                  (judge_config->>'time_limit_ms')::INTEGER,
                  0
              ) <= 0
              OR COALESCE(
                  (judge_config->>'memory_limit_kb')::INTEGER,
                  0
              ) <= 0
          )
    ) THEN
        RAISE EXCEPTION 'Invalid judge configuration';
    END IF;

    RAISE NOTICE 'PASS 10: JUDGE_CONFIGURATION';

    -- 11. 전체 테스트 입력값 중복
    IF EXISTS (
        SELECT 1
        FROM public.game_questions q
        CROSS JOIN LATERAL jsonb_array_elements(
            (q.public_payload->'public_tests')
            || (q.answer_key->'hidden_tests')
        ) AS tc(value)
        WHERE q.game_id = v_game_id
        GROUP BY q.question_id, tc.value->>'input'
        HAVING COUNT(*) > 1
            OR tc.value->>'input' IS NULL
    ) THEN
        RAISE EXCEPTION 'Duplicate or missing test input';
    END IF;

    RAISE NOTICE 'PASS 11: UNIQUE_TEST_INPUT';

    -- 12. 예제 입출력 일치 여부
    IF EXISTS (
        SELECT 1
        FROM public.game_questions q
        WHERE q.game_id = v_game_id
          AND NOT EXISTS (
              SELECT 1
              FROM jsonb_array_elements(
                  q.public_payload->'public_tests'
              ) AS tc(value)
              WHERE tc.value->>'input' =
                    q.public_payload->>'sample_input'
                AND tc.value->>'output' =
                    q.public_payload->>'sample_output'
          )
    ) THEN
        RAISE EXCEPTION 'Sample test mismatch';
    END IF;

    RAISE NOTICE 'PASS 12: SAMPLE_TEST_MATCH';

    -- 13. 기존 GameZone 테이블 수 유지
    IF (
        SELECT COUNT(*)
        FROM pg_tables
        WHERE schemaname = 'public'
          AND (
              tablename = 'games'
              OR tablename ~ '^game_'
          )
    ) <> 7 THEN
        RAISE EXCEPTION 'Unexpected GameZone table count';
    END IF;

    RAISE NOTICE 'PASS 13: GAMEZONE_TABLE_COUNT';

    RAISE NOTICE '========================================';
    RAISE NOTICE 'CODING BATTLE DATA: 13/13 PASS';
    RAISE NOTICE '========================================';
END;
$$;

COMMIT;