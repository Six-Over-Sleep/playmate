-- Run after 076_quiz_xp_policy.sql and quiz table creation.
-- Existing XP history and completed sessions are preserved.
-- Apply while old application workers are stopped; deploy new backend afterwards.
BEGIN;
INSERT INTO xp_award_policies (activity_type, xp_amount)
VALUES ('QUIZ_COMPLETE', 1)
ON CONFLICT (activity_type) DO UPDATE SET xp_amount = EXCLUDED.xp_amount;
INSERT INTO xp_limit_policies (limit_key, limit_value)
VALUES ('QUIZ_CATEGORY_DAILY_XP', 20)
ON CONFLICT (limit_key) DO UPDATE SET limit_value = EXCLUDED.limit_value;
DROP INDEX IF EXISTS public.uq_quiz_xp_member_day;
-- Existing (member_id, event_key) uniqueness is retained. New keys are per session.
CREATE INDEX IF NOT EXISTS idx_quiz_sessions_xp_day
ON public.quiz_sessions (member_id, category_code, submitted_at)
WHERE status = 'completed' AND xp_earned > 0;
COMMIT;
