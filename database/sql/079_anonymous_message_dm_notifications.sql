-- PLAYMATE 079: 익명 쪽지 Discord DM 알림용 notifications 확장 (#250)
--
-- **079는 잠정 번호다.** 병합 전에 develop 및 다른 팀원 브랜치의 079 사용 여부를 확인하고 DB 담당자와 번호를 확정한다.
-- 공용/운영 DB 적용은 DB 담당자 승인 후 별도로 진행한다.
--
-- 선행: 022_discord_bot_tables.sql(notifications), 072_anonymous_messages.sql(anonymous_messages)
--       (053 notification_dm_deliveries는 필수가 아니다. 있으면 notifications 삭제 시 기존 CASCADE가 그대로 동작한다.)
-- 롤백: database/sql/079_anonymous_message_dm_notifications_rollback.sql
--
-- 변경 내용 (신규 테이블 없음, 기존 데이터 변경 없음)
--   1) notifications.notification_type CHECK(chk_notifications_type)에 ANONYMOUS_MESSAGE 추가 (기존 3개 값 유지)
--   2) notifications.message_id BIGINT NULL 추가
--      FK fk_notifications_message_id → anonymous_messages(message_id) ON DELETE CASCADE
--      - 쪽지 행이 실제로 지워지면(회원 행 실제 삭제·대화방 삭제의 CASCADE) 그 쪽지 알림도 지워지고,
--        053의 notification_dm_deliveries 행도 기존 FK(ON DELETE CASCADE)로 함께 지워진다.
--      - 회원 탈퇴는 members를 soft delete하므로 쪽지·알림 행이 이 FK로 지워지지 않는다.
--        (탈퇴 회원 알림은 기존처럼 member_service가 notifications를 직접 DELETE한다.)
--      - conversation_id는 anonymous_messages에서 조회하므로 중복 저장하지 않는다.
--   3) CHECK chk_notifications_message_target
--      ANONYMOUS_MESSAGE → message_id 필수, post_id·comment_id 없음 / 그 외 유형 → message_id 없음
--      (기존 유형의 post_id·comment_id 조건은 바꾸지 않는다)
--   4) 부분 UNIQUE 인덱스 uq_notifications_anonymous_message (message_id) WHERE message_id IS NOT NULL
--      같은 쪽지의 중복 알림만 막는다. 같은 대화방·같은 발신자의 서로 다른 쪽지는 각각 알림을 가진다.
--      쪽지 행 삭제 시 FK 확인 조회도 이 인덱스를 쓴다.
--
-- 재실행·불완전 상태
--   - 최초 적용: 위 객체가 하나도 없고 chk_notifications_type이 022 원본 정의이며 검증 완료(VALID)일 때만 변경한다.
--   - 재실행: 모든 객체가 아래 기대 정의와 정확히 같으면 아무것도 바꾸지 않는다.
--   - 그 밖의 상태(일부만 있음, 같은 이름의 다른 정의, 다른 타입의 message_id 등)는 데이터나 제약조건을 손대지 않고
--     진단 메시지와 함께 실패한다(전체 롤백). 수동으로 원인을 확인한 뒤 정리한다.
--   - 정의 비교는 같은 DB에 임시 테이블로 기대 제약조건을 만들어 pg_get_constraintdef 결과를 비교한다
--     (PostgreSQL 버전별 표현 차이를 하드코딩하지 않기 위해).
--
-- 잠금·제한 시간 (잠정값. 운영 실행 시 DB 담당자와 재검토)
--   - anonymous_messages(SHARE ROW EXCLUSIVE) → notifications(ACCESS EXCLUSIVE) 순서로 먼저 잠근다.
--     향후 쪽지 저장 트랜잭션(쪽지 INSERT 후 알림 INSERT)과 같은 순서라 교착 가능성을 줄인다.
--     잠금 동안 쪽지 저장과 알림 읽기·쓰기(Bot 선점 포함)가 잠시 대기한다.
--   - ADD COLUMN(기본값 없음)은 테이블을 다시 쓰지 않는다. CHECK 2개·FK 검증과 UNIQUE 인덱스 생성은 notifications를 스캔한다.
--   - lock_timeout 5s / statement_timeout 60s를 넘으면 오류로 전체 롤백된다(부분 적용 없음).
--     (073·074는 lock_timeout 10s, 073은 statement_timeout 120s를 썼다. 이번 변경은 대상 테이블이 하나라 더 짧게 둔다.)

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL search_path = public, pg_catalog;

