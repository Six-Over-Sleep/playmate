-- 082 Code Shuffle(python-block) 되돌리기 — PostgreSQL 18
--
-- 서비스 중지가 목적이면 이 파일을 쓰지 않는다. games.status를 DRAFT 또는 ARCHIVED로 바꾼다.
-- 이 파일은 "082가 최초 적용한 그대로이고 한 번도 쓰이지 않은 객체"만 제거한다. 강제 삭제 옵션은 없다.
--
-- 운영 전제(실행 전 필수)
--   1. games.status를 DRAFT 또는 ARCHIVED로 바꾸고, Code Shuffle API를 끈 Backend를 먼저 배포한다.
--   2. XP 지급은 python_block_runs의 XP 확정(UPDATE)과 같은 트랜잭션에서만 한다(Backend 계약).
--      이 파일은 python_block_runs를 ACCESS EXCLUSIVE로 잠그므로, 계약을 지키는 지급은 확인~삭제 사이에 끼어들 수 없다.
--      계약 밖의 수동 member_xp_history INSERT는 막지 않는다(공용 XP 원장 전체에 강한 잠금을 걸지 않기 위해).
--
-- 경쟁 상태 방지
--   - games 'python-block' 행을 FOR UPDATE로 잠근다. 새 경기·문제·이벤트 INSERT는 games FK 확인(KEY SHARE)과
--     fn_validate_game_mode_176(FOR SHARE)에서 이 행 잠금과 충돌하므로 롤백이 끝날 때까지 대기한다.
--   - python_block_runs를 ACCESS EXCLUSIVE로 잠근 뒤에 정의·의존 객체·데이터를 확인하고 삭제한다.
--   - XP 정책 4행을 FOR UPDATE로 잠근다. 공용 테이블 전체에는 강한 잠금을 걸지 않는다.
--   - lock_timeout 5초: 진행 중인 트랜잭션이 있으면 기다리지 않고 전체 취소된다.
--
-- 중단 조건(하나라도 해당하면 아무것도 지우지 않고 중단)
--   - python_block_runs 행이 1건이라도 있음
--   - python-block 게임의 game_matches / game_questions / game_events 행이 있음 (경기·시도·업적 이력 포함)
--   - Code Shuffle XP 이력이 있음: activity_type 'PYTHON_BLOCK_*', event_key 'PYTHON_BLOCK:*'(현재 계약
--     PYTHON_BLOCK:PROBLEM:{problem_id})·'python-block:*'(이전 제안 형식), source_type 'PYTHON_BLOCK'
--   - 소유 표식이 없거나 다름(테이블 주석·함수 주석·games.rules.migration)
--   - 082 객체 일부만 있는 불완전 상태 (모두 없으면 이미 되돌린 상태로 보고 아무것도 하지 않음)
--   - 컬럼·기본값·제약(검증 여부 포함)·인덱스·트리거·함수 정의가 082 최초 적용과 다름
--     (추가 인덱스·CHECK·컬럼처럼 나중에 다른 목적으로 붙은 객체가 DROP TABLE에 휩쓸려 지워지지 않게 한다)
--   - python_block_runs·트리거 함수에 082가 만들지 않은 의존 객체(뷰·외래키·다른 트리거 등)가 있음
-- 제거 대상: python_block_runs(082 인덱스·제약·트리거 포함), fn_python_block_runs_guard_082(),
--   games 'python-block' 1행, XP 정책 PYTHON_BLOCK_EASY/NORMAL/HARD·PYTHON_BLOCK_DAILY_XP
-- CASCADE를 쓰지 않는다. member_xp_history 등 기존 기록은 지우지 않는다.
-- 아래 기대 정의·함수 본문은 082_python_block.sql과 글자 그대로 같아야 한다(통합 테스트가 확인).

BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL search_path = public, pg_catalog;

SELECT pg_advisory_xact_lock(hashtext('playmate.migration.082_python_block'));

