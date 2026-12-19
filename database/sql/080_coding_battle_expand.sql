-- Issue #271: Coding Battle schema expansion
-- PostgreSQL 18
-- Explicit target database and user required
-- Existing GameZone tables: 7 -> 7

BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL search_path = public, pg_catalog;

-- 1. 대상 DB 및 기존 데이터 검증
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

    -- 검증 및 마이그레이션 중 동시 데이터 변경 방지
    LOCK TABLE
        public.games,
        public.game_questions,
        public.game_matches,
        public.game_match_players,
        public.game_attempts,
        public.game_events
    IN ACCESS EXCLUSIVE MODE;

    -- 기존 GameZone 테이블 수 검증
    IF (
        SELECT COUNT(*)
        FROM pg_tables
        WHERE schemaname = 'public'
          AND (
              tablename = 'games'
              OR tablename ~ '^game_'
          )
    ) <> 7 THEN
        RAISE EXCEPTION 'Expected 7 GameZone tables';
    END IF;

    -- 기존 코딩 챌린지 설정 검증
    SELECT game_id
    INTO v_game_id
    FROM public.games
    WHERE slug = 'code-challenge'
      AND category_code = 'PYTHON'
      AND game_type = 'CODE'
      AND status = 'DRAFT'
      AND supported_modes = ARRAY['SOLO']::TEXT[]
      AND NOT (rules ? 'coding_battle')
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Unexpected coding challenge state';
    END IF;

    -- 기존 코딩 챌린지 데이터 보호
    IF EXISTS (
        SELECT 1
        FROM public.game_questions
        WHERE game_id = v_game_id
    ) OR EXISTS (
        SELECT 1
        FROM public.game_matches
        WHERE game_id = v_game_id
    ) OR EXISTS (
        SELECT 1
        FROM public.game_events
        WHERE game_id = v_game_id
    ) THEN
        RAISE EXCEPTION 'Existing coding challenge data found';
    END IF;

    RAISE NOTICE 'PASS: MIGRATION_TARGET_VERIFIED';
    RAISE NOTICE 'PASS: EXISTING_SCHEMA_VERIFIED';
    RAISE NOTICE 'PASS: NO_EXISTING_BATTLE_DATA';
END;
$$;

-- 2. 기존 게임의 DUEL 모드 추가
UPDATE public.games
SET
    supported_modes = array_append(supported_modes, 'DUEL'),

    rules = rules || '{
        "coding_battle": {
            "language": "python",
            "mode": "DUEL",
            "max_players": 2,
            "max_submissions": 3,
            "countdown_seconds": 3,
            "difficulties": {
                "easy": {
                    "difficulty": 1,
                    "duration_seconds": 180,
                    "public_tests": 2,
                    "hidden_tests": 5
                },
                "normal": {
                    "difficulty": 3,
                    "duration_seconds": 300,
                    "public_tests": 3,
                    "hidden_tests": 7
                },
                "hard": {
                    "difficulty": 5,
                    "duration_seconds": 600,
                    "public_tests": 3,
                    "hidden_tests": 10
                }
            }
        }
    }'::JSONB,

    updated_at = NOW()

WHERE slug = 'code-challenge';

-- 3. 경기 테이블 확장
ALTER TABLE public.game_matches
    ADD COLUMN question_id BIGINT,
    ADD COLUMN deadline_at TIMESTAMPTZ,
    ADD COLUMN winner_member_id BIGINT,
    ADD COLUMN finish_reason VARCHAR(30),
    ADD COLUMN rules_snapshot JSONB;

-- 다른 게임에 속한 문제 출제 방지
ALTER TABLE public.game_questions
    ADD CONSTRAINT uq_game_questions_game_question_271
    UNIQUE (game_id, question_id);

ALTER TABLE public.game_matches
    ADD CONSTRAINT fk_game_matches_question_271
    FOREIGN KEY (game_id, question_id)
    REFERENCES public.game_questions(game_id, question_id);

