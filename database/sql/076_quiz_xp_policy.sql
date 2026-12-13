-- Apply after existing XP migrations and create_quiz_tables.sql.
-- Set the fixed reward for completing all 20 questions to 20 XP.
BEGIN;
INSERT INTO xp_award_policies (activity_type, xp_amount)
VALUES ('QUIZ_COMPLETE', 20)
ON CONFLICT (activity_type)
DO UPDATE SET xp_amount = EXCLUDED.xp_amount;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM xp_award_policies
                   WHERE activity_type = 'QUIZ_COMPLETE' AND xp_amount > 0) THEN
        RAISE EXCEPTION 'Positive QUIZ_COMPLETE policy required';
    END IF;
END $$;
-- Enforce one history record per member and Korean activity date, across categories.
CREATE UNIQUE INDEX IF NOT EXISTS uq_quiz_xp_member_day
ON public.member_xp_history (member_id, activity_date)
WHERE activity_type = 'QUIZ_COMPLETE';
COMMIT;