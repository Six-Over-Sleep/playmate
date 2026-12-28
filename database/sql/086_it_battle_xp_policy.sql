-- PLAYMATE #303: existing overall XP policy rows only. Apply after 085.
-- No new table, no XP credited by migration, no existing policy overwritten.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
SELECT pg_advisory_xact_lock(hashtextextended('playmate.migration.086_it_battle_xp_policy',0));
DO $pre$
BEGIN
  IF to_regclass('public.it_battle_runs') IS NULL
     OR obj_description(to_regclass('public.it_battle_runs'),'pg_class')
        IS DISTINCT FROM 'PLAYMATE issue #303 it_battle_runs v1'
     OR to_regclass('public.xp_award_policies') IS NULL
     OR to_regclass('public.xp_limit_policies') IS NULL
     OR to_regclass('public.member_xp_history') IS NULL
     OR to_regclass('public.member_levels') IS NULL
     OR to_regclass('public.level_policies') IS NULL THEN
    RAISE EXCEPTION 'Apply existing XP schema and IT Battle 085 first';
  END IF;
END;
$pre$;

INSERT INTO public.xp_award_policies(activity_type,xp_amount)
VALUES ('IT_BATTLE_EASY',10),('IT_BATTLE_NORMAL',20),('IT_BATTLE_HARD',30)
ON CONFLICT(activity_type) DO NOTHING;
INSERT INTO public.xp_limit_policies(limit_key,limit_value)
VALUES ('IT_BATTLE_DAILY_XP',60)
ON CONFLICT(limit_key) DO NOTHING;

DO $verify$
BEGIN
  IF (SELECT count(*) FROM public.xp_award_policies
      WHERE (activity_type,xp_amount) IN (('IT_BATTLE_EASY',10),('IT_BATTLE_NORMAL',20),('IT_BATTLE_HARD',30))) <> 3
     OR NOT EXISTS (SELECT 1 FROM public.xp_limit_policies
        WHERE limit_key='IT_BATTLE_DAILY_XP' AND limit_value=60) THEN
    RAISE EXCEPTION 'IT Battle XP policy values differ; not overwriting existing configuration';
  END IF;
END;
$verify$;
COMMIT;
