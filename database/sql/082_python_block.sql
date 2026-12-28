-- 082 Code Shuffle(python-block) — 파이썬 코드 블록 배치 게임 — PostgreSQL 18
--
-- 082 적용 전제(최소 계약, 사전 검사 $pre$에서 확인): 000~079 중 GameZone 공용 테이블(033·054~066), XP 정책 표(023·027).
--   082가 직접 쓰는 것만 요구한다: games·game_matches·game_match_players(복합 FK 대상 PK, 경기 CASCADE),
--   members, xp_award_policies·xp_limit_policies(PK). game_questions·game_events·member_xp_history는
--   082 롤백의 이력 차단 검사에 필요해서 요구한다.
--   080(코딩 배틀)·081(LINUX QUEST)은 필요하지 않으며, 적용돼 있어도 함께 동작한다.
-- Backend 서비스 기동 전제(082가 검사하지 않음, 서비스 준비 상태 확인에서 검사): game_attempts(request_id UNIQUE,
--   (match_id, member_id) FK), game_match_players 결과 컬럼과 chk_game_match_players_result,
--   member_xp_history UNIQUE(member_id, event_key), member_levels, member_enrollments·cohorts.
-- PostgreSQL 18 전용(정의 비교 기준). 운영 DB 주 버전은 확인되지 않았으므로 배포 전 필수 확인 사항이다.
--   080 컬럼(game_matches.question_id·deadline_at·rules_snapshot, game_attempts.judge_status)은 사용하지 않는다.
--   Code Shuffle 경기는 game_matches.question_id를 항상 NULL로 둔다(080 트리거의 코딩 배틀 검사 대상이 아님).
-- 기존 테이블·컬럼·제약·트리거·정책 값은 변경하지 않는다. 공용 테이블에는 트리거·ALTER를 추가하지 않는다.
-- 080의 "games + game_* 테이블 7개" 검증에 영향을 주지 않도록 신규 테이블은 game_ 접두사를 쓰지 않는다.
--
-- 추가하는 객체(모두 이 파일이 소유, 소유 표식으로 구분)
--   public.python_block_runs                 경기 1건 = 출제 1회 메타데이터 (game_match_players와 1:1)
--   public.fn_python_block_runs_guard_082()   위 테이블 전용 검증·불변 트리거 함수
--   trg_python_block_runs_guard_082           위 테이블 BEFORE INSERT OR UPDATE 트리거
--   games 1행 'python-block' (DRAFT, SOLO)    rules.migration = '082_python_block'
--   XP 정책 4행  PYTHON_BLOCK_EASY/NORMAL/HARD, PYTHON_BLOCK_DAILY_XP
--
-- 게임 규칙(점수 정책 v1): 최대 제출 3회, RUNNING 중 제출 수 < 3, 정답·마지막 오답은 그 제출까지 센다,
--   포기·시간 초과는 기존 제출 수 유지, CLEARED·FAILED·ABANDONED는 마감 전, EXPIRED는 마감 이후 확정,
--   CLEARED 잔여 시간 = floor((deadline_at - finished_at) ms).
-- XP 상태: PENDING → AWARDED(양수, 일일 한도 부분 지급 포함) | INELIGIBLE(공식 클리어 아님) | DAILY_LIMIT |
--   ALREADY(같은 문제 기지급) | UNAVAILABLE(정책 없음 등) 중 1회 확정. AWARDED 외에는 xp_awarded = 0.
--   XP 원장 event_key 계약: PYTHON_BLOCK:PROBLEM:{problem_id} (문제 버전과 무관하게 문제당 1회), source_id = match_id.
-- 공용 game_matches·game_match_players·game_attempts와의 최종 정합성은 Backend 서비스의 단일 트랜잭션 책임이다.
--
-- 저장 위치 원칙(중복 저장 금지)
--   시작 시각 = game_matches.started_at / 점수·소요 시간·확정 시각 = game_match_players.score·duration_ms·finalized_at
--   python_block_runs에는 점수를 다시 계산할 수 있는 원천 값(remaining_ms_at_clear, attempts_used, time_limit_ms,
--   score_policy_version)과 출제 스냅샷만 둔다.
--
-- 실행 상태 구분
--   최초 적용  : 소유 객체가 하나도 없음 → 생성
--   정상 재실행: 소유 객체 전체가 있고 정의가 일치 → DDL·DML 없이 검증만 (게임 상태·운영자가 조정한 XP 값 유지)
--   불완전 상태: 소유 객체 일부만 있음 → 중단(자동 보수하지 않음)
--   예상 밖 객체: 소유 표식 없는 같은 이름의 테이블·함수·게임 행·XP 정책 → 중단(덮어쓰지 않음)
--   정의 불일치: 소유 표식은 있으나 컬럼·제약·인덱스·트리거·함수 정의가 다름 → 중단
-- 정의 비교는 PostgreSQL 18의 pg_get_*def 출력 기준이다. 다른 주 버전에서는 적용하지 않는다(사전 검사에서 중단).
--
-- content_hash(problem_hash)는 문제 원본 손상·불일치 확인용 SHA-256 값이다. 비밀키가 없으므로
-- DB 쓰기 권한자가 위조할 수 있으며, 암호학적 인증 수단이 아니다.
--
-- 적용: 전체 스크립트를 그대로 실행한다(스크립트가 BEGIN/COMMIT 한다). 운영 반영은 팀 검토 후 진행한다.
-- 서비스 중지는 롤백이 아니라 games.status를 DRAFT/ARCHIVED로 바꾸는 방식으로 한다.
-- 되돌리기: 082_python_block_rollback.sql (기록이 하나라도 있으면 중단)

BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL search_path = public, pg_catalog;

-- 같은 마이그레이션의 동시 실행 직렬화
SELECT pg_advisory_xact_lock(hashtext('playmate.migration.082_python_block'));

-- 1. 최소 전제 계약 검사
DO $pre$
DECLARE
    v_missing TEXT;
BEGIN
    IF current_setting('server_version_num')::INTEGER / 10000 <> 18 THEN
        RAISE EXCEPTION '082 prerequisite: PostgreSQL 18 required (definition checks use PG18 output)';
    END IF;

    SELECT string_agg(t, ', ') INTO v_missing
    FROM unnest(ARRAY['games', 'game_matches', 'game_match_players', 'game_questions', 'game_events',
                      'members', 'xp_award_policies', 'xp_limit_policies', 'member_xp_history']) AS t
    WHERE to_regclass('public.' || t) IS NULL;
    IF v_missing IS NOT NULL THEN
        RAISE EXCEPTION '082 prerequisite: missing tables: %', v_missing;
    END IF;

    SELECT string_agg(e.tbl || '.' || e.col || ' ' || e.typ, ', ') INTO v_missing
    FROM (VALUES
        ('games', 'game_id', 'bigint'), ('games', 'slug', 'character varying(80)'),
        ('games', 'title', 'character varying(120)'), ('games', 'description', 'text'),
        ('games', 'category_code', 'character varying(30)'), ('games', 'category_name', 'character varying(60)'),
        ('games', 'category_sort_order', 'integer'), ('games', 'game_type', 'character varying(20)'),
        ('games', 'status', 'character varying(20)'), ('games', 'rules', 'jsonb'),
        ('games', 'supported_modes', 'text[]'),
        ('game_matches', 'match_id', 'bigint'), ('game_matches', 'game_id', 'bigint'),
        ('game_matches', 'game_mode', 'character varying(12)'), ('game_matches', 'host_member_id', 'bigint'),
        ('game_matches', 'status', 'character varying(20)'),
        ('game_matches', 'started_at', 'timestamp with time zone'),
        ('game_match_players', 'match_id', 'bigint'), ('game_match_players', 'member_id', 'bigint'),
        ('game_questions', 'game_id', 'bigint'), ('game_events', 'game_id', 'bigint'),
        ('xp_award_policies', 'activity_type', 'text'), ('xp_award_policies', 'xp_amount', 'integer'),
        ('xp_limit_policies', 'limit_key', 'text'), ('xp_limit_policies', 'limit_value', 'integer'),
        ('member_xp_history', 'activity_type', 'character varying(50)'),
        ('member_xp_history', 'source_type', 'character varying(30)'),
        ('member_xp_history', 'event_key', 'character varying(200)')
    ) AS e(tbl, col, typ)
    WHERE NOT EXISTS (
        SELECT 1 FROM pg_attribute AS a
        WHERE a.attrelid = ('public.' || e.tbl)::regclass AND a.attname = e.col
          AND NOT a.attisdropped AND format_type(a.atttypid, a.atttypmod) = e.typ
    );
    IF v_missing IS NOT NULL THEN
        RAISE EXCEPTION '082 prerequisite: missing or different columns: %', v_missing;
    END IF;

    -- 복합 FK 대상: game_match_players PK (match_id, member_id), 경기 삭제 시 CASCADE
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint AS c
        WHERE c.conrelid = 'public.game_match_players'::regclass AND c.contype = 'p' AND c.convalidated
          AND pg_get_constraintdef(c.oid) = 'PRIMARY KEY (match_id, member_id)'
    ) THEN
        RAISE EXCEPTION '082 prerequisite: game_match_players PRIMARY KEY (match_id, member_id) required';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint AS c
        WHERE c.conrelid = 'public.game_match_players'::regclass AND c.contype = 'f' AND c.convalidated
          AND c.confrelid = 'public.game_matches'::regclass AND c.confdeltype = 'c'
          AND pg_get_constraintdef(c.oid) = 'FOREIGN KEY (match_id) REFERENCES game_matches(match_id) ON DELETE CASCADE'
    ) THEN
        RAISE EXCEPTION '082 prerequisite: game_match_players.match_id FK to game_matches ON DELETE CASCADE required';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint AS c
        WHERE c.conrelid = 'public.game_matches'::regclass AND c.contype = 'f' AND c.convalidated
          AND pg_get_constraintdef(c.oid) = 'FOREIGN KEY (game_id) REFERENCES games(game_id)'
    ) THEN
        RAISE EXCEPTION '082 prerequisite: game_matches.game_id FK to games required';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint AS c
        WHERE c.conrelid = 'public.games'::regclass AND c.contype = 'u' AND pg_get_constraintdef(c.oid) = 'UNIQUE (slug)'
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_constraint AS c
        WHERE c.conrelid = 'public.xp_award_policies'::regclass AND c.contype = 'p'
          AND pg_get_constraintdef(c.oid) = 'PRIMARY KEY (activity_type)'
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_constraint AS c
        WHERE c.conrelid = 'public.xp_limit_policies'::regclass AND c.contype = 'p'
          AND pg_get_constraintdef(c.oid) = 'PRIMARY KEY (limit_key)'
    ) THEN
        RAISE EXCEPTION '082 prerequisite: games UNIQUE (slug) and XP policy primary keys required';
    END IF;

    -- 카탈로그 값이 기존 CHECK에서 허용되는지(033·060): DRAFT / MINI / PYTHON / SOLO
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'public.games'::regclass
                     AND conname = 'games_status_check' AND convalidated
                     AND pg_get_constraintdef(oid) LIKE '%''DRAFT''::character varying%')
       OR NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'public.games'::regclass
                     AND conname = 'games_game_type_check' AND convalidated
                     AND pg_get_constraintdef(oid) LIKE '%''MINI''::character varying%')
       OR NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'public.games'::regclass
                     AND conname = 'chk_games_category_code_176' AND convalidated
                     AND pg_get_constraintdef(oid) LIKE '%''PYTHON''::character varying%')
       OR NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'public.games'::regclass
                     AND conname = 'chk_games_supported_modes' AND convalidated
                     AND pg_get_constraintdef(oid) LIKE '%''SOLO''::text%') THEN
        RAISE EXCEPTION '082 prerequisite: games CHECK constraints must allow DRAFT, MINI, PYTHON and SOLO';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'public.game_matches'::regclass
                     AND conname = 'game_matches_check1' AND convalidated
                     AND pg_get_constraintdef(oid) = 'CHECK (((finished_at IS NULL) OR ((started_at IS NOT NULL) AND (finished_at >= started_at))))') THEN
        RAISE EXCEPTION '082 prerequisite: game_matches finished_at >= started_at CHECK required';
    END IF;
