"""Pure IT Battle server rules. No access to DB, client clock, or HTTP."""
from __future__ import annotations

import copy
import math
import secrets
from datetime import datetime, timedelta

STAGES = (
    {"name":"Bug Slime","hp":60,"attack":10},
    {"name":"Malware Bot","hp":80,"attack":12},
    {"name":"Trojan Ghost","hp":100,"attack":15},
    {"name":"Ransom Beast","hp":120,"attack":20},
    {"name":"Root Overlord","hp":150,"attack":25},
)
MODES = {"easy": ((70,30,0), 1), "medium": ((20,60,20), 1.5), "hard": ((0,30,70), 2)}
LEVELS = (1,3,5)
QUESTION_SECONDS = 15
MAX_HP = 100
RUN_MINUTES = 30

class RuleError(ValueError):
    pass

def start_state(mode: str) -> dict:
    if mode not in MODES:
        raise RuleError("invalid difficulty")
    return {"mode":mode,"phase":"question","stage":0,"hp":100,"enemy_hp":60,
            "score":0,"combo":0,"best_combo":0,"correct":0,"wrong":0,
            "cleared":0,"used_concepts":[],"question":None,"feedback":None,"result":None}

def choose_level(mode, available, rng=None):
    rng = rng or secrets.SystemRandom()
    pools = [(level,weight) for level,weight in zip(LEVELS,MODES[mode][0])
             if weight and level in available]
    if not pools:
        return None
    n = rng.randrange(sum(w for _,w in pools))
    for level, weight in pools:
        if n < weight:
            return level
        n -= weight
    raise AssertionError("unreachable")

def issue(state, row, now, rng=None):
    rng = rng or secrets.SystemRandom()
    s = copy.deepcopy(state)
    if row is None:
        return end(s,"EXHAUSTED")
    concept = row["judge_config"]["concept_id"]
    if concept in s["used_concepts"]:
        raise RuleError("concept already used")
    if row["difficulty"] not in LEVELS or not MODES[s["mode"]][0][LEVELS.index(row["difficulty"])]:
        raise RuleError("question not allowed in difficulty")
    raw_options = row["public_payload"]["options"]
    if (len(raw_options)!=4 or {x["id"] for x in raw_options}!={"A","B","C","D"}
            or len({x["text"] for x in raw_options})!=4):
        raise RuleError("invalid question payload")
    answer=row["answer_key"]["correct_answer"]
    if answer not in {"A","B","C","D"}:
        raise RuleError("invalid answer")
    # Generate fresh position IDs, not original A-D (keeps answer hidden).
    options=list(raw_options)
    rng.shuffle(options)
    correct_id=next("ABCD"[i] for i,o in enumerate(options) if o["id"]==answer)
    s.update(phase="question",feedback=None)
    s["used_concepts"].append(concept)
    s["question"]={"id":str(row["question_id"]),"category":row["public_payload"]["category"],
                   "difficulty":row["difficulty"],"prompt":row["prompt"],
                   "options":[{"id":"ABCD"[i],"text":o["text"]} for i,o in enumerate(options)],
                   "correct_id":correct_id,"explanation":row["answer_key"]["explanation"],
                   "issued_at":now.isoformat(),"deadline":(now+timedelta(seconds=QUESTION_SECONDS)).isoformat()}
    return s

def end(state, result):
    s=copy.deepcopy(state)
    s.update(phase="finished",result=result)
    return s

def submit(state, question_id, selected, now):
    s=copy.deepcopy(state)
    q=s["question"]
    if s["phase"]!="question" or q["id"]!=str(question_id):
        raise RuleError("not current question")
    issued=datetime.fromisoformat(q["issued_at"])
    deadline=datetime.fromisoformat(q["deadline"])
    expired=now>=deadline
    if not expired and selected not in ("A","B","C","D"):
        raise RuleError("timeout request before deadline")
    if expired:
        selected=None
    correct=selected==q["correct_id"]
    combo=s["combo"]+1 if correct else 0
    critical=combo>=3
    attack=(40 if critical else 20) if correct else 0
    damage=0 if correct else STAGES[s["stage"]]["attack"]
    remaining=min(15,max(0,math.ceil((deadline-now).total_seconds())))
    base=100+remaining*5+(50 if critical else 0)
    # Match JS Math.round (positive integers / half-integers).
    gained=math.floor(base*MODES[s["mode"]][1]+0.5) if correct else 0
    hp=max(0,s["hp"]-damage)
    heal=correct and combo%5==0
    if heal:
        hp=min(100,hp+10)
    enemy=max(0,s["enemy_hp"]-attack)
    cleared=enemy==0
    victory=cleared and s["stage"]==len(STAGES)-1
    bonus=(500 if cleared else 0)+(1000 if victory else 0)
    s.update(hp=hp,enemy_hp=enemy,score=s["score"]+gained+bonus,combo=combo,
             best_combo=max(combo,s["best_combo"]),correct=s["correct"]+int(correct),
             wrong=s["wrong"]+int(not correct),cleared=s["cleared"]+int(cleared),
             phase="feedback",feedback={"selected":selected,"correct":correct,"critical":critical,
              "attack":attack,"damage":damage,"expired":expired,"gained":gained,"bonus":bonus,
              "cleared":cleared,"combo_heal":heal,"correct_id":q["correct_id"],"explanation":q["explanation"]})
    if victory or hp==0:
        s=end(s,"VICTORY" if victory else "DEFEAT")
    elapsed=max(0,min(15000,math.floor((now-issued).total_seconds()*1000)))
    return s, elapsed

def prepare_next(state):
    if state["phase"]!="feedback":
        raise RuleError("feedback is required")
    s=copy.deepcopy(state)
    if s["feedback"]["cleared"]:
        s["stage"]+=1
        s["hp"]=min(100,s["hp"]+15)
        s["enemy_hp"]=STAGES[s["stage"]]["hp"]
    return s

def public_view(state, now):
    # Explicit allowlist: do not serialize private snapshots / answer keys.
    keys=("mode","phase","stage","hp","enemy_hp","score","combo","best_combo","correct","wrong","cleared","result")
    view={k:state[k] for k in keys}
    view["stage_info"]=dict(STAGES[state["stage"]])
    view["question_no"]=len(state["used_concepts"])
    q=state["question"]
    if q and (state["phase"]!="finished" or state["feedback"]):
        view["question"]={k:q[k] for k in ("id","category","difficulty","prompt","options","deadline")}
    else:
        view["question"]=None
    # Only feedback for the actual answered question; never expose upcoming answer.
    view["feedback"]=state["feedback"] if state["phase"]!="question" else None
    view["remaining_ms"]=max(0, min(15000, math.ceil((datetime.fromisoformat(q["deadline"])-now).total_seconds()*1000))) if q and state["phase"]=="question" else 0
    view["server_now"]=now.isoformat()
    return view