-- 경기 참가자만 승자로 등록 가능
ALTER TABLE public.game_matches
    ADD CONSTRAINT fk_game_matches_winner_271
    FOREIGN KEY (match_id, winner_member_id)
    REFERENCES public.game_match_players(match_id, member_id);

-- 경기 시작 및 마감 시각 검증
ALTER TABLE public.game_matches
    ADD CONSTRAINT chk_game_matches_deadline_271
    CHECK (
        deadline_at IS NULL
        OR (
            started_at IS NOT NULL
            AND deadline_at > started_at
        )
    );

-- 스냅샷은 JSON 객체만 허용
ALTER TABLE public.game_matches
    ADD CONSTRAINT chk_game_matches_snapshot_271
    CHECK (
        rules_snapshot IS NULL
        OR jsonb_typeof(rules_snapshot) = 'object'
    );

-- 경기 종료 사유 검증
ALTER TABLE public.game_matches
    ADD CONSTRAINT chk_game_matches_finish_reason_271
    CHECK (
        finish_reason IS NULL
        OR finish_reason IN (
            'ACCEPTED',
            'TIMEOUT',
            'BOTH_EXHAUSTED',
            'FORFEIT',
            'DISCONNECT',
            'VOID',
            'CANCELLED'
        )
    );

-- 승자 및 종료 사유의 일관성 검증
ALTER TABLE public.game_matches
    ADD CONSTRAINT chk_game_matches_winner_271
    CHECK (
        CASE
            WHEN finish_reason IS NULL
                THEN winner_member_id IS NULL

            WHEN finish_reason IN (
                'ACCEPTED',
                'FORFEIT',
                'DISCONNECT'
            )
                THEN winner_member_id IS NOT NULL

            ELSE winner_member_id IS NULL
        END
    );

-- 4. 제출 기록 테이블 확장
ALTER TABLE public.game_attempts
    ADD COLUMN judge_status VARCHAR(30),
    ADD COLUMN accepted_seq BIGINT;

ALTER TABLE public.game_attempts
    ADD CONSTRAINT chk_game_attempts_judge_fields_271
    CHECK (
        (
            judge_status IS NULL
            AND accepted_seq IS NULL
        )
        OR (
            judge_status IS NOT NULL
            AND accepted_seq IS NOT NULL
            AND accepted_seq > 0
            AND question_id IS NOT NULL

            AND CASE
                WHEN judge_status = 'ACCEPTED'
                    THEN is_correct IS TRUE

                WHEN judge_status IN (
                    'WRONG_ANSWER',
                    'SYNTAX_ERROR',
                    'RUNTIME_ERROR',
                    'TIME_LIMIT',
                    'MEMORY_LIMIT',
                    'OUTPUT_LIMIT'
                )
                    THEN is_correct IS FALSE

                WHEN judge_status IN (
                    'QUEUED',
                    'RUNNING',
                    'SYSTEM_ERROR',
                    'CANCELLED'
                )
                    THEN is_correct IS NULL

                ELSE FALSE
            END
        )
    );

-- 5. 제출 순서 및 동시 채점 방지
CREATE UNIQUE INDEX uq_game_attempts_accepted_seq_271
ON public.game_attempts (match_id, accepted_seq)
WHERE accepted_seq IS NOT NULL;

CREATE UNIQUE INDEX uq_game_attempts_pending_271
ON public.game_attempts (match_id, member_id)
WHERE judge_status IN ('QUEUED', 'RUNNING');

-- 6. 코딩 배틀 경기 무결성 검증
CREATE FUNCTION public.fn_validate_coding_battle_match_271()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    v_slug TEXT;
    v_question public.game_questions%ROWTYPE;
    v_new_snapshot BOOLEAN;
