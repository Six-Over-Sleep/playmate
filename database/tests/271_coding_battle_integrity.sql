-- Issue #271: Coding Battle integrity tests
-- PostgreSQL 18
-- 테스트 종료 후 데이터 롤백

BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$
DECLARE
    v_game_id BIGINT;
    v_question_id BIGINT;
    v_other_question_id BIGINT;
    v_match_id BIGINT;
    v_attempt_id BIGINT;
    v_solo_match_id BIGINT;

    v_members BIGINT[];
    v_player1 BIGINT;
    v_player2 BIGINT;
    v_cohort_id BIGINT;

    v_rules JSONB;
    v_snapshot JSONB;

    v_request_id UUID := gen_random_uuid();

    v_start TIMESTAMPTZ :=
        clock_timestamp() - INTERVAL '10 seconds';

    v_pass INTEGER := 0;

BEGIN
    -- ========================================
    -- 0. 테스트 환경 검증
    -- ========================================

    IF current_database() <> 'playmate_battle_271'
       OR current_user <> 'playmate_restore' THEN
        RAISE EXCEPTION 'Isolated test database only';
    END IF;

    SELECT
        game_id,
        rules->'coding_battle'
    INTO
        v_game_id,
        v_rules
    FROM public.games
    WHERE slug = 'code-challenge';

    IF v_game_id IS NULL OR v_rules IS NULL THEN
        RAISE EXCEPTION 'Coding battle configuration missing';
    END IF;

    -- 기존 테스트 DB 회원 2명을 활용
    SELECT ARRAY_AGG(member_id ORDER BY member_id)
    INTO v_members
    FROM (
        SELECT member_id
        FROM public.members
        ORDER BY member_id
        LIMIT 2
    ) AS members;

    SELECT MIN(cohort_id)
    INTO v_cohort_id
    FROM public.cohorts;

    IF COALESCE(cardinality(v_members), 0) < 2
       OR v_cohort_id IS NULL THEN
        RAISE EXCEPTION
            'Test requires two members and one cohort';
    END IF;

    v_player1 := v_members[1];
    v_player2 := v_members[2];

    -- ========================================
    -- 1. 테스트 문제 생성
    -- ========================================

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
    VALUES (
        v_game_id,
        'PYTHON',
        'CODE',
        1,
        'Issue 271 integrity test question',
        '{
            "title": "두 정수의 합",
            "public_tests": [
                {"input": "3 5", "output": "8"},
                {"input": "-2 7", "output": "5"}
            ]
        }'::JSONB,
        '{
            "solution": "a,b=map(int,input().split());print(a+b)",
            "hidden_tests": [
                {"input": "0 0", "output": "0"},
                {"input": "1 1", "output": "2"},
                {"input": "-1 -1", "output": "-2"},
                {"input": "1000 -1000", "output": "0"},
                {"input": "1000 1000", "output": "2000"}
            ]
        }'::JSONB,
        '{
            "language": "python",
            "cpu_time_limit": 3,
            "memory_limit_kb": 131072
        }'::JSONB,
        NOW(),
        'PUBLISHED'
    )
    RETURNING question_id INTO v_question_id;

    -- 제출 문제 불일치 검증용 문제
    INSERT INTO public.game_questions (
        game_id,
        category_code,
        question_type,
        difficulty,
        prompt
    )
    VALUES (
        v_game_id,
        'PYTHON',
        'CODE',
        1,
        'Issue 271 different question'
    )
    RETURNING question_id INTO v_other_question_id;

    SELECT jsonb_build_object(
        'rules', v_rules,
        'problem', jsonb_build_object(
            'question_id', question_id,
            'difficulty', difficulty,
            'prompt', prompt,
            'public_payload', public_payload,
            'answer_key', answer_key,
            'judge_config', judge_config
        )
    )
    INTO v_snapshot
    FROM public.game_questions
    WHERE question_id = v_question_id;

    v_pass := v_pass + 1;
    RAISE NOTICE 'PASS 01: QUESTION_CREATED';

    -- ========================================
    -- 2. 정상 경기 생성
    -- ========================================

    INSERT INTO public.game_matches (
        game_id,
        game_mode,
        host_member_id,
        status,
        max_players,
        question_id,
        rules_snapshot
    )
    VALUES (
        v_game_id,
        'DUEL',
        v_player1,
        'WAITING',
        2,
        v_question_id,
        v_snapshot
    )
    RETURNING match_id INTO v_match_id;

    v_pass := v_pass + 1;
    RAISE NOTICE 'PASS 02: MATCH_CREATED';

    -- ========================================
    -- 3. 참가자 등록 및 경기 시작
    -- ========================================

    INSERT INTO public.game_match_players (
        match_id,
        member_id,
        cohort_id,
        player_status
    )
    VALUES
        (v_match_id, v_player1, v_cohort_id, 'READY'),
        (v_match_id, v_player2, v_cohort_id, 'READY');

    UPDATE public.game_matches
    SET
        status = 'RUNNING',
        started_at = v_start,
        deadline_at = v_start + INTERVAL '180 seconds'
    WHERE match_id = v_match_id;

    v_pass := v_pass + 1;
    RAISE NOTICE 'PASS 03: MATCH_STARTED';

    -- ========================================
    -- 4. 정상 코드 제출
    -- ========================================

    INSERT INTO public.game_attempts (
        match_id,
        member_id,
        question_id,
        attempt_no,
        request_id,
        submission,
        judge_status,
        accepted_seq
    )
    VALUES (
        v_match_id,
        v_player1,
        v_question_id,
        1,
        v_request_id,
        '{"source_code":"print(8)","language":"python"}',
        'QUEUED',
        1
    )
    RETURNING attempt_id INTO v_attempt_id;

    v_pass := v_pass + 1;
    RAISE NOTICE 'PASS 04: SUBMISSION_CREATED';

    -- ========================================
    -- 5. 동일 사용자 동시 채점 차단
    -- ========================================

    BEGIN
        INSERT INTO public.game_attempts (
            match_id,
            member_id,
            question_id,
            attempt_no,
            request_id,
            judge_status,
            accepted_seq
        )
        VALUES (
            v_match_id,
            v_player1,
            v_question_id,
            2,
            gen_random_uuid(),
            'QUEUED',
            2
        );

        RAISE EXCEPTION 'FAIL: Duplicate pending attempt';

    EXCEPTION
        WHEN unique_violation THEN
            v_pass := v_pass + 1;
            RAISE NOTICE 'PASS 05: DUPLICATE_PENDING_BLOCKED';
    END;

    -- ========================================
    -- 6. 다른 문제 제출 차단
    -- ========================================

    BEGIN
        INSERT INTO public.game_attempts (
            match_id,
            member_id,
            question_id,
            attempt_no,
            request_id,
            judge_status,
            accepted_seq
        )
        VALUES (
            v_match_id,
            v_player2,
            v_other_question_id,
            1,
            gen_random_uuid(),
            'QUEUED',
            2
        );

        RAISE EXCEPTION 'FAIL: Different question accepted';

    EXCEPTION
        WHEN check_violation THEN
            v_pass := v_pass + 1;
            RAISE NOTICE 'PASS 06: WRONG_QUESTION_BLOCKED';
    END;

    -- ========================================
    -- 7. 채점 상태와 정답 여부 불일치 차단
    -- ========================================

    BEGIN
        UPDATE public.game_attempts
        SET
            judge_status = 'ACCEPTED',
            is_correct = FALSE
        WHERE attempt_id = v_attempt_id;

        RAISE EXCEPTION 'FAIL: Invalid judge result';

    EXCEPTION
        WHEN check_violation THEN
            v_pass := v_pass + 1;
            RAISE NOTICE 'PASS 07: INVALID_VERDICT_BLOCKED';
    END;

    -- ========================================
    -- 8. 경기 전체 접수 순서 중복 차단
    -- ========================================

    BEGIN
        INSERT INTO public.game_attempts (
            match_id,
            member_id,
            question_id,
            attempt_no,
            request_id,
            judge_status,
            accepted_seq
        )
        VALUES (
            v_match_id,
            v_player2,
            v_question_id,
            1,
            gen_random_uuid(),
            'QUEUED',
            1
        );

        RAISE EXCEPTION 'FAIL: Duplicate accepted sequence';

    EXCEPTION
        WHEN unique_violation THEN
            v_pass := v_pass + 1;
            RAISE NOTICE 'PASS 08: DUPLICATE_SEQUENCE_BLOCKED';
    END;

    -- ========================================
    -- 9. 잘못된 경기 마감 시간 차단
    -- ========================================

    BEGIN
        UPDATE public.game_matches
        SET deadline_at = started_at
        WHERE match_id = v_match_id;

        RAISE EXCEPTION 'FAIL: Invalid deadline';

    EXCEPTION
        WHEN check_violation THEN
            v_pass := v_pass + 1;
            RAISE NOTICE 'PASS 09: INVALID_DEADLINE_BLOCKED';
    END;

    -- ========================================
    -- 10. 출제 문제 스냅샷 수정 차단
    -- ========================================

    BEGIN
        UPDATE public.game_matches
        SET rules_snapshot = rules_snapshot
            || '{"modified":true}'::JSONB
        WHERE match_id = v_match_id;

        RAISE EXCEPTION 'FAIL: Snapshot changed';

    EXCEPTION
        WHEN check_violation THEN
            v_pass := v_pass + 1;
            RAISE NOTICE 'PASS 10: SNAPSHOT_CHANGE_BLOCKED';
    END;

    -- ========================================
    -- 11. 정상 채점 상태 변경
    -- ========================================

    UPDATE public.game_attempts
    SET judge_status = 'RUNNING'
    WHERE attempt_id = v_attempt_id;

    UPDATE public.game_attempts
    SET
        judge_status = 'ACCEPTED',
        is_correct = TRUE,
        points_awarded = 10,
        elapsed_ms = 20
    WHERE attempt_id = v_attempt_id;

    v_pass := v_pass + 1;
    RAISE NOTICE 'PASS 11: JUDGE_RESULT_SAVED';

    -- ========================================
    -- 12. 확정 채점 결과 수정 차단
    -- ========================================

    BEGIN
        UPDATE public.game_attempts
        SET
            judge_status = 'WRONG_ANSWER',
            is_correct = FALSE
        WHERE attempt_id = v_attempt_id;

        RAISE EXCEPTION 'FAIL: Finalized result changed';

    EXCEPTION
        WHEN check_violation THEN
            v_pass := v_pass + 1;
            RAISE NOTICE 'PASS 12: FINALIZED_RESULT_PROTECTED';
    END;

    -- ========================================
    -- 13. 참가자가 아닌 사용자의 승리 차단
    -- ========================================

    BEGIN
        UPDATE public.game_matches
        SET
            status = 'FINISHED',
            finished_at = clock_timestamp(),
            finish_reason = 'ACCEPTED',
            winner_member_id = CASE
                WHEN 0 IN (v_player1, v_player2)
                    THEN -1
                ELSE 0
            END
        WHERE match_id = v_match_id;

        RAISE EXCEPTION 'FAIL: Invalid winner';

    EXCEPTION
        WHEN foreign_key_violation THEN
            v_pass := v_pass + 1;
            RAISE NOTICE 'PASS 13: INVALID_WINNER_BLOCKED';
    END;

    -- ========================================
    -- 14. 종료 사유 없이 경기 종료 차단
    -- ========================================

    BEGIN
        UPDATE public.game_matches
        SET
            status = 'FINISHED',
            finished_at = clock_timestamp()
        WHERE match_id = v_match_id;

        RAISE EXCEPTION 'FAIL: Missing finish reason';

    EXCEPTION
        WHEN check_violation THEN
            v_pass := v_pass + 1;
            RAISE NOTICE 'PASS 14: INVALID_FINISH_BLOCKED';
    END;

    -- ========================================
    -- 15. 정상 경기 결과 저장
    -- ========================================

    UPDATE public.game_matches
    SET
        status = 'FINISHED',
        finished_at = clock_timestamp(),
        finish_reason = 'ACCEPTED',
        winner_member_id = v_player1
    WHERE match_id = v_match_id;

    UPDATE public.game_match_players
    SET
        player_status = 'FINISHED',
        score = CASE
            WHEN member_id = v_player1 THEN 1
            ELSE 0
        END,
        is_valid = TRUE,
        finalized_at = clock_timestamp()
    WHERE match_id = v_match_id;

    IF NOT EXISTS (
        SELECT 1
        FROM public.game_matches
        WHERE match_id = v_match_id
          AND status = 'FINISHED'
          AND winner_member_id = v_player1
    ) THEN
        RAISE EXCEPTION 'FAIL: Match result missing';
    END IF;

    v_pass := v_pass + 1;
    RAISE NOTICE 'PASS 15: MATCH_RESULT_SAVED';

    -- ========================================
    -- 16. 기존 SOLO 모드 호환성 검증
    -- ========================================

    INSERT INTO public.game_matches (
        game_id,
        game_mode,
        host_member_id,
        status,
        max_players
    )
    VALUES (
        v_game_id,
        'SOLO',
        v_player1,
        'WAITING',
        1
    )
    RETURNING match_id INTO v_solo_match_id;

    IF v_solo_match_id IS NULL THEN
        RAISE EXCEPTION 'FAIL: SOLO compatibility';
    END IF;

    v_pass := v_pass + 1;
    RAISE NOTICE 'PASS 16: LEGACY_SOLO_COMPATIBLE';

    -- ========================================
    -- 17. 기존 테이블 수 유지
    -- ========================================

    IF (
        SELECT COUNT(*)
        FROM pg_tables
        WHERE schemaname = 'public'
          AND (
              tablename = 'games'
              OR tablename ~ '^game_'
          )
    ) <> 7 THEN
        RAISE EXCEPTION 'FAIL: GameZone table count';
    END IF;

    v_pass := v_pass + 1;
    RAISE NOTICE 'PASS 17: GAMEZONE_TABLE_COUNT_7';

    -- 최종 결과
    IF v_pass <> 17 THEN
        RAISE EXCEPTION 'Unexpected test count: %', v_pass;
    END IF;

    RAISE NOTICE '========================================';
    RAISE NOTICE 'CODING BATTLE INTEGRITY: %/17 PASS', v_pass;
    RAISE NOTICE '========================================';

END;
$$;

-- 테스트용 문제, 경기, 참가자, 제출 데이터 제거
ROLLBACK;