END
$pre$;

-- 2. 상태 판정 → 최초 적용 시 생성 → 정의 검증
DO $apply$
DECLARE
    c_owner CONSTANT TEXT := '082_python_block';
    c_table_comment CONSTANT TEXT :=
        'Code Shuffle(python-block) 경기별 출제·진행 메타데이터. owner=082_python_block';
    c_function_comment CONSTANT TEXT :=
        'python_block_runs 검증·불변 트리거 함수. owner=082_python_block';
    c_award_keys CONSTANT TEXT[] := ARRAY['PYTHON_BLOCK_EASY', 'PYTHON_BLOCK_NORMAL', 'PYTHON_BLOCK_HARD'];
    c_limit_key CONSTANT TEXT := 'PYTHON_BLOCK_DAILY_XP';

    -- 트리거 함수 본문(생성과 재실행 비교에 같은 값을 쓴다)
    c_function_src CONSTANT TEXT := $fn$
DECLARE
    v_slug TEXT;
    v_mode TEXT;
    v_host BIGINT;
    v_status TEXT;
    v_started TIMESTAMPTZ;
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT g.slug, m.game_mode, m.host_member_id, m.status, m.started_at
          INTO v_slug, v_mode, v_host, v_status, v_started
          FROM public.game_matches AS m
          JOIN public.games AS g ON g.game_id = m.game_id
         WHERE m.match_id = NEW.match_id;
        IF NOT FOUND OR v_slug IS DISTINCT FROM 'python-block' OR v_mode IS DISTINCT FROM 'SOLO'
           OR v_host IS DISTINCT FROM NEW.member_id THEN
            RAISE EXCEPTION 'python_block_runs: match % is not a python-block SOLO match hosted by member %',
                NEW.match_id, NEW.member_id USING ERRCODE = '23514';
        END IF;
        IF v_status IS DISTINCT FROM 'RUNNING' OR v_started IS NULL
           OR NEW.deadline_at IS DISTINCT FROM v_started + NEW.time_limit_ms * INTERVAL '1 millisecond' THEN
            RAISE EXCEPTION 'python_block_runs: match must be RUNNING and deadline_at must equal started_at + time_limit_ms'
                USING ERRCODE = '23514';
        END IF;
        IF NEW.run_status IS DISTINCT FROM 'RUNNING' OR NEW.attempts_used IS DISTINCT FROM 0
           OR NEW.xp_status IS DISTINCT FROM 'PENDING' OR NEW.xp_awarded IS DISTINCT FROM 0 THEN
            RAISE EXCEPTION 'python_block_runs: a new run must start RUNNING with no attempts and pending XP'
                USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    IF ROW(NEW.match_id, NEW.member_id, NEW.difficulty, NEW.problem_id, NEW.problem_version, NEW.problem_hash,
           NEW.is_ranked, NEW.time_limit_ms, NEW.deadline_at, NEW.max_attempts, NEW.score_policy_version,
           NEW.created_at)
       IS DISTINCT FROM
       ROW(OLD.match_id, OLD.member_id, OLD.difficulty, OLD.problem_id, OLD.problem_version, OLD.problem_hash,
           OLD.is_ranked, OLD.time_limit_ms, OLD.deadline_at, OLD.max_attempts, OLD.score_policy_version,
           OLD.created_at)
       OR NEW.snapshot IS DISTINCT FROM OLD.snapshot THEN
        RAISE EXCEPTION 'python_block_runs: issued fields are immutable' USING ERRCODE = '23514';
    END IF;

    IF OLD.run_status <> 'RUNNING' THEN
        IF ROW(NEW.run_status, NEW.attempts_used, NEW.remaining_ms_at_clear, NEW.finished_at)
           IS DISTINCT FROM ROW(OLD.run_status, OLD.attempts_used, OLD.remaining_ms_at_clear, OLD.finished_at) THEN
            RAISE EXCEPTION 'python_block_runs: finished run is immutable' USING ERRCODE = '23514';
        END IF;
        IF OLD.xp_status <> 'PENDING'
           AND ROW(NEW.xp_status, NEW.xp_awarded) IS DISTINCT FROM ROW(OLD.xp_status, OLD.xp_awarded) THEN
            RAISE EXCEPTION 'python_block_runs: XP result is already final' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.attempts_used < OLD.attempts_used THEN
        RAISE EXCEPTION 'python_block_runs: attempts_used cannot decrease' USING ERRCODE = '23514';
    END IF;
    IF NEW.run_status = 'RUNNING' AND NEW.attempts_used > OLD.attempts_used + 1 THEN
        RAISE EXCEPTION 'python_block_runs: attempts_used increases by one per submission' USING ERRCODE = '23514';
    END IF;
    IF NEW.run_status IN ('CLEARED', 'FAILED') AND NEW.attempts_used <> OLD.attempts_used + 1 THEN
        RAISE EXCEPTION 'python_block_runs: CLEARED/FAILED must count the final submission' USING ERRCODE = '23514';
    END IF;
    IF NEW.run_status IN ('ABANDONED', 'EXPIRED') AND NEW.attempts_used <> OLD.attempts_used THEN
        RAISE EXCEPTION 'python_block_runs: ABANDONED/EXPIRED keep attempts_used' USING ERRCODE = '23514';
    END IF;
    IF ROW(NEW.xp_status, NEW.xp_awarded) IS DISTINCT FROM ROW(OLD.xp_status, OLD.xp_awarded) THEN
        RAISE EXCEPTION 'python_block_runs: XP can be finalized only after the run ends' USING ERRCODE = '23514';
    END IF;
    IF NEW.run_status <> 'RUNNING' THEN
        SELECT m.started_at INTO v_started FROM public.game_matches AS m WHERE m.match_id = NEW.match_id;
        IF v_started IS NULL OR NEW.finished_at < v_started THEN
            RAISE EXCEPTION 'python_block_runs: finished_at must not be before game_matches.started_at'
                USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$fn$;

    -- 기대 정의(PostgreSQL 18 출력). 최초 적용 직후와 재실행 시 실제 카탈로그와 비교한다.
    c_expected_columns CONSTANT TEXT := $exp$match_id|bigint|t||
