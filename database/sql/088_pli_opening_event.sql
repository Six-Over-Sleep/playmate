BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

CREATE TABLE IF NOT EXISTS public.pli_event_state (
    singleton boolean PRIMARY KEY DEFAULT TRUE CHECK (singleton),
    enabled boolean NOT NULL DEFAULT FALSE
);
INSERT INTO public.pli_event_state (singleton, enabled)
VALUES (TRUE, FALSE) ON CONFLICT (singleton) DO NOTHING;

CREATE TABLE IF NOT EXISTS public.pli_event_claims (
    spot_id text PRIMARY KEY CHECK (spot_id IN (
        'home-insight', 'meetup-list', 'career-reviews', 'study-wrong', 'study-stats',
        'linux-lobby', 'shuffle-ranking', 'game-records', 'restaurant-list', 'mypage-spec'
    )),
    member_id bigint UNIQUE REFERENCES public.members(member_id) ON DELETE SET NULL,
    claimed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
COMMIT;