BEGIN
    -- 이미 출제된 문제와 규칙의 변경 방지
    IF TG_OP = 'UPDATE' THEN
        IF OLD.question_id IS NOT NULL THEN
            IF ROW(
                NEW.game_id,
                NEW.game_mode,
                NEW.question_id,
                NEW.rules_snapshot
            ) IS DISTINCT FROM ROW(
                OLD.game_id,
                OLD.game_mode,
                OLD.question_id,
                OLD.rules_snapshot
            ) THEN
                RAISE EXCEPTION 'Match snapshot is immutable'
                    USING ERRCODE = '23514';
            END IF;
        END IF;
    END IF;

    SELECT slug
    INTO v_slug
    FROM public.games
    WHERE game_id = NEW.game_id;

    -- 기존 다른 게임과 SOLO 모드는 영향받지 않음
    IF v_slug IS DISTINCT FROM 'code-challenge'
       OR NEW.game_mode <> 'DUEL' THEN
        RETURN NEW;
    END IF;

    IF NEW.question_id IS NULL
       OR NEW.event_id IS NOT NULL
       OR NEW.max_players <> 2
       OR jsonb_typeof(NEW.rules_snapshot)
            IS DISTINCT FROM 'object'
       OR jsonb_typeof(NEW.rules_snapshot->'rules')
            IS DISTINCT FROM 'object'
       OR jsonb_typeof(NEW.rules_snapshot->'problem')
            IS DISTINCT FROM 'object' THEN

        RAISE EXCEPTION 'Invalid coding battle configuration'
            USING ERRCODE = '23514';
    END IF;

    -- 신규 경기의 문제 스냅샷을 원본과 비교
    IF TG_OP = 'INSERT' THEN
        v_new_snapshot := TRUE;
    ELSE
        v_new_snapshot := OLD.question_id IS NULL;
    END IF;

    IF v_new_snapshot THEN
        SELECT *
        INTO v_question
        FROM public.game_questions
        WHERE question_id = NEW.question_id
          AND game_id = NEW.game_id
        FOR SHARE;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'Coding question not found'
                USING ERRCODE = '23503';
        END IF;

        IF v_question.question_type <> 'CODE'
           OR v_question.category_code <> 'PYTHON'
           OR v_question.status <> 'PUBLISHED'
           OR v_question.difficulty NOT IN (1, 3, 5)
           OR v_question.answer_key IS NULL
           OR v_question.judge_config IS NULL THEN

            RAISE EXCEPTION 'Invalid coding question'
                USING ERRCODE = '23514';
        END IF;

        IF NEW.rules_snapshot->'problem'
           IS DISTINCT FROM jsonb_build_object(
               'question_id', v_question.question_id,
               'difficulty', v_question.difficulty,
               'prompt', v_question.prompt,
               'public_payload', v_question.public_payload,
               'answer_key', v_question.answer_key,
               'judge_config', v_question.judge_config
           ) THEN

            RAISE EXCEPTION 'Question snapshot mismatch'
                USING ERRCODE = '23514';
        END IF;
    END IF;

    -- 경기 상태별 필수 필드 검증
    IF NOT COALESCE(
        CASE NEW.status
            WHEN 'WAITING' THEN
                NEW.started_at IS NULL
                AND NEW.deadline_at IS NULL
                AND NEW.finished_at IS NULL
                AND NEW.finish_reason IS NULL

            WHEN 'RUNNING' THEN
                NEW.started_at IS NOT NULL
                AND NEW.deadline_at IS NOT NULL
                AND NEW.finished_at IS NULL
                AND NEW.finish_reason IS NULL

            WHEN 'FINISHED' THEN
                NEW.started_at IS NOT NULL
                AND NEW.deadline_at IS NOT NULL
                AND NEW.finished_at IS NOT NULL
                AND NEW.finish_reason IN (
                    'ACCEPTED',
                    'TIMEOUT',
                    'BOTH_EXHAUSTED',
                    'FORFEIT',
                    'DISCONNECT'
                )

            WHEN 'CANCELLED' THEN
                (
                    NEW.finish_reason = 'CANCELLED'
                    AND NEW.started_at IS NULL
                    AND NEW.deadline_at IS NULL
                    AND NEW.finished_at IS NULL
                )
                OR (
                    NEW.finish_reason = 'VOID'
                    AND NEW.started_at IS NOT NULL
                    AND NEW.deadline_at IS NOT NULL
                    AND NEW.finished_at IS NOT NULL
                )

            ELSE FALSE
        END,
        FALSE
    ) THEN
        RAISE EXCEPTION 'Invalid coding battle match state'
            USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_validate_coding_battle_match_271