member_id|bigint|t||
difficulty|character varying(8)|t||
problem_id|character varying(7)|t||
problem_version|integer|t||
problem_hash|character varying(64)|t||
is_ranked|boolean|t||
run_status|character varying(12)|t|'RUNNING'::character varying|
time_limit_ms|integer|t||
deadline_at|timestamp with time zone|t||
max_attempts|smallint|t||
attempts_used|smallint|t|0|
remaining_ms_at_clear|integer|f||
score_policy_version|smallint|t||
xp_status|character varying(12)|t|'PENDING'::character varying|
xp_awarded|integer|t|0|
snapshot|jsonb|t||
created_at|timestamp with time zone|t|clock_timestamp()|
finished_at|timestamp with time zone|f||$exp$;
    c_expected_constraints CONSTANT TEXT := $exp$chk_python_block_runs_attempts|c|t|CHECK ((((attempts_used >= 0) AND (attempts_used <= max_attempts)) AND (((run_status)::text <> 'RUNNING'::text) OR (attempts_used < max_attempts))))
chk_python_block_runs_cleared|c|t|CHECK (((((run_status)::text = 'CLEARED'::text) = (remaining_ms_at_clear IS NOT NULL)) AND (((run_status)::text <> 'CLEARED'::text) OR (attempts_used >= 1)) AND (((run_status)::text <> 'FAILED'::text) OR (attempts_used = max_attempts))))
chk_python_block_runs_deadline|c|t|CHECK (((((run_status)::text <> ALL ((ARRAY['CLEARED'::character varying, 'FAILED'::character varying, 'ABANDONED'::character varying])::text[])) OR (finished_at < deadline_at)) AND (((run_status)::text <> 'EXPIRED'::text) OR (finished_at >= deadline_at)) AND (((run_status)::text <> 'CLEARED'::text) OR ((remaining_ms_at_clear)::numeric = floor((EXTRACT(epoch FROM (deadline_at - finished_at)) * (1000)::numeric))))))
chk_python_block_runs_difficulty|c|t|CHECK (((difficulty)::text = ANY ((ARRAY['EASY'::character varying, 'NORMAL'::character varying, 'HARD'::character varying])::text[])))
chk_python_block_runs_finished|c|t|CHECK ((((run_status)::text = 'RUNNING'::text) = (finished_at IS NULL)))
chk_python_block_runs_problem|c|t|CHECK ((((problem_id)::text ~ '^pb-[0-9]{4}$'::text) AND (problem_version >= 1) AND ((problem_hash)::text ~ '^[0-9a-f]{64}$'::text)))
chk_python_block_runs_remaining|c|t|CHECK (((remaining_ms_at_clear IS NULL) OR ((remaining_ms_at_clear >= 0) AND (remaining_ms_at_clear <= time_limit_ms))))
chk_python_block_runs_score_policy|c|t|CHECK (((score_policy_version = 1) AND (max_attempts = 3)))
chk_python_block_runs_snapshot|c|t|CHECK (((jsonb_typeof(snapshot) = 'object'::text) AND (octet_length((snapshot)::text) <= 32768)))
chk_python_block_runs_snapshot_identity|c|t|CHECK (((NOT ((snapshot -> 'snapshot_version'::text) IS DISTINCT FROM '1'::jsonb)) AND (NOT ((snapshot -> 'content_hash'::text) IS DISTINCT FROM to_jsonb(problem_hash))) AND (NOT (((snapshot -> 'problem'::text) -> 'id'::text) IS DISTINCT FROM to_jsonb(problem_id))) AND (NOT (((snapshot -> 'problem'::text) -> 'version'::text) IS DISTINCT FROM to_jsonb(problem_version))) AND (NOT (((snapshot -> 'problem'::text) -> 'difficulty'::text) IS DISTINCT FROM to_jsonb(difficulty))) AND (NOT (jsonb_typeof((snapshot -> 'issued'::text)) IS DISTINCT FROM 'array'::text))))
chk_python_block_runs_status|c|t|CHECK (((run_status)::text = ANY ((ARRAY['RUNNING'::character varying, 'CLEARED'::character varying, 'FAILED'::character varying, 'EXPIRED'::character varying, 'ABANDONED'::character varying])::text[])))
chk_python_block_runs_time_limit|c|t|CHECK (((time_limit_ms >= 10000) AND (time_limit_ms <= 600000)))
chk_python_block_runs_xp|c|t|CHECK ((((xp_status)::text = ANY ((ARRAY['PENDING'::character varying, 'AWARDED'::character varying, 'INELIGIBLE'::character varying, 'DAILY_LIMIT'::character varying, 'ALREADY'::character varying, 'UNAVAILABLE'::character varying])::text[])) AND (xp_awarded >= 0) AND (((xp_status)::text = 'AWARDED'::text) = (xp_awarded > 0)) AND (((run_status)::text <> 'RUNNING'::text) OR ((xp_status)::text = 'PENDING'::text)) AND (((xp_status)::text <> ALL ((ARRAY['AWARDED'::character varying, 'DAILY_LIMIT'::character varying, 'ALREADY'::character varying, 'UNAVAILABLE'::character varying])::text[])) OR (is_ranked AND ((run_status)::text = 'CLEARED'::text))) AND (((xp_status)::text <> 'INELIGIBLE'::text) OR (NOT (is_ranked AND ((run_status)::text = 'CLEARED'::text))))))
fk_python_block_runs_player|f|t|FOREIGN KEY (match_id, member_id) REFERENCES game_match_players(match_id, member_id) ON DELETE CASCADE
pk_python_block_runs|p|t|PRIMARY KEY (match_id)
python_block_runs_attempts_used_not_null|n|t|NOT NULL attempts_used
python_block_runs_created_at_not_null|n|t|NOT NULL created_at
python_block_runs_deadline_at_not_null|n|t|NOT NULL deadline_at
python_block_runs_difficulty_not_null|n|t|NOT NULL difficulty
python_block_runs_is_ranked_not_null|n|t|NOT NULL is_ranked
python_block_runs_match_id_not_null|n|t|NOT NULL match_id
python_block_runs_max_attempts_not_null|n|t|NOT NULL max_attempts
python_block_runs_member_id_not_null|n|t|NOT NULL member_id
python_block_runs_problem_hash_not_null|n|t|NOT NULL problem_hash
python_block_runs_problem_id_not_null|n|t|NOT NULL problem_id
python_block_runs_problem_version_not_null|n|t|NOT NULL problem_version
python_block_runs_run_status_not_null|n|t|NOT NULL run_status
python_block_runs_score_policy_version_not_null|n|t|NOT NULL score_policy_version
python_block_runs_snapshot_not_null|n|t|NOT NULL snapshot
python_block_runs_time_limit_ms_not_null|n|t|NOT NULL time_limit_ms
python_block_runs_xp_awarded_not_null|n|t|NOT NULL xp_awarded
python_block_runs_xp_status_not_null|n|t|NOT NULL xp_status$exp$;
    c_expected_indexes CONSTANT TEXT := $exp$idx_python_block_runs_member_problem|t|CREATE INDEX idx_python_block_runs_member_problem ON public.python_block_runs USING btree (member_id, problem_id, created_at DESC)
