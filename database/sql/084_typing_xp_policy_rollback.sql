-- Stop typing reward requests before running. Preserve all XP history and balances.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
DELETE FROM public.xp_award_policies
WHERE activity_type IN ('TYPING_EASY', 'TYPING_NORMAL', 'TYPING_HARD');
DELETE FROM public.xp_limit_policies WHERE limit_key = 'TYPING_DAILY_XP';
COMMIT;
