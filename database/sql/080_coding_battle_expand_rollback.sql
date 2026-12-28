-- Issue #271: Coding Battle rollback
-- PostgreSQL 18
-- Explicit target database and user required
-- Existing battle data must not be deleted

BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL search_path = public, pg_catalog;

-- 1. 롤백 안전 검증
DO $$
DECLARE
    v_game_id BIGINT;
BEGIN
    -- 명시적으로 지정된 DB 및 사용자만 허용
    IF current_setting('playmate.migration_080_target', TRUE)
           IS DISTINCT FROM current_database()
       OR current_setting('playmate.migration_080_user', TRUE)
           IS DISTINCT FROM current_user THEN

        RAISE EXCEPTION 'Migration target explicitly required';
    END IF;

    -- 검증 및 롤백 중 신규 데이터 생성 방지
    LOCK TABLE
        public.games,
        public.game_questions,
        public.game_matches,
        public.game_match_players,
        public.game_attempts,
        public.game_events
    IN ACCESS EXCLUSIVE MODE;

    -- 기존 게임 설정 확인
    SELECT game_id
    INTO v_game_id
    FROM public.games
    WHERE slug = 'code-challenge'
      AND status = 'DRAFT'
      AND supported_modes = ARRAY['SOLO', 'DUEL']::TEXT[]
      AND rules ? 'coding_battle'
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Unexpected game configuration';
    END IF;

    -- 기존 데이터가 존재하면 롤백 중단
    IF EXISTS (
        SELECT 1
        FROM public.game_matches
        WHERE game_id = v_game_id
           OR question_id IS NOT NULL
           OR deadline_at IS NOT NULL
           OR winner_member_id IS NOT NULL
           OR finish_reason IS NOT NULL
           OR rules_snapshot IS NOT NULL
    ) OR EXISTS (
        SELECT 1
        FROM public.game_attempts
        WHERE judge_status IS NOT NULL
           OR accepted_seq IS NOT NULL
    ) OR EXISTS (
        SELECT 1
        FROM public.game_questions
        WHERE game_id = v_game_id
    ) OR EXISTS (
        SELECT 1
        FROM public.game_events
        WHERE game_id = v_game_id
    ) THEN
        RAISE EXCEPTION 'Rollback blocked: existing battle data';
    END IF;

    RAISE NOTICE 'PASS: ROLLBACK_TARGET_VERIFIED';
    RAISE NOTICE 'PASS: NO_EXISTING_BATTLE_DATA';
END;
$$;

-- 2. 신규 트리거 및 함수 제거
DROP TRIGGER trg_validate_coding_battle_attempt_271
ON public.game_attempts;

DROP TRIGGER trg_validate_coding_battle_match_271
ON public.game_matches;

DROP FUNCTION public.fn_validate_coding_battle_attempt_271();

DROP FUNCTION public.fn_validate_coding_battle_match_271();

-- 3. 신규 인덱스 제거
DROP INDEX public.uq_game_attempts_pending_271;
DROP INDEX public.uq_game_attempts_accepted_seq_271;

-- 4. 제출 기록 원복
ALTER TABLE public.game_attempts
    DROP CONSTRAINT chk_game_attempts_judge_fields_271,
    DROP COLUMN judge_status,
    DROP COLUMN accepted_seq;

-- 5. 경기 테이블 원복
ALTER TABLE public.game_matches
    DROP CONSTRAINT fk_game_matches_winner_271,
    DROP CONSTRAINT fk_game_matches_question_271,
    DROP CONSTRAINT chk_game_matches_deadline_271,
    DROP CONSTRAINT chk_game_matches_snapshot_271,
    DROP CONSTRAINT chk_game_matches_finish_reason_271,
    DROP CONSTRAINT chk_game_matches_winner_271,
    DROP COLUMN question_id,
    DROP COLUMN deadline_at,
    DROP COLUMN winner_member_id,
    DROP COLUMN finish_reason,
    DROP COLUMN rules_snapshot;

-- 6. 추가 복합키 제거
ALTER TABLE public.game_questions
    DROP CONSTRAINT uq_game_questions_game_question_271;

-- 7. 기존 게임 설정 원복
UPDATE public.games
SET
    supported_modes = array_remove(supported_modes, 'DUEL'),
    rules = rules - 'coding_battle',
    updated_at = NOW()
WHERE slug = 'code-challenge';

-- 8. 최종 검증
DO $$
BEGIN
    -- 기존 테이블 7개 유지
    IF (
        SELECT COUNT(*)
        FROM pg_tables
        WHERE schemaname = 'public'
          AND (
              tablename = 'games'
              OR tablename ~ '^game_'
          )
    ) <> 7 THEN
        RAISE EXCEPTION 'GameZone table count changed';
    END IF;

    -- 기존 게임 설정 복원 여부 확인
    IF NOT EXISTS (
        SELECT 1
        FROM public.games
        WHERE slug = 'code-challenge'
          AND status = 'DRAFT'
          AND supported_modes = ARRAY['SOLO']::TEXT[]
          AND NOT (rules ? 'coding_battle')
    ) THEN
        RAISE EXCEPTION 'Original game configuration not restored';
    END IF;

    -- 신규 컬럼 7개 제거 여부 확인
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND (
              (
                  table_name = 'game_matches'
                  AND column_name IN (
                      'question_id',
                      'deadline_at',
                      'winner_member_id',
                      'finish_reason',
                      'rules_snapshot'
                  )
              )
              OR (
                  table_name = 'game_attempts'
                  AND column_name IN (
                      'judge_status',
                      'accepted_seq'
                  )
              )
          )
    ) THEN
        RAISE EXCEPTION 'Rollback columns still exist';
    END IF;

    RAISE NOTICE 'PASS: GAMEZONE_TABLE_COUNT_7';
    RAISE NOTICE 'PASS: ORIGINAL_GAME_RESTORED';
    RAISE NOTICE 'PASS: EXPANDED_COLUMNS_REMOVED';
    RAISE NOTICE 'PASS: CODING_BATTLE_ROLLBACK';
END;
$$;

COMMIT;