"""Read-only GameZone queries over finalized records; no XP or game mutations."""
from __future__ import annotations

# All dynamic values are bound; the CTE is shared by rankings and personal history.
# A dedicated provisional board is used for solo-v1, NOT the legacy official view.
ENTRIES = """
WITH base AS (
    SELECT g.slug, g.status AS catalog_status, m.match_id, m.game_mode,
           m.status AS match_status, m.finished_at, m.winner_member_id,
           m.rules_snapshot->>'record_schema' AS record_schema,
           m.rules_snapshot->>'difficulty' AS solo_difficulty,
           m.rules_snapshot#>>'{problem,difficulty}' AS battle_difficulty,
           p.member_id, p.cohort_id, p.score,
           CASE WHEN g.slug='code-challenge' AND m.game_mode='DUEL' AND m.started_at IS NOT NULL
                THEN GREATEST(0, floor(EXTRACT(EPOCH FROM (m.finished_at-m.started_at))*1000)::bigint)
                ELSE p.duration_ms END AS duration_ms,
           p.is_valid, p.finalized_at
    FROM public.game_matches m
    JOIN public.games g ON g.game_id=m.game_id
    JOIN public.game_match_players p ON p.match_id=m.match_id
    WHERE g.slug = ANY(%(slugs)s::text[])
      AND (%(game)s::text IS NULL OR g.slug=%(game)s)
      AND (%(owner)s::bigint IS NULL OR p.member_id=%(owner)s)
      AND m.status IN ('FINISHED','EXPIRED') AND m.finished_at IS NOT NULL
      AND (%(since)s::timestamptz IS NULL OR m.finished_at >= %(since)s)
), entries AS (
    SELECT b.*, b.solo_difficulty AS difficulty,
           CASE WHEN a.is_correct THEN 'WIN' ELSE 'LOSS' END AS outcome,
           a.submission#>>'{details,practice}' = 'true' AS practice,
           CASE WHEN b.slug='typing-race' AND b.duration_ms > 0 AND a.is_correct
                     AND jsonb_typeof(a.submission#>'{details,correct_chars}')='number'
                THEN round(60000 * (a.submission#>>'{details,correct_chars}')::numeric / b.duration_ms, 2)
                ELSE NULL END AS cpm,
           NULL::integer AS cleared_count,
           a.is_correct AND a.submission#>>'{details,practice}'='false'
             AND b.duration_ms > 0 AND b.catalog_status<>'ARCHIVED' AS rank_eligible
    FROM base b JOIN public.game_attempts a
      ON a.match_id=b.match_id AND a.member_id=b.member_id AND a.attempt_no=1
    WHERE b.slug IN ('typing-race','maze') AND b.game_mode='SOLO'
      AND b.match_status='FINISHED' AND b.finalized_at IS NOT NULL
      AND b.record_schema='solo-v1' AND a.submission->>'record_schema'='solo-v1'
      AND a.submission#>>'{details,practice}' IN ('true','false')
      AND ((a.is_correct IS TRUE AND a.submission->>'outcome'='SUCCESS')
        OR (a.is_correct IS FALSE AND a.submission->>'outcome'='FAILURE'))
    UNION ALL
    SELECT b.*, r.difficulty,
           CASE WHEN r.run_status='CLEARED' OR
                     (r.play_mode='TIME_ATTACK' AND r.cleared_count>0 AND r.cleared_count=
                      CASE WHEN jsonb_typeof(r.result->'total')='number' THEN (r.result->>'total')::numeric END)
                THEN 'WIN' ELSE 'LOSS' END,
           FALSE, NULL::numeric, r.cleared_count::integer,
           r.play_mode='TIME_ATTACK' AND b.catalog_status<>'ARCHIVED' AND b.duration_ms IS NOT NULL
    FROM base b JOIN public.linux_quest_runs r ON r.match_id=b.match_id AND r.member_id=b.member_id
    WHERE b.slug='linux-quest' AND b.game_mode='SOLO' AND b.is_valid IS TRUE AND b.finalized_at IS NOT NULL
      AND r.finished_at IS NOT NULL
      AND ((r.play_mode='STORY' AND r.run_status='CLEARED' AND b.match_status='FINISHED')
        OR (r.play_mode='TIME_ATTACK' AND r.run_status IN ('FINISHED','EXPIRED')))
    UNION ALL
    SELECT b.*, r.state->>'mode', CASE WHEN r.status='VICTORY' THEN 'WIN' ELSE 'LOSS' END,
           NOT COALESCE(r.state->>'rank_scope'='official' AND r.state->>'rank_version'=%(it_version)s,FALSE),
           NULL::numeric, NULL::integer,
           b.catalog_status='PUBLISHED' AND r.state->>'rank_scope'='official'
               AND r.state->>'rank_version'=%(it_version)s AND b.score IS NOT NULL
    FROM base b JOIN public.it_battle_runs r ON r.match_id=b.match_id AND r.member_id=b.member_id
    WHERE b.slug='it-quiz' AND b.game_mode='SOLO' AND b.match_status='FINISHED'
      AND r.status IN ('VICTORY','DEFEAT') AND r.finished_at IS NOT NULL AND b.finalized_at IS NOT NULL
    UNION ALL
    SELECT b.*, r.difficulty, CASE WHEN r.run_status='CLEARED' THEN 'WIN' ELSE 'LOSS' END,
           NOT r.is_ranked, NULL::numeric, NULL::integer,
           r.is_ranked AND r.run_status='CLEARED' AND r.score_policy_version=%(block_version)s
              AND b.is_valid IS TRUE AND b.score IS NOT NULL AND b.catalog_status<>'ARCHIVED'
    FROM base b JOIN public.python_block_runs r ON r.match_id=b.match_id AND r.member_id=b.member_id
    WHERE b.slug='python-block' AND b.game_mode='SOLO' AND b.finalized_at IS NOT NULL
      AND r.finished_at IS NOT NULL AND r.run_status IN ('CLEARED','FAILED','EXPIRED')
    UNION ALL
    SELECT b.*, CASE b.battle_difficulty WHEN '1' THEN 'EASY'
                  WHEN '3' THEN 'NORMAL' WHEN '5' THEN 'HARD' END,
           CASE WHEN b.winner_member_id IS NULL THEN 'DRAW'
                WHEN b.winner_member_id=b.member_id THEN 'WIN' ELSE 'LOSS' END,
           FALSE, NULL::numeric, NULL::integer, b.catalog_status<>'ARCHIVED'
    FROM base b
    WHERE b.slug='code-challenge' AND b.game_mode='DUEL' AND b.match_status='FINISHED'
)
"""