DO $rollback$
DECLARE
    c_owner CONSTANT TEXT := '082_python_block';
    c_table_comment CONSTANT TEXT :=
        'Code Shuffle(python-block) 경기별 출제·진행 메타데이터. owner=082_python_block';
    c_function_comment CONSTANT TEXT :=
        'python_block_runs 검증·불변 트리거 함수. owner=082_python_block';
    c_award_keys CONSTANT TEXT[] := ARRAY['PYTHON_BLOCK_EASY', 'PYTHON_BLOCK_NORMAL', 'PYTHON_BLOCK_HARD'];
    c_limit_key CONSTANT TEXT := 'PYTHON_BLOCK_DAILY_XP';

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
    v_trigger OID;
    v_game_id BIGINT;
    v_game_rules JSONB;
    v_award_count INTEGER;
    v_limit_count INTEGER;
    v_count BIGINT;
    v_actual TEXT;
    v_unexpected TEXT;
BEGIN
    IF to_regclass('public.games') IS NULL OR to_regclass('public.xp_award_policies') IS NULL
       OR to_regclass('public.xp_limit_policies') IS NULL OR to_regclass('public.member_xp_history') IS NULL
       OR to_regclass('public.game_matches') IS NULL OR to_regclass('public.game_questions') IS NULL
       OR to_regclass('public.game_events') IS NULL THEN
        RAISE EXCEPTION '082 rollback: required base tables missing';
    END IF;

    -- 1. 게임 행·정책 행 잠금 (새 경기·문제·이벤트 INSERT와 정책 변경을 롤백 종료까지 대기시킨다)
    SELECT game_id, rules INTO v_game_id, v_game_rules
      FROM public.games WHERE slug = 'python-block' FOR UPDATE;
    PERFORM 1 FROM public.xp_award_policies WHERE activity_type = ANY (c_award_keys) FOR UPDATE;
    PERFORM 1 FROM public.xp_limit_policies WHERE limit_key = c_limit_key FOR UPDATE;
    SELECT COUNT(*) INTO v_award_count FROM public.xp_award_policies WHERE activity_type = ANY (c_award_keys);
    SELECT COUNT(*) INTO v_limit_count FROM public.xp_limit_policies WHERE limit_key = c_limit_key;

    IF v_table IS NULL AND v_function IS NULL AND v_game_id IS NULL AND v_award_count = 0 AND v_limit_count = 0 THEN
        RAISE NOTICE '082 rollback: nothing to roll back (already removed)';
        RETURN;
    END IF;

    IF v_table IS NULL OR v_function IS NULL OR v_game_id IS NULL OR v_award_count <> 3 OR v_limit_count <> 1 THEN
        RAISE EXCEPTION '082 rollback: incomplete state, ownership unclear (table=%, function=%, game=%, award=%/3, limit=%/1)',
            v_table IS NOT NULL, v_function IS NOT NULL, v_game_id IS NOT NULL, v_award_count, v_limit_count;
    END IF;

    IF obj_description(v_table, 'pg_class') IS DISTINCT FROM c_table_comment
       OR obj_description(v_function, 'pg_proc') IS DISTINCT FROM c_function_comment
       OR v_game_rules ->> 'migration' IS DISTINCT FROM c_owner THEN
        RAISE EXCEPTION '082 rollback: ownership marker missing or different, nothing removed';
    END IF;

    -- 2. 테이블 잠금 후 확인 (확인과 삭제 사이에 행·DDL이 끼어들지 않는다)
    EXECUTE 'LOCK TABLE public.python_block_runs IN ACCESS EXCLUSIVE MODE';

    -- 3. 정의 검증: 082 최초 적용 그대로인 객체만 삭제한다
    IF EXISTS (SELECT 1 FROM pg_class WHERE oid = v_table
                 AND (relkind <> 'r' OR relpersistence <> 'p' OR relispartition OR relrowsecurity
                      OR relhasrules OR relhassubclass)) THEN
        RAISE EXCEPTION '082 rollback blocked: definition mismatch: python_block_runs table kind/persistence';
    END IF;

    SELECT string_agg(format('%s|%s|%s|%s|%s%s', a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
                             COALESCE(pg_get_expr(d.adbin, d.adrelid), ''), a.attidentity, a.attgenerated),
                      E'\n' ORDER BY a.attnum)
      INTO v_actual
      FROM pg_attribute AS a
      LEFT JOIN pg_attrdef AS d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
     WHERE a.attrelid = v_table AND a.attnum > 0 AND NOT a.attisdropped;
    IF v_actual IS DISTINCT FROM c_expected_columns THEN
        RAISE EXCEPTION '082 rollback blocked: definition mismatch: python_block_runs columns' USING DETAIL = v_actual;
    END IF;

    SELECT string_agg(format('%s|%s|%s|%s', c.conname, c.contype, c.convalidated, pg_get_constraintdef(c.oid)),
                      E'\n' ORDER BY c.conname)
      INTO v_actual
      FROM pg_constraint AS c
     WHERE c.conrelid = v_table;
    IF v_actual IS DISTINCT FROM c_expected_constraints THEN
        RAISE EXCEPTION '082 rollback blocked: definition mismatch: python_block_runs constraints'
            USING DETAIL = v_actual;
    END IF;

    SELECT string_agg(format('%s|%s|%s', ic.relname, i.indisvalid AND i.indisready AND i.indislive,
                             pg_get_indexdef(i.indexrelid)),
                      E'\n' ORDER BY ic.relname)
      INTO v_actual
      FROM pg_index AS i
      JOIN pg_class AS ic ON ic.oid = i.indexrelid
     WHERE i.indrelid = v_table;
    IF v_actual IS DISTINCT FROM c_expected_indexes THEN
        RAISE EXCEPTION '082 rollback blocked: definition mismatch: python_block_runs indexes' USING DETAIL = v_actual;
    END IF;

    SELECT string_agg(format('%s|%s|%s', t.tgname, t.tgenabled, pg_get_triggerdef(t.oid)), E'\n' ORDER BY t.tgname)
      INTO v_actual
      FROM pg_trigger AS t
     WHERE t.tgrelid = v_table AND NOT t.tgisinternal;
    IF v_actual IS DISTINCT FROM c_expected_triggers THEN
        RAISE EXCEPTION '082 rollback blocked: definition mismatch: python_block_runs triggers' USING DETAIL = v_actual;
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
        RAISE EXCEPTION '082 rollback blocked: definition mismatch: fn_python_block_runs_guard_082';
    END IF;

    SELECT t.oid INTO v_trigger FROM pg_trigger AS t
     WHERE t.tgrelid = v_table AND t.tgname = 'trg_python_block_runs_guard_082' AND NOT t.tgisinternal
       AND t.tgfoid = v_function;
    IF v_trigger IS NULL THEN
        RAISE EXCEPTION '082 rollback blocked: trg_python_block_runs_guard_082 does not use the 082 function';
    END IF;

    -- 4. 082가 만들지 않은 의존 객체 (정의가 일치하는 자체 인덱스·제약·기본값·트리거·행 타입·TOAST 외)
    SELECT string_agg(pg_describe_object(d.classid, d.objid, d.objsubid), ', ') INTO v_unexpected
      FROM pg_depend AS d
     WHERE d.refclassid = 'pg_class'::regclass AND d.refobjid = v_table
       AND NOT (d.classid = 'pg_class'::regclass
                AND d.objid IN (SELECT i.indexrelid FROM pg_index AS i WHERE i.indrelid = v_table))
       AND NOT (d.classid = 'pg_constraint'::regclass
                AND d.objid IN (SELECT c.oid FROM pg_constraint AS c WHERE c.conrelid = v_table))
       AND NOT (d.classid = 'pg_attrdef'::regclass
                AND d.objid IN (SELECT ad.oid FROM pg_attrdef AS ad WHERE ad.adrelid = v_table))
       AND NOT (d.classid = 'pg_type'::regclass
                AND d.objid IN (SELECT reltype FROM pg_class WHERE oid = v_table))
       AND NOT (d.classid = 'pg_trigger'::regclass AND d.objid = v_trigger)
       AND NOT (d.classid = 'pg_class'::regclass
                AND d.objid IN (SELECT reltoastrelid FROM pg_class WHERE oid = v_table));
    IF v_unexpected IS NOT NULL THEN
        RAISE EXCEPTION '082 rollback blocked: unexpected objects depend on python_block_runs: %', v_unexpected;
    END IF;

    SELECT string_agg(c.conrelid::regclass::TEXT || '.' || c.conname, ', ') INTO v_unexpected
      FROM pg_constraint AS c
     WHERE c.confrelid = v_table AND c.conrelid <> v_table;
    IF v_unexpected IS NOT NULL THEN
        RAISE EXCEPTION '082 rollback blocked: foreign keys reference python_block_runs: %', v_unexpected;
    END IF;

    SELECT string_agg(pg_describe_object(d.classid, d.objid, d.objsubid), ', ') INTO v_unexpected
      FROM pg_depend AS d
     WHERE d.refclassid = 'pg_proc'::regclass AND d.refobjid = v_function
       AND NOT (d.classid = 'pg_trigger'::regclass AND d.objid = v_trigger);
    IF v_unexpected IS NOT NULL THEN
        RAISE EXCEPTION '082 rollback blocked: unexpected objects depend on fn_python_block_runs_guard_082: %',
            v_unexpected;
    END IF;

    -- 5. 기록 보호
    EXECUTE 'SELECT COUNT(*) FROM public.python_block_runs' INTO v_count;
    IF v_count > 0 THEN
        RAISE EXCEPTION '082 rollback blocked: python_block_runs has % rows', v_count;
    END IF;
    SELECT (SELECT COUNT(*) FROM public.game_matches WHERE game_id = v_game_id)
         + (SELECT COUNT(*) FROM public.game_questions WHERE game_id = v_game_id)
         + (SELECT COUNT(*) FROM public.game_events WHERE game_id = v_game_id)
      INTO v_count;
    IF v_count > 0 THEN
        RAISE EXCEPTION '082 rollback blocked: python-block game has % match/question/event rows', v_count;
    END IF;
    SELECT COUNT(*) INTO v_count FROM public.member_xp_history
     WHERE activity_type::TEXT LIKE 'PYTHON\_BLOCK\_%'
        OR upper(event_key::TEXT) LIKE 'PYTHON\_BLOCK:%'
        OR lower(event_key::TEXT) LIKE 'python-block:%'
        OR upper(COALESCE(source_type::TEXT, '')) IN ('PYTHON_BLOCK', 'PYTHON-BLOCK');
    IF v_count > 0 THEN
        RAISE EXCEPTION '082 rollback blocked: % Code Shuffle XP history rows exist', v_count;
    END IF;

    -- 6. 제거 (CASCADE 없음: 예상 밖 의존이 남아 있으면 여기서도 오류로 전체 취소)
    EXECUTE 'DROP TABLE public.python_block_runs RESTRICT';
    EXECUTE 'DROP FUNCTION public.fn_python_block_runs_guard_082() RESTRICT';
    DELETE FROM public.xp_award_policies WHERE activity_type = ANY (c_award_keys);
    DELETE FROM public.xp_limit_policies WHERE limit_key = c_limit_key;
    DELETE FROM public.games WHERE game_id = v_game_id AND slug = 'python-block' AND rules ->> 'migration' = c_owner;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    IF v_count <> 1 THEN
        RAISE EXCEPTION '082 rollback: games row was not removed exactly once';
    END IF;

    IF to_regclass('public.python_block_runs') IS NOT NULL
       OR to_regprocedure('public.fn_python_block_runs_guard_082()') IS NOT NULL
       OR EXISTS (SELECT 1 FROM public.games WHERE slug = 'python-block')
       OR EXISTS (SELECT 1 FROM public.xp_award_policies WHERE activity_type = ANY (c_award_keys))
       OR EXISTS (SELECT 1 FROM public.xp_limit_policies WHERE limit_key = c_limit_key) THEN
        RAISE EXCEPTION '082 rollback: verification failed';
    END IF;
    RAISE NOTICE '082 rollback: removed';
END
$rollback$;

COMMIT;
