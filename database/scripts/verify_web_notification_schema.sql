-- Issue #231: PostgreSQL 18 web notification schema verification.
-- Single read-only SELECT. No DDL/DML. Compare definitions with the inspected schema.
WITH expected_columns(table_name, column_name, data_type, nullable, max_length,
                      identity_flag, identity_kind, default_expr) AS (
    VALUES
        ('user_notifications', 'notification_id', 'bigint', 'NO', NULL, 'YES', 'BY DEFAULT', NULL),
        ('user_notifications', 'receiver_member_id', 'bigint', 'NO', NULL, 'NO', NULL, NULL),
        ('user_notifications', 'actor_member_id', 'bigint', 'YES', NULL, 'NO', NULL, NULL),
        ('user_notifications', 'notification_type', 'character varying', 'NO', 24, 'NO', NULL, NULL),
        ('user_notifications', 'title', 'character varying', 'NO', 150, 'NO', NULL, NULL),
        ('user_notifications', 'body', 'character varying', 'YES', 500, 'NO', NULL, NULL),
        ('user_notifications', 'post_id', 'bigint', 'YES', NULL, 'NO', NULL, NULL),
        ('user_notifications', 'comment_id', 'bigint', 'YES', NULL, 'NO', NULL, NULL),
        ('user_notifications', 'dm_message_id', 'bigint', 'YES', NULL, 'NO', NULL, NULL),
        ('user_notifications', 'achievement_id', 'bigint', 'YES', NULL, 'NO', NULL, NULL),
        ('user_notifications', 'event_key', 'character varying', 'YES', 160, 'NO', NULL, NULL),
        ('user_notifications', 'created_at', 'timestamp with time zone', 'NO', NULL, 'NO', NULL, 'now()'),
        ('user_notifications', 'read_at', 'timestamp with time zone', 'YES', NULL, 'NO', NULL, NULL),
        ('user_notifications', 'dismissed_at', 'timestamp with time zone', 'YES', NULL, 'NO', NULL, NULL),
        ('notification_preferences', 'member_id', 'bigint', 'NO', NULL, 'NO', NULL, NULL),
        ('notification_preferences', 'notification_type', 'character varying', 'NO', 24, 'NO', NULL, NULL),
        ('notification_preferences', 'enabled', 'boolean', 'NO', NULL, 'NO', NULL, 'true'),
        ('notification_preferences', 'updated_at', 'timestamp with time zone', 'NO', NULL, 'NO', NULL, 'now()')
), expected_constraints(table_name, constraint_name, definition) AS (
    VALUES
        ('user_notifications', 'user_notifications_pkey', 'PRIMARY KEY (notification_id)'),
        ('notification_preferences', 'notification_preferences_pkey', 'PRIMARY KEY (member_id, notification_type)'),
        ('notification_preferences', 'notification_preferences_member_id_fkey', 'FOREIGN KEY (member_id) REFERENCES members(member_id) ON DELETE CASCADE'),
        ('user_notifications', 'chk_user_notifications_type', 'CHECK (((notification_type)::text = ANY ((ARRAY[''COMMENT''::character varying, ''REPLY''::character varying, ''REACTION''::character varying, ''DM_MESSAGE''::character varying, ''ACHIEVEMENT''::character varying, ''SYSTEM''::character varying])::text[])))'),
        ('notification_preferences', 'chk_notification_preferences_type', 'CHECK (((notification_type)::text = ANY ((ARRAY[''COMMENT''::character varying, ''REPLY''::character varying, ''REACTION''::character varying, ''DM_MESSAGE''::character varying, ''ACHIEVEMENT''::character varying, ''SYSTEM''::character varying])::text[])))'),
        ('notification_preferences', 'chk_notification_preferences_system', 'CHECK ((((notification_type)::text <> ''SYSTEM''::text) OR enabled))'),
        ('user_notifications', 'chk_user_notifications_one_target', 'CHECK ((num_nonnulls(post_id, comment_id, dm_message_id, achievement_id) <= 1))'),
        ('user_notifications', 'chk_user_notifications_read_time', 'CHECK (((read_at IS NULL) OR (read_at >= created_at)))'),
        ('user_notifications', 'chk_user_notifications_dismiss_time', 'CHECK (((dismissed_at IS NULL) OR (dismissed_at >= created_at)))'),
        ('user_notifications', 'user_notifications_receiver_member_id_fkey', 'FOREIGN KEY (receiver_member_id) REFERENCES members(member_id) ON DELETE CASCADE'),
        ('user_notifications', 'user_notifications_actor_member_id_fkey', 'FOREIGN KEY (actor_member_id) REFERENCES members(member_id) ON DELETE SET NULL'),
        ('user_notifications', 'user_notifications_post_id_fkey', 'FOREIGN KEY (post_id) REFERENCES posts(post_id) ON DELETE SET NULL'),
        ('user_notifications', 'user_notifications_comment_id_fkey', 'FOREIGN KEY (comment_id) REFERENCES comments(comment_id) ON DELETE SET NULL'),
        ('user_notifications', 'user_notifications_dm_message_id_fkey', 'FOREIGN KEY (dm_message_id) REFERENCES dm_messages(message_id) ON DELETE SET NULL'),
        ('user_notifications', 'user_notifications_achievement_id_fkey', 'FOREIGN KEY (achievement_id) REFERENCES achievement_definitions(achievement_id) ON DELETE SET NULL')
), expected_indexes(index_name, definition) AS (
    VALUES
        ('idx_user_notifications_list', 'CREATE INDEX idx_user_notifications_list ON public.user_notifications USING btree (receiver_member_id, created_at DESC, notification_id DESC)'),
        ('idx_user_notifications_unread', 'CREATE INDEX idx_user_notifications_unread ON public.user_notifications USING btree (receiver_member_id, created_at DESC, notification_id DESC) WHERE ((read_at IS NULL) AND (dismissed_at IS NULL))'),
        ('uq_user_notifications_event', 'CREATE UNIQUE INDEX uq_user_notifications_event ON public.user_notifications USING btree (receiver_member_id, event_key) WHERE (event_key IS NOT NULL)')
), expected_source_columns(table_name, column_name) AS (
    VALUES
        ('members', 'member_id'),
        ('members', 'nickname'),
        ('members', 'member_status'),
        ('posts', 'post_id'),
        ('posts', 'board_id'),
        ('posts', 'author_member_id'),
        ('posts', 'post_type'),
        ('posts', 'title'),
        ('posts', 'deleted_at'),
        ('comments', 'comment_id'),
        ('comments', 'post_id'),
        ('comments', 'author_member_id'),
        ('comments', 'is_anonymous'),
        ('comments', 'body'),
        ('comments', 'parent_comment_id'),
        ('comments', 'reply_to_comment_id'),
        ('comments', 'deleted_at'),
        ('post_reactions', 'post_id'),
        ('post_reactions', 'member_id'),
        ('post_reactions', 'reaction_type'),
        ('comment_likes', 'comment_id'),
        ('comment_likes', 'member_id'),
        ('boards', 'board_id'),
        ('boards', 'deleted_at')
), actual_constraints AS (
    SELECT t.relname AS table_name, c.conname AS constraint_name,
           pg_get_constraintdef(c.oid) AS definition, c.convalidated
    FROM pg_constraint c
    JOIN pg_class t ON t.oid = c.conrelid
    JOIN pg_namespace n ON n.oid = t.relnamespace
    WHERE n.nspname = 'public'
), actual_indexes AS (
    SELECT i.indexname, i.indexdef, x.indisvalid, x.indisready
    FROM pg_indexes i
    JOIN pg_namespace n ON n.nspname = i.schemaname
    JOIN pg_class c ON c.relname = i.indexname AND c.relnamespace = n.oid
    JOIN pg_index x ON x.indexrelid = c.oid
    WHERE i.schemaname = 'public' AND i.tablename = 'user_notifications'
), checks AS (
    SELECT 'column:' || e.table_name || '.' || e.column_name AS check_name,
           COALESCE(a.data_type = e.data_type AND a.is_nullable = e.nullable
             AND a.character_maximum_length IS NOT DISTINCT FROM e.max_length
             AND a.is_identity = e.identity_flag
             AND a.identity_generation IS NOT DISTINCT FROM e.identity_kind
             AND a.column_default IS NOT DISTINCT FROM e.default_expr, FALSE) AS ok,
           COALESCE(a.data_type || ' / nullable=' || a.is_nullable, 'MISSING') AS detail
    FROM expected_columns e
    LEFT JOIN information_schema.columns a ON a.table_schema = 'public'
       AND a.table_name = e.table_name AND a.column_name = e.column_name
    UNION ALL
    SELECT 'constraint:' || e.constraint_name,
           COALESCE(a.convalidated AND
             regexp_replace(replace(a.definition, 'public.', ''), '[[:space:]]+', '', 'g') =
             regexp_replace(e.definition, '[[:space:]]+', '', 'g'), FALSE),
           COALESCE(a.definition, 'MISSING')
    FROM expected_constraints e
    LEFT JOIN actual_constraints a USING (table_name, constraint_name)
    UNION ALL
    SELECT 'index:' || e.index_name,
           COALESCE(a.indisvalid AND a.indisready AND a.indexdef = e.definition, FALSE),
           COALESCE(a.indexdef, 'MISSING')
    FROM expected_indexes e
    LEFT JOIN actual_indexes a ON a.indexname = e.index_name
    UNION ALL
    SELECT 'source:' || e.table_name || '.' || e.column_name,
           a.column_name IS NOT NULL, COALESCE(a.data_type, 'MISSING')
    FROM expected_source_columns e
    LEFT JOIN information_schema.columns a ON a.table_schema = 'public'
       AND a.table_name = e.table_name AND a.column_name = e.column_name
    UNION ALL
    SELECT 'cutover:game_badge_id absent', NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'user_notifications'
          AND column_name = 'game_badge_id'
    ), '059 cutover'
    UNION ALL
    SELECT 'separate:discord notifications', to_regclass('public.notifications') IS NOT NULL,
           'Discord queue remains separate'
)
SELECT check_name, CASE WHEN ok THEN 'PASS' ELSE 'FAIL' END AS status, detail
FROM checks
UNION ALL
SELECT 'TOTAL', CASE WHEN bool_and(ok) THEN 'PASS' ELSE 'FAIL' END,
       (count(*) FILTER (WHERE ok))::text || '/' || count(*)::text
FROM checks
UNION ALL
SELECT 'BASE_TABLE_COUNT', 'INFO', count(*)::text
FROM information_schema.tables
WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
ORDER BY check_name;