idx_python_block_runs_member_recent|t|CREATE INDEX idx_python_block_runs_member_recent ON public.python_block_runs USING btree (member_id, created_at DESC)
idx_python_block_runs_ranked_clear|t|CREATE INDEX idx_python_block_runs_ranked_clear ON public.python_block_runs USING btree (difficulty, finished_at DESC) WHERE (is_ranked AND ((run_status)::text = 'CLEARED'::text))
pk_python_block_runs|t|CREATE UNIQUE INDEX pk_python_block_runs ON public.python_block_runs USING btree (match_id)
uq_python_block_runs_one_ranked|t|CREATE UNIQUE INDEX uq_python_block_runs_one_ranked ON public.python_block_runs USING btree (member_id, problem_id) WHERE is_ranked
uq_python_block_runs_one_running|t|CREATE UNIQUE INDEX uq_python_block_runs_one_running ON public.python_block_runs USING btree (member_id) WHERE ((run_status)::text = 'RUNNING'::text)$exp$;
    c_expected_triggers CONSTANT TEXT := $exp$trg_python_block_runs_guard_082|O|CREATE TRIGGER trg_python_block_runs_guard_082 BEFORE INSERT OR UPDATE ON public.python_block_runs FOR EACH ROW EXECUTE FUNCTION fn_python_block_runs_guard_082()$exp$;

    v_table REGCLASS := to_regclass('public.python_block_runs');
    v_function REGPROCEDURE := to_regprocedure('public.fn_python_block_runs_guard_082()');
    v_game_id BIGINT;
    v_game_rules JSONB;
    v_award_count INTEGER;
    v_limit_count INTEGER;
    v_table_owned BOOLEAN;
    v_function_owned BOOLEAN;
    v_game_owned BOOLEAN;
    v_mode TEXT;
    v_actual TEXT;