# Tie-breakers are part of ranking only when the underlying game defines them.
RANKINGS = ENTRIES + """
, affiliation AS (
    SELECT e.cohort_id, c.institution_id
    FROM public.member_enrollments e JOIN public.cohorts c USING (cohort_id)
    WHERE e.member_id=%(member_id)s AND e.enrollment_status IN ('ACTIVE','COMPLETED')
    ORDER BY (e.enrollment_status='ACTIVE') DESC,e.cohort_id DESC LIMIT 1
), eligible AS (
    SELECT e.* FROM entries e
    JOIN public.members mb ON mb.member_id=e.member_id AND mb.member_status='ACTIVE'
    JOIN public.cohorts c ON c.cohort_id=e.cohort_id
    WHERE e.rank_eligible IS TRUE AND NOT e.practice
      AND (%(scope)s='all' OR (%(scope)s='cohort' AND e.cohort_id=(SELECT cohort_id FROM affiliation))
          OR (%(scope)s='institution' AND c.institution_id=(SELECT institution_id FROM affiliation)))
      AND CASE e.slug
          WHEN 'typing-race' THEN e.difficulty=COALESCE(%(difficulty)s,'NORMAL') AND e.cpm > 0
          WHEN 'maze' THEN e.difficulty=COALESCE(%(difficulty)s,'INTERMEDIATE')
          WHEN 'linux-quest' THEN e.difficulty=COALESCE(%(difficulty)s,'NORMAL')
          WHEN 'it-quiz' THEN e.difficulty=COALESCE(%(difficulty)s,'medium')
          ELSE (%(difficulty)s::text IS NULL OR e.difficulty=%(difficulty)s) END
), best_candidates AS (
    SELECT slug,member_id,finished_at,match_id,
           CASE slug WHEN 'typing-race' THEN cpm WHEN 'maze' THEN -duration_ms::numeric
                     WHEN 'linux-quest' THEN cleared_count::numeric ELSE score::numeric END AS key1,
           CASE WHEN slug='linux-quest' THEN score::numeric ELSE 0::numeric END AS key2,
           CASE WHEN slug='linux-quest' THEN -duration_ms::numeric ELSE 0::numeric END AS key3
    FROM eligible WHERE slug NOT IN ('python-block','code-challenge')
), best AS (
    SELECT *,row_number() OVER (PARTITION BY slug,member_id
             ORDER BY key1 DESC,key2 DESC,key3 DESC,finished_at ASC,match_id ASC) AS choice
    FROM best_candidates
), totals AS (
    SELECT slug,member_id,key1,key2,key3,finished_at FROM best WHERE choice=1
    UNION ALL
    SELECT slug,member_id,SUM(score)::numeric,0::numeric,0::numeric,MIN(finished_at)
    FROM eligible WHERE slug='python-block' GROUP BY slug,member_id
    UNION ALL
    SELECT slug,member_id,COUNT(*) FILTER (WHERE outcome='WIN')::numeric,
           COUNT(*) FILTER (WHERE outcome='WIN')::numeric/COUNT(*),0::numeric,MIN(finished_at)
    FROM eligible WHERE slug='code-challenge' GROUP BY slug,member_id
), ranked AS (
    SELECT t.*,COALESCE(NULLIF(TRIM(m.nickname),''),'회원') AS nickname,
           RANK() OVER (PARTITION BY slug ORDER BY key1 DESC,key2 DESC,key3 DESC) AS rank,
           ROW_NUMBER() OVER (PARTITION BY slug ORDER BY key1 DESC,key2 DESC,key3 DESC,finished_at, t.member_id) AS position,
           COUNT(*) OVER (PARTITION BY slug) AS total_participants
    FROM totals t JOIN public.members m ON m.member_id=t.member_id
), counts AS (
    SELECT slug,MAX(total_participants) AS total_participants FROM ranked GROUP BY slug
), selected AS (
    SELECT * FROM ranked WHERE (position > %(offset)s AND position <= %(offset)s + %(limit)s)
       OR member_id=%(member_id)s
)
SELECT c.slug,c.total_participants,s.member_id,s.nickname,s.rank,s.position,s.key1,s.key2,s.key3
FROM counts c LEFT JOIN selected s USING(slug) ORDER BY c.slug,s.position
"""