BEFORE INSERT OR UPDATE
ON public.game_matches
FOR EACH ROW
EXECUTE FUNCTION public.fn_validate_coding_battle_match_271();

-- 7. 제출 문제 및 채점 기록 검증
CREATE FUNCTION public.fn_validate_coding_battle_attempt_271()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    v_question_id BIGINT;
BEGIN
    SELECT question_id
    INTO v_question_id
    FROM public.game_matches
    WHERE match_id = NEW.match_id
    FOR SHARE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Match not found'
            USING ERRCODE = '23503';
    END IF;

    -- 배틀 경기는 실제 출제된 문제만 제출 가능
    IF v_question_id IS NOT NULL THEN
        IF NEW.question_id IS DISTINCT FROM v_question_id
           OR NEW.judge_status IS NULL THEN

            RAISE EXCEPTION 'Submission question mismatch'
                USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.judge_status IS NOT NULL THEN
        RAISE EXCEPTION 'Judge requires assigned question'
            USING ERRCODE = '23514';
    END IF;

    IF TG_OP = 'UPDATE' THEN
        IF OLD.judge_status IS NOT NULL THEN

            -- 제출 식별 정보는 수정 불가
            IF ROW(
                NEW.match_id,
                NEW.member_id,
                NEW.question_id,
                NEW.attempt_no,
                NEW.request_id,
                NEW.accepted_seq,
                NEW.submitted_at,
                NEW.submission->'source_code'
            ) IS DISTINCT FROM ROW(
                OLD.match_id,
                OLD.member_id,
                OLD.question_id,
                OLD.attempt_no,
                OLD.request_id,
                OLD.accepted_seq,
                OLD.submitted_at,
                OLD.submission->'source_code'
            ) THEN

                RAISE EXCEPTION 'Submission identity is immutable'
                    USING ERRCODE = '23514';
            END IF;

            IF NEW.judge_status IS NULL THEN
                RAISE EXCEPTION 'Judge status cannot be removed'
                    USING ERRCODE = '23514';
            END IF;

            -- 확정된 채점 결과의 재수정 방지
            IF OLD.judge_status NOT IN ('QUEUED', 'RUNNING')
               AND NEW IS DISTINCT FROM OLD THEN

                RAISE EXCEPTION 'Finalized submission is immutable'
                    USING ERRCODE = '23514';
            END IF;

            IF OLD.judge_status = 'RUNNING'
               AND NEW.judge_status = 'QUEUED' THEN

                RAISE EXCEPTION 'Invalid judge state transition'
                    USING ERRCODE = '23514';
            END IF;
        END IF;
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_validate_coding_battle_attempt_271
BEFORE INSERT OR UPDATE
ON public.game_attempts
FOR EACH ROW
EXECUTE FUNCTION public.fn_validate_coding_battle_attempt_271();

-- 8. 최종 구조 검증
DO $$
BEGIN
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

    IF NOT EXISTS (
        SELECT 1
        FROM public.games
        WHERE slug = 'code-challenge'
          AND supported_modes = ARRAY['SOLO', 'DUEL']::TEXT[]
          AND rules ? 'coding_battle'
    ) THEN
        RAISE EXCEPTION 'Game configuration update failed';
    END IF;

    RAISE NOTICE 'PASS: GAMEZONE_TABLE_COUNT_7';
    RAISE NOTICE 'PASS: EXISTING_GAME_REUSED';
    RAISE NOTICE 'PASS: CODING_BATTLE_SCHEMA_EXPANDED';
END;
$$;

COMMIT;