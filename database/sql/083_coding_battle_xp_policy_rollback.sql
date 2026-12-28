BEGIN;

-- Remove only Coding Battle XP policies.
-- Preserve existing XP history and member levels.

DELETE FROM public.xp_limit_policies
WHERE limit_key = 'CODING_BATTLE_DAILY_XP';

DELETE FROM public.xp_award_policies
WHERE activity_type IN (
    'CODING_BATTLE_EASY',
    'CODING_BATTLE_NORMAL',
    'CODING_BATTLE_HARD'
);

COMMIT;