STATS = ENTRIES + """
SELECT slug, COUNT(*) AS total,
       COUNT(*) FILTER (WHERE outcome='WIN') AS wins,
       COUNT(*) FILTER (WHERE outcome='LOSS') AS losses,
       COUNT(*) FILTER (WHERE outcome='DRAW') AS draws,
       COUNT(*) FILTER (WHERE practice) AS practice_count,
       COUNT(*) FILTER (WHERE practice AND outcome='WIN') AS practice_wins,
       COALESCE(SUM(duration_ms),0)::bigint AS duration_ms
FROM entries GROUP BY slug
"""
XP = """
SELECT source_type,COALESCE(SUM(xp_change),0)::bigint AS xp
FROM public.member_xp_history WHERE member_id=%(owner)s AND source_type=ANY(%(sources)s::text[])
GROUP BY source_type
"""
OVERALL_RANKINGS = """
WITH affiliations AS (
    SELECT DISTINCT ON (e.member_id)
           e.member_id, e.cohort_id, c.institution_id
    FROM public.member_enrollments e
    JOIN public.cohorts c USING (cohort_id)
    WHERE e.enrollment_status IN ('ACTIVE', 'COMPLETED')
      AND %(scope)s <> 'all'
    ORDER BY e.member_id,
             (e.enrollment_status = 'ACTIVE') DESC,
             e.cohort_id DESC
), viewer AS (
    SELECT cohort_id, institution_id
    FROM affiliations
    WHERE member_id = %(member_id)s
), totals AS (
    SELECT h.member_id,
           SUM(h.xp_change)::bigint AS xp
    FROM public.member_xp_history h
    JOIN public.members m
      ON m.member_id = h.member_id
    LEFT JOIN affiliations a
      ON a.member_id = h.member_id
    WHERE m.member_status = 'ACTIVE'
      AND h.source_type = ANY(%(sources)s::text[])
      AND (
          %(since_date)s::date IS NULL
          OR h.activity_date >= %(since_date)s::date
      )
      AND h.activity_date <= %(as_of)s::date
      AND (
          %(scope)s = 'all'
          OR (
              %(scope)s = 'cohort'
              AND a.cohort_id = (
                  SELECT cohort_id FROM viewer
              )
          )
          OR (
              %(scope)s = 'institution'
              AND a.institution_id = (
                  SELECT institution_id FROM viewer
              )
          )
      )
    GROUP BY h.member_id
    HAVING SUM(h.xp_change) > 0
), ranked AS (
    SELECT t.member_id,
           COALESCE(
               NULLIF(TRIM(m.nickname), ''),
               'Member'
           ) AS nickname,
           t.xp,
           RANK() OVER (
               ORDER BY t.xp DESC
           ) AS rank,
           ROW_NUMBER() OVER (
               ORDER BY t.xp DESC, t.member_id ASC
           ) AS position
    FROM totals t
    JOIN public.members m USING (member_id)
), counts AS (
    SELECT COUNT(*) AS total_participants
    FROM ranked
), selected AS (
    SELECT *
    FROM ranked
    WHERE (
        position > %(offset)s
        AND position <= %(offset)s + %(limit)s
    )
    OR member_id = %(member_id)s
)
SELECT c.total_participants,
       s.member_id,
       s.nickname,
       s.xp,
       s.rank,
       s.position
FROM counts c
LEFT JOIN selected s ON TRUE
ORDER BY s.position
"""

RECORDS = ENTRIES + """
, page AS (
    SELECT slug,match_id::text AS match_id,difficulty,outcome,practice,duration_ms,score,cpm,finished_at
    FROM entries ORDER BY finished_at DESC,entries.match_id DESC LIMIT %(limit)s OFFSET %(offset)s
)
SELECT (SELECT COUNT(*) FROM entries) AS total,
       COALESCE((SELECT jsonb_agg(to_jsonb(p) ORDER BY p.finished_at DESC,p.match_id::bigint DESC) FROM page p),'[]'::jsonb) AS items
"""
