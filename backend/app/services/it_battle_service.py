"""Authenticated, transactional service; no client-provided scores or clock."""
from datetime import timedelta
import os

from app.core.db_connect import db_cursor
from app.it_battle import engine, ranking
from app.services import it_battle_xp_service as xp
from app.repositories import it_battle_ranking_repository as rank_repo
from app.repositories import it_battle_repository as repo

class BattleError(Exception):
    def __init__(self,status,code,message):
        self.status=status
        self.code=code
        self.message=message

def fail(status,code,message):
    raise BattleError(status,code,message)

def draft_allowed():
    return os.getenv("APP_ENV","production").lower() in {"development","test"} and os.getenv("IT_BATTLE_ALLOW_DRAFT")=="1"

def available(game):
    if not game or game["game_type"]!="QUIZ" or "SOLO" not in game["supported_modes"]:
        return False
    if game["rules"].get("it_battle",{}).get("seed_batch")!=repo.SEED_BATCH:
        return False
    return game["status"]=="PUBLISHED" or (game["status"]=="DRAFT" and draft_allowed())

def _view(run,now):
    return {**engine.public_view(run["state"],now),"run_id":str(run["match_id"]),
            "status":run["status"],"xp":xp.public_result(run),"ranked":ranking.ranked(run),"rank_scope":ranking.current_scope(run["state"]),"created_at":run["created_at"].isoformat(),
            "expires_at":run["expires_at"].isoformat(),
            "finished_at":run["finished_at"].isoformat() if run.get("finished_at") else None}

def _save_state(cur,run,state,now):
    # Existing match/participant finalization occurs before acquiring the
    # shared member_levels lock. Both XP and the result commit together.
    saved=repo.save_state(cur,run,state,now)
    if saved["status"]!="RUNNING":
        outcome=xp.finalize(cur,saved,now)
        saved=repo.set_xp_outcome(cur,saved,outcome.as_dict())
    return saved

def _expire(cur,run,now):
    if run["status"]=="RUNNING" and now>=run["expires_at"]:
        run=_save_state(cur,run,engine.end(run["state"],"EXPIRED"),now)
    return run

def _owned(cur,member_id,run_id):
    run=repo.owned_run(cur,member_id,run_id)
    if not run:
        fail(404,"RUN_NOT_FOUND","게임 기록을 찾을 수 없습니다.")
    now=repo.db_now(cur)
    return _expire(cur,run,now),now

def _deal(cur,game_id,state,allow_draft,now=None):
    counts=repo.question_counts(cur,game_id,state["used_concepts"],allow_draft)
    level=engine.choose_level(state["mode"],{k for k,v in counts.items() if v})
    row=repo.pick_question(cur,game_id,state["used_concepts"],level,allow_draft) if level else None
    return engine.issue(state,row,now or repo.db_now(cur))

def config(member_id):
    with db_cursor(read_only=True) as cur:
        game=repo.game(cur)
        policy=xp.policy_or_none(cur) if available(game) else None
    scope=ranking.scope_for_game(game,available(game))
    return {"available":available(game),"game_status":game["status"] if game else None,
            "ranked":scope=="official","xp_enabled":scope=="official" and xp.production_enabled() and policy is not None,"xp_policy":policy,"rankings_available":scope is not None,"rank_scope":scope,"question_seconds":15,"run_minutes":30,"modes":list(engine.MODES),"stages":list(engine.STAGES)}

def start(member_id,mode,request_id):
    with db_cursor(commit=True) as cur:
        repo.lock_start(cur,member_id)
        prior=repo.find_start(cur,member_id,request_id)
        if prior:
            now=repo.db_now(cur)
            return {"created":False,"run":_view(_expire(cur,prior,now),now)}
        current=repo.running(cur,member_id)
        if current:
            now=repo.db_now(cur)
            current=_expire(cur,current,now)
            if current["status"]=="RUNNING":
                return {"created":False,"run":_view(current,now)}
        game=repo.game(cur,lock=True)
        if not available(game):
            fail(403,"GAME_NOT_AVAILABLE","게임 준비 중입니다.")
        cohort=repo.member_cohort(cur,member_id)
        if cohort is None:
            fail(403,"COHORT_REQUIRED","등록된 기수 정보가 필요합니다.")
        state=xp.mark_start(ranking.mark_start(engine.start_state(mode),ranking.scope_for_game(game,True)))
        state=_deal(cur,game["game_id"],state,game["status"]=="DRAFT")
        if state["result"]:
            fail(503,"BANK_EMPTY","출제 가능한 문제가 없습니다.")
        # Use the issuance clock for start and total lifetime.
        from datetime import datetime
        now=datetime.fromisoformat(state["question"]["issued_at"])
        run=repo.create_run(cur,game["game_id"],member_id,cohort,request_id,state,now,now+timedelta(minutes=engine.RUN_MINUTES))
        return {"created":True,"run":_view(run,now)}

