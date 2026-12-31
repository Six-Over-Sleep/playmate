"""SQL only. Transactions are owned by the service using existing db_cursor."""
import json

SLUG="it-quiz"
SEED_BATCH="ITB-303-v1"

def db_now(cur):
    cur.execute("SELECT clock_timestamp() AS now")
    return cur.fetchone()["now"]

def game(cur, lock=False):
    cur.execute("""SELECT game_id,status,game_type,supported_modes,rules FROM public.games
                   WHERE slug=%s""" + (" FOR SHARE" if lock else ""), (SLUG,))
    return cur.fetchone()

def member_cohort(cur, member_id):
    cur.execute("""SELECT e.cohort_id FROM public.member_enrollments e
      JOIN public.members m USING(member_id)
      WHERE e.member_id=%s AND m.member_status='ACTIVE'
        AND e.enrollment_status IN ('ACTIVE','COMPLETED')
      ORDER BY (e.enrollment_status='ACTIVE') DESC,e.cohort_id DESC LIMIT 1""",(member_id,))
    row=cur.fetchone()
    return row["cohort_id"] if row else None

def lock_start(cur,member_id):
    cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",(f"it-battle:start:{member_id}",))

def find_start(cur, member_id, request_id):
    cur.execute("""SELECT * FROM public.it_battle_runs WHERE member_id=%s AND start_request_id=%s::uuid FOR UPDATE""",(member_id,request_id))
    return cur.fetchone()

def running(cur,member_id):
    cur.execute("""SELECT * FROM public.it_battle_runs WHERE member_id=%s AND status='RUNNING' FOR UPDATE""",(member_id,))
    return cur.fetchone()

def owned_run(cur,member_id,match_id):
    cur.execute("""SELECT * FROM public.it_battle_runs WHERE member_id=%s AND match_id=%s FOR UPDATE""",(member_id,match_id))
    return cur.fetchone()

def question_counts(cur,game_id,used,allow_draft):
    statuses=["PUBLISHED","DRAFT"] if allow_draft else ["PUBLISHED"]
    cur.execute("""SELECT difficulty,count(DISTINCT (judge_config->>'concept_id')) AS count
      FROM public.game_questions WHERE game_id=%s AND question_type='QUIZ'
        AND status=ANY(%s) AND judge_config->>'seed_batch'=%s
        AND NOT (judge_config->>'concept_id'=ANY(%s::text[]))
      GROUP BY difficulty""",(game_id,statuses,SEED_BATCH,used))
    return {r["difficulty"]:r["count"] for r in cur.fetchall()}

def pick_question(cur,game_id,used,difficulty,allow_draft):
    statuses=["PUBLISHED","DRAFT"] if allow_draft else ["PUBLISHED"]
    cur.execute("""SELECT question_id,difficulty,prompt,public_payload,answer_key,judge_config
      FROM public.game_questions WHERE game_id=%s AND question_type='QUIZ'
        AND status=ANY(%s) AND judge_config->>'seed_batch'=%s AND difficulty=%s
        AND NOT (judge_config->>'concept_id'=ANY(%s::text[]))
      ORDER BY random() LIMIT 1 FOR SHARE""",(game_id,statuses,SEED_BATCH,difficulty,used))
    return cur.fetchone()

def create_run(cur,game_id,member_id,cohort_id,request_id,state,now,expires_at):
    cur.execute("""INSERT INTO public.game_matches
       (game_id,game_mode,host_member_id,status,max_players,started_at)
       VALUES (%s,'SOLO',%s,'RUNNING',1,%s) RETURNING match_id""",(game_id,member_id,now))
    match_id=cur.fetchone()["match_id"]
    cur.execute("""INSERT INTO public.game_match_players (match_id,member_id,cohort_id,player_status)
       VALUES (%s,%s,%s,'JOINED')""",(match_id,member_id,cohort_id))
    cur.execute("""INSERT INTO public.it_battle_runs
       (match_id,member_id,start_request_id,state,created_at,expires_at)
       VALUES (%s,%s,%s::uuid,%s::jsonb,%s,%s) RETURNING *""",
       (match_id,member_id,request_id,json.dumps(state,ensure_ascii=False),now,expires_at))
    return cur.fetchone()