BEGIN
    SELECT game_id, rules INTO v_game_id, v_game_rules FROM public.games WHERE slug = 'python-block';
    SELECT COUNT(*) INTO v_award_count FROM public.xp_award_policies WHERE activity_type = ANY (c_award_keys);
    SELECT COUNT(*) INTO v_limit_count FROM public.xp_limit_policies WHERE limit_key = c_limit_key;

    v_table_owned := v_table IS NOT NULL AND obj_description(v_table, 'pg_class') IS NOT DISTINCT FROM c_table_comment;
    v_function_owned := v_function IS NOT NULL
        AND obj_description(v_function, 'pg_proc') IS NOT DISTINCT FROM c_function_comment;
    v_game_owned := v_game_id IS NOT NULL AND v_game_rules ->> 'migration' IS NOT DISTINCT FROM c_owner;

    IF (v_table IS NOT NULL AND NOT v_table_owned)
       OR (v_function IS NOT NULL AND NOT v_function_owned)
       OR (v_game_id IS NOT NULL AND NOT v_game_owned) THEN
        RAISE EXCEPTION '082 conflict: unexpected existing object without 082 ownership marker (table=%, function=%, game=%)',
            v_table IS NOT NULL AND NOT v_table_owned, v_function IS NOT NULL AND NOT v_function_owned,
            v_game_id IS NOT NULL AND NOT v_game_owned;
    END IF;

    IF v_table IS NULL AND v_function IS NULL AND v_game_id IS NULL THEN
        IF v_award_count > 0 OR v_limit_count > 0 THEN
            RAISE EXCEPTION '082 conflict: XP policies with 082 names already exist before first apply (award=%, limit=%)',
                v_award_count, v_limit_count;
        END IF;
        v_mode := 'FIRST_APPLY';
    ELSIF v_table_owned AND v_function_owned AND v_game_owned AND v_award_count = 3 AND v_limit_count = 1 THEN
        v_mode := 'RERUN';
    ELSE
        RAISE EXCEPTION '082 incomplete state: table=%, function=%, game=%, award_policies=%/3, limit_policy=%/1',
            v_table IS NOT NULL, v_function IS NOT NULL, v_game_id IS NOT NULL, v_award_count, v_limit_count;
    END IF;

    IF v_mode = 'FIRST_APPLY' THEN
        -- 2-1. 게임 카탈로그 (비활성 DRAFT로 등록. 공개는 운영자가 별도로 PUBLISHED 전환)
        INSERT INTO public.games
            (slug, title, description, category_code, category_name, category_sort_order,
             game_type, status, rules, supported_modes)
        VALUES (
            'python-block', 'Code Shuffle',
            '섞인 파이썬 코드 블록을 올바른 실행 순서로 배치하는 퍼즐 게임',
            'PYTHON', 'Python', 10, 'MINI', 'DRAFT',
            jsonb_build_object(
                'migration', c_owner,
                'difficulties', jsonb_build_array('EASY', 'NORMAL', 'HARD'),
                'ranked_attempts_per_problem', 1,
                'engine', 'server-judge'),
            ARRAY['SOLO']::TEXT[]
        );

        -- 2-2. 경기별 메타데이터 (game_match_players와 1:1, 경기 삭제 시 함께 삭제)
        EXECUTE $ddl$