def current(member_id):
    with db_cursor(commit=True) as cur:
        run=repo.running(cur,member_id)
        if not run:
            return {"run":None}
        now=repo.db_now(cur)
        return {"run":_view(_expire(cur,run,now),now)}

def get_run(member_id,run_id):
    with db_cursor(commit=True) as cur:
        run,now=_owned(cur,member_id,run_id)
        return _view(run,now)

def submit(member_id,run_id,question_id,selected,request_id):
    with db_cursor(commit=True) as cur:
        run,now=_owned(cur,member_id,run_id)
        existing=repo.attempt_by_request(cur,member_id,request_id)
        if existing:
            if existing["match_id"]!=run_id or str(existing["question_id"])!=str(question_id):
                fail(409,"REQUEST_ID_REUSED","이미 사용된 요청 ID입니다.")
            return {"duplicate":True,"run":_view(run,now)}
        if run["status"]!="RUNNING":
            return {"duplicate":False,"run":_view(run,now)}
        try:
            state,elapsed=engine.submit(run["state"],question_id,selected,now)
            if ranking.current_scope(state)=="official":
                game=repo.game(cur,lock=True)
                state=ranking.preserve_scope(state,ranking.scope_for_game(game,available(game)))
        except engine.RuleError:
            fail(409,"INVALID_SUBMISSION","현재 문제 또는 제출 시간이 올바르지 않습니다.")
        if not repo.insert_attempt(cur,run,request_id,state,state["feedback"]["selected"],elapsed,now):
            fail(409,"REQUEST_ID_REUSED","이미 사용된 요청 ID입니다.")
        run=_save_state(cur,run,state,now)
        return {"duplicate":False,"run":_view(run,now)}

def advance(member_id,run_id,question_id):
    with db_cursor(commit=True) as cur:
        run,now=_owned(cur,member_id,run_id)
        state=run["state"]
        if run["status"]!="RUNNING":
            return _view(run,now)
        # Retried next requests return the newly issued question without skipping it.
        if state["phase"]=="question" or state["question"]["id"]!=str(question_id):
            return _view(run,now)
        game=repo.game_for_run(cur,run_id)
        if not game:
            fail(409,"GAME_NOT_AVAILABLE","게임 설정을 확인할 수 없습니다.")
        # Existing DRAFT run can complete as practice only while draft remains allowed.
        if game["status"]!="PUBLISHED" and not (game["status"]=="DRAFT" and draft_allowed()):
            run=_save_state(cur,run,engine.end(ranking.preserve_scope(state,None),"ABANDONED"),now)
            return _view(run,now)
        if ranking.current_scope(state)=="official":
            # Lock current publication state until the question snapshot is stored.
            current_game=repo.game(cur,lock=True)
            state=ranking.preserve_scope(state,ranking.scope_for_game(current_game,available(current_game)))
            if not available(current_game):
                return _view(_save_state(cur,run,engine.end(state,"ABANDONED"),now),now)
            game=current_game
        state=_deal(cur,game["game_id"],engine.prepare_next(state),game["status"]=="DRAFT")
        now=repo.db_now(cur)
        if now>=run["expires_at"]:
            state=engine.end(run["state"],"EXPIRED")
        return _view(_save_state(cur,run,state,now),now)

def abandon(member_id,run_id):
    with db_cursor(commit=True) as cur:
        run,now=_owned(cur,member_id,run_id)
        if run["status"]=="RUNNING":
            run=_save_state(cur,run,engine.end(run["state"],"ABANDONED"),now)
        return _view(run,now)

def records(member_id,limit):
    with db_cursor(read_only=True) as cur:
        rows=repo.records(cur,member_id,limit)
        return {"records":[{**r,"match_id":str(r["match_id"]),"created_at":r["created_at"].isoformat(),
                 "finished_at":r["finished_at"].isoformat()} for r in rows]}

def rankings(member_id,mode,limit):
    with db_cursor(read_only=True) as cur:
        game=repo.game(cur)
        scope=ranking.scope_for_game(game,available(game))
        if scope is None:
            return ranking.leaderboard_payload([],None,member_id,mode,None,limit)
        rows=rank_repo.leaderboard(cur,member_id,mode,scope,limit)
        statistics=ranking.personal_stats(rank_repo.stats(cur,member_id,mode,scope))
        policy=xp.policy_or_none(cur) if scope=="official" and xp.production_enabled() else None
    result=ranking.leaderboard_payload(rows,statistics,member_id,mode,scope,limit)
    result["xp_enabled"]=scope=="official" and xp.production_enabled() and policy is not None
    return result
