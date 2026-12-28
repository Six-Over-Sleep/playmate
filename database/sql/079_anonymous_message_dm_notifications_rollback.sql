-- PLAYMATE 079 롤백: 익명 쪽지 DM 알림용 notifications 확장만 되돌린다 (#250)
--
-- 실행 전 운영 전제 (순서대로)
--   1) Backend의 쪽지 알림 등록 기능 플래그를 OFF로 바꾸고 배포해 새 ANONYMOUS_MESSAGE 알림이 생기지 않게 한다.
--   2) Scheduler·Gateway Bot·DM Lambda·Results Runner가 ANONYMOUS_MESSAGE 알림을 더 선점하지 않게 멈추거나
--      해당 유형을 처리하지 않는 버전으로 되돌리고, 진행 중인 notification_dm_deliveries 처리가 끝났는지 확인한다.
--   3) 남아 있는 ANONYMOUS_MESSAGE 알림은 이 파일이 지우지 않는다. 백업
--      (pg_dump --data-only -t public.notifications -t public.notification_dm_deliveries) 후
--      담당자 승인을 받아 별도로 정리한 다음 이 파일을 실행한다.
--
-- 동작
--   - anonymous_messages → notifications 순서로 잠근 뒤(079와 같은 순서) 검사한다. notifications는 ACCESS EXCLUSIVE라서
--     검사와 컬럼 삭제 사이에 새 알림이 끼어들 수 없다. 잠금을 lock_timeout 안에 못 얻으면 아무것도 바꾸지 않고 실패한다.
--   - ANONYMOUS_MESSAGE 알림 또는 message_id가 채워진 알림이 한 건이라도 있으면 중단한다(자동 삭제 없음).
--   - 079가 만든 객체만, 079의 정의와 같을 때만 지운다. 이름은 같지만 정의가 다르면 중단한다. DROP ... CASCADE는 쓰지 않는다.
--     검사 대상: message_id(bigint, NULL 허용, 기본값·identity·generated 없음), FK(대상·키·delete/update·match·지연·검증),
--     CHECK 2개(정의·검증), UNIQUE 인덱스(대상·btree·유효·키·부분 조건).
--   - PostgreSQL의 DROP COLUMN은 CASCADE 없이도 같은 테이블에서 그 컬럼에 걸린 인덱스·제약조건을 함께 지운다.
--     그래서 pg_depend로 message_id 컬럼과 079 인덱스에 의존하는 객체를 모두 찾고, 079가 만든 FK·CHECK·인덱스 외의
--     객체(다른 FK·CHECK·인덱스·뷰·기본값 등)가 하나라도 있으면 아무것도 지우지 않고 중단한다.
--   - chk_notifications_type을 022 원본 정의(COMMENT, REPLY, REACTION)로 되돌린다.
--   - 기존 COMMENT/REPLY/REACTION 알림과 notification_dm_deliveries 행은 변경하지 않는다.
--   - 이미 롤백된 상태에서 다시 실행하면 아무것도 바꾸지 않는다. 일부만 남은 상태도 남은 객체가 079 정의와 같으면 정리한다.
-- 운영 DB에서는 DB 담당자 승인 후에만 실행한다.

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL search_path = public, pg_catalog;

DO $rollback$
DECLARE
    notifications_oid regclass := to_regclass('public.notifications');
    messages_oid regclass := to_regclass('public.anonymous_messages');
    type_column_type text;
    post_column_type text;
    comment_column_type text;
    source_message_attnum smallint;
    ref_type_old text;
    ref_type_new text;
    ref_target text;
    ref_index_predicate text;
    message_column record;
    current_type_def text;
    current_type_valid boolean;
    target_oid oid;
    target_def text;
    target_valid boolean;
    fk_oid oid;
    fk_name_exists boolean;
    fk_ok boolean;
    index_relation record;
    index_ok boolean;
    column_ok boolean;
    unexpected_dependents text;
    anonymous_count bigint;
    referenced_count bigint := 0;