def game_for_run(cur,match_id):
    cur.execute("""SELECT g.game_id,g.status FROM public.game_matches m
      JOIN public.games g ON g.game_id=m.game_id WHERE m.match_id=%s AND g.slug=%s""",(match_id,SLUG))
    return cur.fetchone()

def attempt_by_request(cur,member_id,request_id):
    cur.execute("""SELECT match_id,question_id,submission
     FROM public.game_attempts WHERE member_id=%s AND request_id=%s::uuid""",(member_id,request_id))
    return cur.fetchone()

def insert_attempt(cur,run,request_id,state,selected,elapsed,now):
    f=state["feedback"]
    submission={"selected":selected,"expired":f["expired"],"correct":f["correct"]}
    cur.execute("""INSERT INTO public.game_attempts
     (match_id,member_id,question_id,attempt_no,request_id,submission,is_correct,points_awarded,elapsed_ms,submitted_at)
     VALUES (%s,%s,%s,%s,%s::uuid,%s::jsonb,%s,%s,%s,%s)
     ON CONFLICT (member_id,request_id) DO NOTHING RETURNING attempt_id""",
     (run["match_id"],run["member_id"],int(state["question"]["id"]),state["correct"]+state["wrong"],request_id,
      json.dumps(submission),f["correct"],f["gained"]+f["bonus"],elapsed,now))
    return cur.fetchone() is not None

def _require_one(cur):
    if cur.rowcount!=1:
        raise RuntimeError("IT Battle state changed unexpectedly")

def save_state(cur,run,state,now):
    result=state["result"]
    status=result or "RUNNING"
    cur.execute("""UPDATE public.it_battle_runs SET state=%s::jsonb,status=%s,finished_at=%s
      WHERE match_id=%s AND member_id=%s AND status='RUNNING'""",
      (json.dumps(state,ensure_ascii=False),status,now if result else None,run["match_id"],run["member_id"]))
    _require_one(cur)
    if result:
        match_status={"ABANDONED":"CANCELLED","EXPIRED":"EXPIRED"}.get(result,"FINISHED")
        cur.execute("""UPDATE public.game_matches SET status=%s,finished_at=%s
         WHERE match_id=%s AND status='RUNNING'""",(match_status,now,run["match_id"]))
        _require_one(cur)
        total=state["correct"]+state["wrong"]
        accuracy=round(100*state["correct"]/total,2) if total else None
        duration=max(0,int((now-run["created_at"]).total_seconds()*1000))
        # Shared global rankings remain separate; XP is finalized by the service.
        cur.execute("""UPDATE public.game_match_players SET player_status=%s,score=%s,
         duration_ms=%s,accuracy_pct=%s,is_valid=FALSE,finalized_at=%s
         WHERE match_id=%s AND member_id=%s AND finalized_at IS NULL""",
         ("LEFT" if result=="ABANDONED" else "FINISHED",state["score"],duration,accuracy,now,run["match_id"],run["member_id"]))
        _require_one(cur)
        if result in ("VICTORY", "DEFEAT"):
            from app.core.game_overview_live import mark_changed
            mark_changed(cur)
    return {**run,"state":state,"status":status,"finished_at":now if result else None}

def records(cur,member_id,limit):
    cur.execute("""SELECT match_id,status,state->>'mode' AS mode,(state->>'score')::int AS score,
       (state->>'cleared')::int AS cleared,(state->>'best_combo')::int AS best_combo,
       COALESCE((state->'xp_outcome'->>'amount')::int,0) AS xp_awarded,
       COALESCE(state->'xp_outcome'->>'status','NOT_RECORDED') AS xp_status,
       created_at,finished_at FROM public.it_battle_runs WHERE member_id=%s AND status<>'RUNNING'
       ORDER BY match_id DESC LIMIT %s""",(member_id,limit))
    return cur.fetchall()


def set_xp_outcome(cur,run,outcome):
    # Terminal row is still locked by the caller; persist exactly once.
    state={**run["state"],"xp_outcome":outcome}
    cur.execute("""UPDATE public.it_battle_runs SET state=%s::jsonb
       WHERE match_id=%s AND member_id=%s AND status=%s
         AND NOT (state ? 'xp_outcome')""",
       (json.dumps(state,ensure_ascii=False),run["match_id"],run["member_id"],run["status"]))
    _require_one(cur)
    return {**run,"state":state}