DO $migration$
DECLARE
    notifications_oid regclass := to_regclass('public.notifications');
    messages_oid regclass := to_regclass('public.anonymous_messages');
    type_column_type text;
    post_column_type text;
    comment_column_type text;
    source_message_type text;
    source_message_attnum smallint;
    ref_type_old text;
    ref_type_new text;
    ref_target text;
    ref_index_predicate text;
    message_column record;
    current_type_def text;
    current_type_valid boolean;
    target_def text;
    target_valid boolean;
    fk_name_exists boolean;
    fk_ok boolean;
    message_fk_count integer;
    index_relation record;
    index_ok boolean;
    is_fresh boolean;
    is_complete boolean;
    pass integer;
BEGIN
    -- 0. 선행 객체 --------------------------------------------------------------------------
    IF notifications_oid IS NULL THEN
        RAISE EXCEPTION '079: public.notifications가 없습니다. 022_discord_bot_tables.sql을 먼저 적용하세요.';
    END IF;
    IF messages_oid IS NULL THEN
        RAISE EXCEPTION '079: public.anonymous_messages가 없습니다. 072_anonymous_messages.sql을 먼저 적용하세요.';
    END IF;

    -- 쪽지 저장과 같은 순서(쪽지 → 알림)로 잠근 뒤 검사와 변경을 같은 잠금 안에서 한다.
    LOCK TABLE public.anonymous_messages IN SHARE ROW EXCLUSIVE MODE;
    LOCK TABLE public.notifications IN ACCESS EXCLUSIVE MODE;

    SELECT format_type(a.atttypid, a.atttypmod) INTO type_column_type
    FROM pg_attribute a WHERE a.attrelid = notifications_oid AND a.attname = 'notification_type' AND NOT a.attisdropped;
    SELECT format_type(a.atttypid, a.atttypmod) INTO post_column_type
    FROM pg_attribute a WHERE a.attrelid = notifications_oid AND a.attname = 'post_id' AND NOT a.attisdropped;
    SELECT format_type(a.atttypid, a.atttypmod) INTO comment_column_type
    FROM pg_attribute a WHERE a.attrelid = notifications_oid AND a.attname = 'comment_id' AND NOT a.attisdropped;
    IF type_column_type IS NULL OR post_column_type IS NULL OR comment_column_type IS NULL THEN
        RAISE EXCEPTION '079: notifications에 notification_type/post_id/comment_id 컬럼이 모두 있어야 합니다 (현재 %, %, %).',
            type_column_type, post_column_type, comment_column_type;
    END IF;

    SELECT format_type(a.atttypid, a.atttypmod), a.attnum INTO source_message_type, source_message_attnum
    FROM pg_attribute a WHERE a.attrelid = messages_oid AND a.attname = 'message_id' AND NOT a.attisdropped;
    IF source_message_type IS DISTINCT FROM 'bigint' THEN
        RAISE EXCEPTION '079: anonymous_messages.message_id는 bigint여야 합니다 (현재 %).', source_message_type;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint c
        WHERE c.conrelid = messages_oid AND c.contype IN ('p', 'u') AND c.conkey = ARRAY[source_message_attnum]
    ) THEN
        RAISE EXCEPTION '079: anonymous_messages.message_id에 PRIMARY KEY 또는 UNIQUE 제약조건이 없습니다.';
    END IF;

    -- 기대 정의: 실제 컬럼 타입과 같은 임시 테이블에 만들어 이 DB가 표현하는 문자열을 얻는다.
    EXECUTE format(
        'CREATE TEMP TABLE pg_temp.migration_079_reference ('
        '  notification_type %s NOT NULL, post_id %s, comment_id %s, message_id bigint,'
        '  CONSTRAINT ref_type_old CHECK (notification_type IN (''COMMENT'', ''REPLY'', ''REACTION'')),'
        '  CONSTRAINT ref_type_new CHECK (notification_type IN (''COMMENT'', ''REPLY'', ''REACTION'', ''ANONYMOUS_MESSAGE'')),'
        '  CONSTRAINT ref_target CHECK ('
        '    (notification_type = ''ANONYMOUS_MESSAGE'' AND message_id IS NOT NULL AND post_id IS NULL AND comment_id IS NULL)'
        '    OR (notification_type <> ''ANONYMOUS_MESSAGE'' AND message_id IS NULL))'
        ') ON COMMIT DROP',
        type_column_type, post_column_type, comment_column_type);
    CREATE INDEX migration_079_reference_index
        ON pg_temp.migration_079_reference (message_id) WHERE message_id IS NOT NULL;

    SELECT pg_get_constraintdef(c.oid) INTO ref_type_old FROM pg_constraint c
    WHERE c.conrelid = 'pg_temp.migration_079_reference'::regclass AND c.conname = 'ref_type_old';
    SELECT pg_get_constraintdef(c.oid) INTO ref_type_new FROM pg_constraint c
    WHERE c.conrelid = 'pg_temp.migration_079_reference'::regclass AND c.conname = 'ref_type_new';
    SELECT pg_get_constraintdef(c.oid) INTO ref_target FROM pg_constraint c
    WHERE c.conrelid = 'pg_temp.migration_079_reference'::regclass AND c.conname = 'ref_target';
    SELECT pg_get_expr(i.indpred, i.indrelid) INTO ref_index_predicate FROM pg_index i
    WHERE i.indexrelid = 'pg_temp.migration_079_reference_index'::regclass;

    -- 1회차: 상태 판정(최초면 변경) / 2회차: 변경 결과가 기대 정의와 같은지 다시 확인
    FOR pass IN 1..2 LOOP
        SELECT a.attnum, format_type(a.atttypid, a.atttypmod) AS type_name, a.attnotnull, a.atthasdef,
               a.attidentity, a.attgenerated
          INTO message_column
        FROM pg_attribute a
        WHERE a.attrelid = notifications_oid AND a.attname = 'message_id' AND NOT a.attisdropped;

        SELECT pg_get_constraintdef(c.oid), c.convalidated INTO current_type_def, current_type_valid
        FROM pg_constraint c
        WHERE c.conrelid = notifications_oid AND c.conname = 'chk_notifications_type' AND c.contype = 'c';
        IF current_type_def IS NULL THEN
            RAISE EXCEPTION '079: notifications의 CHECK chk_notifications_type이 없습니다. 실제 스키마를 확인하세요.';
        END IF;

        SELECT pg_get_constraintdef(c.oid), c.convalidated INTO target_def, target_valid
        FROM pg_constraint c
        WHERE c.conrelid = notifications_oid AND c.conname = 'chk_notifications_message_target';
        IF NOT FOUND THEN
            target_def := NULL;
            target_valid := NULL;
        END IF;

        SELECT EXISTS (
            SELECT 1 FROM pg_constraint c
            WHERE c.conrelid = notifications_oid AND c.conname = 'fk_notifications_message_id'
        ) INTO fk_name_exists;
        SELECT EXISTS (
            SELECT 1 FROM pg_constraint c
            WHERE c.conrelid = notifications_oid AND c.conname = 'fk_notifications_message_id'
              AND c.contype = 'f' AND c.confrelid = messages_oid
              AND message_column.attnum IS NOT NULL
              AND c.conkey = ARRAY[message_column.attnum]
              AND c.confkey = ARRAY[source_message_attnum]
              AND c.confdeltype = 'c' AND c.confupdtype = 'a' AND c.confmatchtype = 's'
              AND NOT c.condeferrable AND c.convalidated
        ) INTO fk_ok;
        SELECT count(*) INTO message_fk_count
        FROM pg_constraint c
        WHERE c.conrelid = notifications_oid AND c.contype = 'f'
          AND message_column.attnum IS NOT NULL AND message_column.attnum = ANY (c.conkey);

        SELECT cls.oid, cls.relkind, i.indrelid, i.indisunique, i.indisvalid, i.indisready, i.indnatts,
               i.indkey[0] AS first_key, i.indexprs IS NULL AS no_expressions,
               pg_get_expr(i.indpred, i.indrelid) AS predicate, am.amname
          INTO index_relation
        FROM pg_class cls
        LEFT JOIN pg_index i ON i.indexrelid = cls.oid
        LEFT JOIN pg_am am ON am.oid = cls.relam
        WHERE cls.relnamespace = 'public'::regnamespace AND cls.relname = 'uq_notifications_anonymous_message';
        index_ok := FOUND
            AND index_relation.relkind = 'i' AND index_relation.indrelid = notifications_oid
            AND index_relation.indisunique AND index_relation.indisvalid AND index_relation.indisready
            AND index_relation.indnatts = 1 AND index_relation.first_key = message_column.attnum
            AND index_relation.no_expressions AND index_relation.predicate = ref_index_predicate
            AND index_relation.amname = 'btree';

        is_fresh := message_column.attnum IS NULL AND target_def IS NULL AND NOT fk_name_exists
            AND index_relation.oid IS NULL AND current_type_def = ref_type_old AND current_type_valid;
        is_complete := message_column.attnum IS NOT NULL
            AND message_column.type_name = 'bigint' AND NOT message_column.attnotnull
            AND NOT message_column.atthasdef AND message_column.attidentity = '' AND message_column.attgenerated = ''
            AND current_type_def = ref_type_new AND current_type_valid
            AND target_def = ref_target AND target_valid
            AND fk_ok AND message_fk_count = 1
            AND COALESCE(index_ok, FALSE);

        IF is_complete THEN
            IF pass = 1 THEN
                RAISE NOTICE '079: 이미 적용된 상태와 정확히 같습니다. 변경하지 않습니다.';
            END IF;
            EXIT;
        END IF;

        IF pass = 2 OR NOT is_fresh THEN
            RAISE EXCEPTION '079: 예상하지 못한 notifications 스키마입니다. 데이터와 제약조건을 변경하지 않고 중단합니다.'
                USING DETAIL = format(
                    'message_id 컬럼=%s(type=%s, not_null=%s, default=%s); chk_notifications_type=%s(validated=%s); '
                    'chk_notifications_message_target=%s(validated=%s); fk_notifications_message_id 이름 존재=%s, 기대 정의=%s, '
                    'message_id FK 개수=%s; uq_notifications_anonymous_message 존재=%s, 기대 정의=%s',
                    message_column.attnum IS NOT NULL, message_column.type_name, message_column.attnotnull,
                    message_column.atthasdef, current_type_def, current_type_valid, target_def, target_valid,
                    fk_name_exists, fk_ok, message_fk_count, index_relation.oid IS NOT NULL, COALESCE(index_ok, FALSE)),
                      HINT = '최초 적용(신규 객체 없음, chk_notifications_type 원본) 또는 완전 적용 상태에서만 실행할 수 있습니다.';
        END IF;

        -- 최초 적용 --------------------------------------------------------------------------
        -- 한 ALTER TABLE로 묶어 notifications 검증 스캔을 한 번에 끝낸다. 기존 행은 message_id가 모두 NULL이다.
        ALTER TABLE public.notifications
            ADD COLUMN message_id BIGINT,
            DROP CONSTRAINT chk_notifications_type,
            ADD CONSTRAINT chk_notifications_type
                CHECK (notification_type IN ('COMMENT', 'REPLY', 'REACTION', 'ANONYMOUS_MESSAGE')),
            ADD CONSTRAINT chk_notifications_message_target CHECK (
                (notification_type = 'ANONYMOUS_MESSAGE' AND message_id IS NOT NULL
                    AND post_id IS NULL AND comment_id IS NULL)
                OR (notification_type <> 'ANONYMOUS_MESSAGE' AND message_id IS NULL)
            ),
            ADD CONSTRAINT fk_notifications_message_id
                FOREIGN KEY (message_id) REFERENCES public.anonymous_messages(message_id) ON DELETE CASCADE;

        CREATE UNIQUE INDEX uq_notifications_anonymous_message
            ON public.notifications (message_id)
            WHERE message_id IS NOT NULL;

        COMMENT ON COLUMN public.notifications.message_id IS
            'ANONYMOUS_MESSAGE 알림의 대상 쪽지(#250). 쪽지 본문·발신자는 알림에 복사하지 않음. 같은 쪽지당 알림 1건.';
    END LOOP;
END
$migration$;

COMMIT;

-- 필요한 DB 권한 변화: 없음(기존 notifications 권한 그대로). 2단계 Backend는 notifications INSERT 시 message_id를 쓴다.
-- 3단계 Bot/Scheduler가 message_id로 쪽지를 조회하려면 anonymous_messages(·anonymous_conversations) SELECT 권한이 필요하다.
