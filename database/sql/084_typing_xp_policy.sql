-- #306: Typing first-completion rewards; existing balances and policies are preserved.
-- Requires 023/025/027 and UNIQUE(member_id, event_key) on member_xp_history.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

INSERT INTO public.xp_award_policies (activity_type, xp_amount)
VALUES ('TYPING_EASY', 10), ('TYPING_NORMAL', 20), ('TYPING_HARD', 30)
ON CONFLICT (activity_type) DO NOTHING;

INSERT INTO public.xp_limit_policies (limit_key, limit_value)
VALUES ('TYPING_DAILY_XP', 150)
ON CONFLICT (limit_key) DO NOTHING;

DO $$ BEGIN
    IF (SELECT count(*) FROM public.xp_award_policies
        WHERE activity_type IN ('TYPING_EASY', 'TYPING_NORMAL', 'TYPING_HARD') AND xp_amount > 0) <> 3
       OR NOT EXISTS (SELECT 1 FROM public.xp_limit_policies
                      WHERE limit_key = 'TYPING_DAILY_XP' AND limit_value > 0) THEN
        RAISE EXCEPTION 'Positive typing XP policies required';
    END IF;
END $$;
COMMIT;
