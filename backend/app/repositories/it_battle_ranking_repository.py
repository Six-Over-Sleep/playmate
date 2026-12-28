"""Read-only, parameterized IT Battle rankings over existing persisted runs."""
from app.it_battle.ranking import VERSION

# Historic Step 4/5 games lack rank metadata and are practice only.
# Keep future policy versions and malformed metadata out of this leaderboard.
SCOPE = """((r.state->>'rank_scope' = %(scope)s
                AND r.state->>'rank_version' = %(version)s)
           OR (%(scope)s = 'practice'
                AND r.state->>'rank_scope' IS NULL
                AND r.state->>'rank_version' IS NULL))"""

# Interpolate only the static SCOPE predicate; request values stay bound parameters.
# Keep the full CTE in one string so schema coverage can recognize its aliases.
LEADERBOARD_SQL = f"""
WITH candidates AS (
    SELECT r.member_id, p.score, r.finished_at, r.match_id,
           CAST(r.state->>'cleared' AS integer) AS cleared,
           CAST(r.state->>'best_combo' AS integer) AS best_combo,
           COALESCE(NULLIF(TRIM(m.nickname), ''), '회원') AS nickname,
           ROW_NUMBER() OVER (
               PARTITION BY r.member_id
               ORDER BY p.score DESC, r.finished_at ASC, r.match_id ASC
           ) AS choice
    FROM public.it_battle_runs r
    JOIN public.game_match_players p ON p.match_id=r.match_id AND p.member_id=r.member_id
    JOIN public.game_matches gm ON gm.match_id=r.match_id
    JOIN public.games g ON g.game_id=gm.game_id AND g.slug='it-quiz'
    JOIN public.members m ON m.member_id=r.member_id AND m.member_status='ACTIVE'
    WHERE r.status IN ('VICTORY','DEFEAT')
      AND gm.status='FINISHED' AND p.finalized_at IS NOT NULL
      AND p.score IS NOT NULL AND r.finished_at IS NOT NULL
      AND r.state->>'mode' = %(mode)s
      AND {SCOPE}
), ranked AS (
    SELECT member_id, nickname, score, cleared, best_combo, finished_at,
           RANK() OVER (ORDER BY score DESC) AS rank,
           ROW_NUMBER() OVER (ORDER BY score DESC, finished_at ASC, match_id ASC) AS position,
           COUNT(*) OVER () AS total_participants
    FROM candidates WHERE choice=1
)
SELECT * FROM ranked
WHERE position <= %(limit)s OR member_id=%(member_id)s
ORDER BY position
"""

STATS_SQL = """
SELECT COUNT(*) AS played,
       COUNT(CASE WHEN r.status IN ('VICTORY','DEFEAT') THEN 1 END) AS completed,
       COUNT(CASE WHEN r.status='VICTORY' THEN 1 END) AS wins,
       MAX(CASE WHEN r.status IN ('VICTORY','DEFEAT') THEN p.score END) AS best_score,
       COALESCE(MAX(CAST(r.state->>'best_combo' AS integer)),0) AS best_combo,
       COALESCE(SUM(CAST(r.state->>'correct' AS bigint)),0) AS correct,
       COALESCE(SUM(CAST(r.state->>'wrong' AS bigint)),0) AS wrong
FROM public.it_battle_runs r
JOIN public.game_match_players p ON p.match_id=r.match_id AND p.member_id=r.member_id
JOIN public.game_matches gm ON gm.match_id=r.match_id
JOIN public.games g ON g.game_id=gm.game_id AND g.slug='it-quiz'
WHERE r.member_id=%(member_id)s AND r.status<>'RUNNING'
      AND r.finished_at IS NOT NULL AND p.finalized_at IS NOT NULL
      AND r.state->>'mode'=%(mode)s AND """ + SCOPE

def leaderboard(cur, member_id, mode, scope, limit):
    cur.execute(LEADERBOARD_SQL, {"member_id": member_id, "mode": mode,
                                "scope": scope, "version": VERSION, "limit": limit})
    return cur.fetchall()

def stats(cur, member_id, mode, scope):
    cur.execute(STATS_SQL, {"member_id": member_id, "mode": mode,
                           "scope": scope, "version": VERSION})
    return cur.fetchone()