BEGIN
    IF notifications_oid IS NULL THEN
        RAISE EXCEPTION '079 롤백: public.notifications가 없습니다.';
    END IF;

    IF messages_oid IS NOT NULL THEN
        LOCK TABLE public.anonymous_messages IN SHARE ROW EXCLUSIVE MODE;
        SELECT a.attnum INTO source_message_attnum
        FROM pg_attribute a WHERE a.attrelid = messages_oid AND a.attname = 'message_id' AND NOT a.attisdropped;
    END IF;
    LOCK TABLE public.notifications IN ACCESS EXCLUSIVE MODE;

    SELECT format_type(a.atttypid, a.atttypmod) INTO type_column_type
    FROM pg_attribute a WHERE a.attrelid = notifications_oid AND a.attname = 'notification_type' AND NOT a.attisdropped;
    SELECT format_type(a.atttypid, a.atttypmod) INTO post_column_type
    FROM pg_attribute a WHERE a.attrelid = notifications_oid AND a.attname = 'post_id' AND NOT a.attisdropped;
    SELECT format_type(a.atttypid, a.atttypmod) INTO comment_column_type
    FROM pg_attribute a WHERE a.attrelid = notifications_oid AND a.attname = 'comment_id' AND NOT a.attisdropped;
    IF type_column_type IS NULL OR post_column_type IS NULL OR comment_column_type IS NULL THEN
        RAISE EXCEPTION '079 롤백: notifications에 notification_type/post_id/comment_id 컬럼이 모두 있어야 합니다.';
    END IF;

    EXECUTE format(
        'CREATE TEMP TABLE pg_temp.rollback_079_reference ('
        '  notification_type %s NOT NULL, post_id %s, comment_id %s, message_id bigint,'
        '  CONSTRAINT ref_type_old CHECK (notification_type IN (''COMMENT'', ''REPLY'', ''REACTION'')),'
        '  CONSTRAINT ref_type_new CHECK (notification_type IN (''COMMENT'', ''REPLY'', ''REACTION'', ''ANONYMOUS_MESSAGE'')),'
        '  CONSTRAINT ref_target CHECK ('
        '    (notification_type = ''ANONYMOUS_MESSAGE'' AND message_id IS NOT NULL AND post_id IS NULL AND comment_id IS NULL)'
        '    OR (notification_type <> ''ANONYMOUS_MESSAGE'' AND message_id IS NULL))'
        ') ON COMMIT DROP',
        type_column_type, post_column_type, comment_column_type);
    CREATE INDEX rollback_079_reference_index
        ON pg_temp.rollback_079_reference (message_id) WHERE message_id IS NOT NULL;
    SELECT pg_get_constraintdef(c.oid) INTO ref_type_old FROM pg_constraint c
    WHERE c.conrelid = 'pg_temp.rollback_079_reference'::regclass AND c.conname = 'ref_type_old';
    SELECT pg_get_constraintdef(c.oid) INTO ref_type_new FROM pg_constraint c
    WHERE c.conrelid = 'pg_temp.rollback_079_reference'::regclass AND c.conname = 'ref_type_new';
    SELECT pg_get_constraintdef(c.oid) INTO ref_target FROM pg_constraint c
    WHERE c.conrelid = 'pg_temp.rollback_079_reference'::regclass AND c.conname = 'ref_target';
    SELECT pg_get_expr(i.indpred, i.indrelid) INTO ref_index_predicate FROM pg_index i
    WHERE i.indexrelid = 'pg_temp.rollback_079_reference_index'::regclass;

    -- 현재 상태 ------------------------------------------------------------------------------
    SELECT a.attnum, format_type(a.atttypid, a.atttypmod) AS type_name, a.attnotnull, a.atthasdef,
           a.attidentity, a.attgenerated
      INTO message_column
    FROM pg_attribute a
    WHERE a.attrelid = notifications_oid AND a.attname = 'message_id' AND NOT a.attisdropped;
    column_ok := message_column.type_name = 'bigint' AND NOT message_column.attnotnull AND NOT message_column.atthasdef
        AND message_column.attidentity = '' AND message_column.attgenerated = '';

    SELECT pg_get_constraintdef(c.oid), c.convalidated INTO current_type_def, current_type_valid FROM pg_constraint c
    WHERE c.conrelid = notifications_oid AND c.conname = 'chk_notifications_type' AND c.contype = 'c';
    SELECT c.oid, pg_get_constraintdef(c.oid), c.convalidated INTO target_oid, target_def, target_valid
    FROM pg_constraint c
    WHERE c.conrelid = notifications_oid AND c.conname = 'chk_notifications_message_target';
    SELECT c.oid INTO fk_oid FROM pg_constraint c
    WHERE c.conrelid = notifications_oid AND c.conname = 'fk_notifications_message_id';
    fk_name_exists := fk_oid IS NOT NULL;
    SELECT EXISTS (
        SELECT 1 FROM pg_constraint c
        WHERE c.oid = fk_oid AND c.contype = 'f' AND c.confrelid = messages_oid
          AND message_column.attnum IS NOT NULL AND c.conkey = ARRAY[message_column.attnum]
          AND c.confkey = ARRAY[source_message_attnum]
          AND c.confdeltype = 'c' AND c.confupdtype = 'a' AND c.confmatchtype = 's'
          AND NOT c.condeferrable AND c.convalidated
    ) INTO fk_ok;
    SELECT cls.oid, cls.relkind, i.indrelid, i.indisunique, i.indisvalid, i.indisready, i.indnatts,
           i.indkey[0] AS first_key, i.indexprs IS NULL AS no_expressions,
           pg_get_expr(i.indpred, i.indrelid) AS predicate, am.amname
      INTO index_relation
    FROM pg_class cls
    LEFT JOIN pg_index i ON i.indexrelid = cls.oid
    LEFT JOIN pg_am am ON am.oid = cls.relam
    WHERE cls.relnamespace = 'public'::regnamespace AND cls.relname = 'uq_notifications_anonymous_message';
    index_ok := index_relation.relkind = 'i' AND index_relation.indrelid = notifications_oid
        AND index_relation.indisunique AND index_relation.indisvalid AND index_relation.indisready
        AND index_relation.indnatts = 1 AND index_relation.first_key = message_column.attnum
        AND index_relation.no_expressions AND index_relation.predicate = ref_index_predicate
        AND index_relation.amname = 'btree';

    IF message_column.attnum IS NULL AND target_def IS NULL AND NOT fk_name_exists
       AND index_relation.oid IS NULL AND current_type_def = ref_type_old AND current_type_valid THEN
        RAISE NOTICE '079 롤백: 이미 079 적용 전 상태입니다. 변경하지 않습니다.';
        RETURN;
    END IF;

    -- message_id 컬럼 또는 079 인덱스에 의존하는 객체 중 079가 만든 것이 아닌 객체.
    -- (FK·CHECK는 컬럼에, 인덱스는 컬럼에 'a'로 의존한다. 다른 FK·CHECK·인덱스·뷰·기본값·통계 객체도 여기서 잡힌다.)
    SELECT string_agg(pg_describe_object(d.classid, d.objid, d.objsubid), ', '
                      ORDER BY pg_describe_object(d.classid, d.objid, d.objsubid))
      INTO unexpected_dependents
    FROM pg_depend d
    WHERE d.deptype IN ('n', 'a')
      AND d.refclassid = 'pg_class'::regclass
      AND ((message_column.attnum IS NOT NULL AND d.refobjid = notifications_oid
            AND d.refobjsubid = message_column.attnum)
           OR (index_relation.oid IS NOT NULL AND d.refobjid = index_relation.oid))
      -- 079 객체가 없을 때 NULL 비교로 제외 조건이 NULL이 되어 다른 객체를 놓치지 않도록 IS NOT DISTINCT FROM을 쓴다.
      AND NOT (d.classid = 'pg_constraint'::regclass
               AND (d.objid IS NOT DISTINCT FROM fk_oid OR d.objid IS NOT DISTINCT FROM target_oid))
      AND NOT (d.classid = 'pg_class'::regclass AND d.objid IS NOT DISTINCT FROM index_relation.oid);

    -- 079가 만든 정의와 다르거나 다른 객체가 message_id에 의존하면 지우지 않고 중단한다.
    IF (message_column.attnum IS NOT NULL AND NOT COALESCE(column_ok, FALSE))
       OR (target_def IS NOT NULL AND (target_def <> ref_target OR NOT target_valid))
       OR (fk_name_exists AND NOT fk_ok)
       OR (index_relation.oid IS NOT NULL AND NOT COALESCE(index_ok, FALSE))
       OR current_type_def IS NULL OR NOT current_type_valid
       OR current_type_def NOT IN (ref_type_old, ref_type_new)
       OR unexpected_dependents IS NOT NULL THEN
        RAISE EXCEPTION '079 롤백: 079가 만든 정의와 다른 객체가 있어 중단합니다. 수동으로 확인하세요.'
            USING DETAIL = format(
                'message_id 존재=%s(type=%s, not_null=%s, default=%s, identity=%s, generated=%s); '
                'chk_notifications_type=%s(validated=%s); chk_notifications_message_target=%s(validated=%s); '
                'fk_notifications_message_id 이름 존재=%s, 079 정의=%s; '
                'uq_notifications_anonymous_message 존재=%s, 079 정의=%s; 079 외 의존 객체=%s',
                message_column.attnum IS NOT NULL, message_column.type_name, message_column.attnotnull,
                message_column.atthasdef, message_column.attidentity, message_column.attgenerated,
                current_type_def, current_type_valid, target_def, target_valid, fk_name_exists, fk_ok,
                index_relation.oid IS NOT NULL, COALESCE(index_ok, FALSE), COALESCE(unexpected_dependents, '없음'));
    END IF;

    -- 신규 알림 데이터가 있으면 중단한다(잠금 중이라 이 검사 뒤 새 행이 생기지 않는다).
    SELECT count(*) INTO anonymous_count FROM public.notifications WHERE notification_type = 'ANONYMOUS_MESSAGE';
    IF message_column.attnum IS NOT NULL THEN
        EXECUTE 'SELECT count(*) FROM public.notifications WHERE message_id IS NOT NULL' INTO referenced_count;
    END IF;
    IF anonymous_count > 0 OR referenced_count > 0 THEN
        RAISE EXCEPTION '079 롤백 중단: ANONYMOUS_MESSAGE 알림 %건, message_id가 있는 알림 %건이 남아 있습니다.',
            anonymous_count, referenced_count
            USING HINT = '기능 플래그 OFF·발송 중단 후 백업하고, 승인을 받아 해당 알림을 별도로 정리한 뒤 다시 실행하세요. '
                         '이 파일은 알림을 자동 삭제하지 않습니다.';
    END IF;

    -- 079 객체 제거 (CASCADE 없음) ------------------------------------------------------------
    IF index_relation.oid IS NOT NULL THEN
        DROP INDEX public.uq_notifications_anonymous_message;
    END IF;
    IF fk_name_exists THEN
        ALTER TABLE public.notifications DROP CONSTRAINT fk_notifications_message_id;
    END IF;
    IF target_def IS NOT NULL THEN
        ALTER TABLE public.notifications DROP CONSTRAINT chk_notifications_message_target;
    END IF;
    IF current_type_def = ref_type_new THEN
        ALTER TABLE public.notifications
            DROP CONSTRAINT chk_notifications_type,
            ADD CONSTRAINT chk_notifications_type
                CHECK (notification_type IN ('COMMENT', 'REPLY', 'REACTION'));
    END IF;
    IF message_column.attnum IS NOT NULL THEN
        -- 위에서 079 외 의존 객체가 없음을 확인했고 079 객체는 이미 지웠으므로, 여기서 함께 지워지는 객체는 없다.
        ALTER TABLE public.notifications DROP COLUMN message_id;
    END IF;
END
$rollback$;

COMMIT;
