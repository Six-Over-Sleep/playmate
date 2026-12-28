BEGIN;

-- Issue #301: Coding Battle XP policies.
-- Reuse the existing XP policy tables.

INSERT INTO public.xp_award_policies (
    activity_type,
    xp_amount
)
VALUES
    ('CODING_BATTLE_EASY', 10),
    ('CODING_BATTLE_NORMAL', 20),
    ('CODING_BATTLE_HARD', 30)
ON CONFLICT (activity_type) DO NOTHING;

INSERT INTO public.xp_limit_policies (
    limit_key,
    limit_value
)
VALUES
    ('CODING_BATTLE_DAILY_XP', 150)
ON CONFLICT (limit_key) DO NOTHING;

COMMIT;
