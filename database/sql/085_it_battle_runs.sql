-- PLAYMATE #303: persistent IT Battle run state.
-- Apply after 084_it_battle_seed.sql in development, with DB owner agreement.
-- Never modifies shared game tables; no game_* prefixed table is added.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
SELECT pg_advisory_xact_lock(hashtextextended('playmate.migration.085_it_battle_runs',0));

DO $preflight$
BEGIN
    IF to_regclass('public.it_battle_runs') IS NOT NULL
       AND obj_description(to_regclass('public.it_battle_runs'),'pg_class')
           IS DISTINCT FROM 'PLAYMATE issue #303 it_battle_runs v1' THEN
        RAISE EXCEPTION 'Unrecognized it_battle_runs table; refusing to overwrite';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.games WHERE slug='it-quiz'
        AND game_type='QUIZ' AND rules->'it_battle'->>'seed_batch'='ITB-303-v1') THEN
        RAISE EXCEPTION 'Apply IT Battle seed #303 before this migration';
    END IF;
END;
$preflight$;

CREATE TABLE IF NOT EXISTS public.it_battle_runs (
    match_id bigint PRIMARY KEY,
    member_id bigint NOT NULL,
    start_request_id uuid NOT NULL,
    status text NOT NULL DEFAULT 'RUNNING'
        CHECK (status IN ('RUNNING','VICTORY','DEFEAT','EXHAUSTED','ABANDONED','EXPIRED')),
    state jsonb NOT NULL CHECK (jsonb_typeof(state)='object'),
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    finished_at timestamptz,
    UNIQUE (member_id,start_request_id),
    FOREIGN KEY (match_id,member_id)
        REFERENCES public.game_match_players(match_id,member_id) ON DELETE CASCADE,
    CHECK (expires_at > created_at),
    CHECK ((status='RUNNING' AND finished_at IS NULL) OR
           (status<>'RUNNING' AND finished_at IS NOT NULL AND finished_at>=created_at))
);
COMMENT ON TABLE public.it_battle_runs IS 'PLAYMATE issue #303 it_battle_runs v1';
CREATE UNIQUE INDEX IF NOT EXISTS uq_it_battle_one_running
    ON public.it_battle_runs(member_id) WHERE status='RUNNING';
CREATE INDEX IF NOT EXISTS idx_it_battle_member_history
    ON public.it_battle_runs(member_id,match_id DESC);
COMMIT;