CREATE TABLE public.python_block_runs (
    match_id BIGINT NOT NULL,
    member_id BIGINT NOT NULL,
    difficulty VARCHAR(8) NOT NULL,
    problem_id VARCHAR(7) NOT NULL,
    problem_version INTEGER NOT NULL,
    problem_hash VARCHAR(64) NOT NULL,
    is_ranked BOOLEAN NOT NULL,
    run_status VARCHAR(12) NOT NULL DEFAULT 'RUNNING',
    time_limit_ms INTEGER NOT NULL,
    deadline_at TIMESTAMPTZ NOT NULL,
    max_attempts SMALLINT NOT NULL,
    attempts_used SMALLINT NOT NULL DEFAULT 0,
    remaining_ms_at_clear INTEGER,
    score_policy_version SMALLINT NOT NULL,
    xp_status VARCHAR(12) NOT NULL DEFAULT 'PENDING',
    xp_awarded INTEGER NOT NULL DEFAULT 0,
    snapshot JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    finished_at TIMESTAMPTZ,
    CONSTRAINT pk_python_block_runs PRIMARY KEY (match_id),
    CONSTRAINT fk_python_block_runs_player FOREIGN KEY (match_id, member_id)
        REFERENCES public.game_match_players (match_id, member_id) ON DELETE CASCADE,
    CONSTRAINT chk_python_block_runs_difficulty CHECK (difficulty IN ('EASY', 'NORMAL', 'HARD')),
    CONSTRAINT chk_python_block_runs_problem CHECK (
        problem_id ~ '^pb-[0-9]{4}$' AND problem_version >= 1 AND problem_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT chk_python_block_runs_status CHECK (
        run_status IN ('RUNNING', 'CLEARED', 'FAILED', 'EXPIRED', 'ABANDONED')),
    CONSTRAINT chk_python_block_runs_time_limit CHECK (time_limit_ms BETWEEN 10000 AND 600000),
    CONSTRAINT chk_python_block_runs_attempts CHECK (
        attempts_used BETWEEN 0 AND max_attempts AND (run_status <> 'RUNNING' OR attempts_used < max_attempts)),
    CONSTRAINT chk_python_block_runs_finished CHECK ((run_status = 'RUNNING') = (finished_at IS NULL)),
    CONSTRAINT chk_python_block_runs_cleared CHECK (
        (run_status = 'CLEARED') = (remaining_ms_at_clear IS NOT NULL)
        AND (run_status <> 'CLEARED' OR attempts_used >= 1)
        AND (run_status <> 'FAILED' OR attempts_used = max_attempts)),
    CONSTRAINT chk_python_block_runs_remaining CHECK (
        remaining_ms_at_clear IS NULL OR remaining_ms_at_clear BETWEEN 0 AND time_limit_ms),
    CONSTRAINT chk_python_block_runs_score_policy CHECK (score_policy_version = 1 AND max_attempts = 3),
    CONSTRAINT chk_python_block_runs_deadline CHECK (
        (run_status NOT IN ('CLEARED', 'FAILED', 'ABANDONED') OR finished_at < deadline_at)
        AND (run_status <> 'EXPIRED' OR finished_at >= deadline_at)
        AND (run_status <> 'CLEARED'
             OR remaining_ms_at_clear = floor(extract(epoch FROM deadline_at - finished_at) * 1000))),
    CONSTRAINT chk_python_block_runs_xp CHECK (
        xp_status IN ('PENDING', 'AWARDED', 'INELIGIBLE', 'DAILY_LIMIT', 'ALREADY', 'UNAVAILABLE')
        AND xp_awarded >= 0
        AND (xp_status = 'AWARDED') = (xp_awarded > 0)
        AND (run_status <> 'RUNNING' OR xp_status = 'PENDING')
        AND (xp_status NOT IN ('AWARDED', 'DAILY_LIMIT', 'ALREADY', 'UNAVAILABLE')
             OR (is_ranked AND run_status = 'CLEARED'))
        AND (xp_status <> 'INELIGIBLE' OR NOT (is_ranked AND run_status = 'CLEARED'))),
    CONSTRAINT chk_python_block_runs_snapshot CHECK (
        jsonb_typeof(snapshot) = 'object' AND octet_length(snapshot::text) <= 32768),
    CONSTRAINT chk_python_block_runs_snapshot_identity CHECK (
        snapshot -> 'snapshot_version' IS NOT DISTINCT FROM '1'::jsonb
        AND snapshot -> 'content_hash' IS NOT DISTINCT FROM to_jsonb(problem_hash)
        AND snapshot -> 'problem' -> 'id' IS NOT DISTINCT FROM to_jsonb(problem_id)
        AND snapshot -> 'problem' -> 'version' IS NOT DISTINCT FROM to_jsonb(problem_version)
        AND snapshot -> 'problem' -> 'difficulty' IS NOT DISTINCT FROM to_jsonb(difficulty)
        AND jsonb_typeof(snapshot -> 'issued') IS NOT DISTINCT FROM 'array')
)
$ddl$;
        EXECUTE format('COMMENT ON TABLE public.python_block_runs IS %L', c_table_comment);

        -- 2-3. 인덱스: 회원당 진행 중 1개 / 회원·문제당 공식 1회 / 회원 이력 / 회원·문제 기록 / 난이도별 공식 클리어
        EXECUTE $ddl$
CREATE UNIQUE INDEX uq_python_block_runs_one_running
    ON public.python_block_runs (member_id) WHERE run_status = 'RUNNING'
$ddl$;
        EXECUTE $ddl$
CREATE UNIQUE INDEX uq_python_block_runs_one_ranked
    ON public.python_block_runs (member_id, problem_id) WHERE is_ranked
$ddl$;
        EXECUTE $ddl$
CREATE INDEX idx_python_block_runs_member_recent
    ON public.python_block_runs (member_id, created_at DESC)
$ddl$;
        EXECUTE $ddl$
CREATE INDEX idx_python_block_runs_member_problem
    ON public.python_block_runs (member_id, problem_id, created_at DESC)
$ddl$;
        EXECUTE $ddl$
CREATE INDEX idx_python_block_runs_ranked_clear
    ON public.python_block_runs (difficulty, finished_at DESC)
    WHERE is_ranked AND run_status = 'CLEARED'
$ddl$;

        -- 2-4. 전용 트리거 함수·트리거 (공용 테이블에는 추가하지 않음)
        EXECUTE format(
            'CREATE FUNCTION public.fn_python_block_runs_guard_082() RETURNS trigger LANGUAGE plpgsql '
            'SET search_path = pg_catalog, pg_temp AS %L', c_function_src);
        EXECUTE format('COMMENT ON FUNCTION public.fn_python_block_runs_guard_082() IS %L', c_function_comment);
        EXECUTE $ddl$
CREATE TRIGGER trg_python_block_runs_guard_082
    BEFORE INSERT OR UPDATE ON public.python_block_runs
    FOR EACH ROW EXECUTE FUNCTION public.fn_python_block_runs_guard_082()
$ddl$;

        -- 2-5. XP 정책 (사전 검사에서 같은 이름이 없음을 확인했으므로 단순 INSERT)
        INSERT INTO public.xp_award_policies (activity_type, xp_amount)
        VALUES ('PYTHON_BLOCK_EASY', 10), ('PYTHON_BLOCK_NORMAL', 20), ('PYTHON_BLOCK_HARD', 30);
        INSERT INTO public.xp_limit_policies (limit_key, limit_value)
        VALUES (c_limit_key, 150);

        v_table := 'public.python_block_runs'::regclass;
        v_function := 'public.fn_python_block_runs_guard_082()'::regprocedure;
        RAISE NOTICE '082: first apply completed';
    ELSE
        RAISE NOTICE '082: already applied, verifying definitions only (no DDL/DML)';
    END IF;

    -- 3. 정의 검증 (최초 적용 직후·재실행 공통)
    IF EXISTS (SELECT 1 FROM pg_class WHERE oid = v_table
                 AND (relkind <> 'r' OR relpersistence <> 'p' OR relispartition OR relrowsecurity)) THEN
        RAISE EXCEPTION '082 definition mismatch: python_block_runs table kind/persistence';
    END IF;

    SELECT string_agg(format('%s|%s|%s|%s|%s%s', a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
                             COALESCE(pg_get_expr(d.adbin, d.adrelid), ''), a.attidentity, a.attgenerated),
                      E'\n' ORDER BY a.attnum)
      INTO v_actual
      FROM pg_attribute AS a
      LEFT JOIN pg_attrdef AS d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
     WHERE a.attrelid = v_table AND a.attnum > 0 AND NOT a.attisdropped;
    IF v_actual IS DISTINCT FROM c_expected_columns THEN
        RAISE EXCEPTION '082 definition mismatch: python_block_runs columns' USING DETAIL = v_actual;
    END IF;

    SELECT string_agg(format('%s|%s|%s|%s', c.conname, c.contype, c.convalidated, pg_get_constraintdef(c.oid)),
                      E'\n' ORDER BY c.conname)
      INTO v_actual
      FROM pg_constraint AS c
     WHERE c.conrelid = v_table;
    IF v_actual IS DISTINCT FROM c_expected_constraints THEN
        RAISE EXCEPTION '082 definition mismatch: python_block_runs constraints' USING DETAIL = v_actual;
    END IF;

    SELECT string_agg(format('%s|%s|%s', ic.relname, i.indisvalid AND i.indisready AND i.indislive,
                             pg_get_indexdef(i.indexrelid)),
                      E'\n' ORDER BY ic.relname)
      INTO v_actual
      FROM pg_index AS i
      JOIN pg_class AS ic ON ic.oid = i.indexrelid
     WHERE i.indrelid = v_table;
    IF v_actual IS DISTINCT FROM c_expected_indexes THEN
        RAISE EXCEPTION '082 definition mismatch: python_block_runs indexes' USING DETAIL = v_actual;
    END IF;

    SELECT string_agg(format('%s|%s|%s', t.tgname, t.tgenabled, pg_get_triggerdef(t.oid)), E'\n' ORDER BY t.tgname)
      INTO v_actual
      FROM pg_trigger AS t
     WHERE t.tgrelid = v_table AND NOT t.tgisinternal;
    IF v_actual IS DISTINCT FROM c_expected_triggers THEN
        RAISE EXCEPTION '082 definition mismatch: python_block_runs triggers' USING DETAIL = v_actual;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_proc AS p
        WHERE p.oid = v_function
          AND p.prosrc = c_function_src
          AND p.prolang = (SELECT oid FROM pg_language WHERE lanname = 'plpgsql')
          AND p.prorettype = 'trigger'::regtype
          AND p.pronargs = 0
          AND p.prokind = 'f'
          AND NOT p.prosecdef
          AND p.provolatile = 'v'
          AND p.proconfig = ARRAY['search_path=pg_catalog, pg_temp']
    ) THEN
        RAISE EXCEPTION '082 definition mismatch: fn_python_block_runs_guard_082';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM public.games
        WHERE slug = 'python-block' AND rules ->> 'migration' = c_owner
          AND category_code = 'PYTHON' AND game_type = 'MINI' AND supported_modes = ARRAY['SOLO']::TEXT[]
    ) THEN
        RAISE EXCEPTION '082 definition mismatch: python-block games row (category/type/modes)';
    END IF;
    IF (SELECT COUNT(*) FROM public.xp_award_policies WHERE activity_type = ANY (c_award_keys)) <> 3
       OR (SELECT COUNT(*) FROM public.xp_limit_policies WHERE limit_key = c_limit_key) <> 1 THEN
        RAISE EXCEPTION '082 definition mismatch: XP policies';
    END IF;
END
$apply$;

COMMIT;
