"""Offline XP policy and transactional contract checks with a stateful fake cursor."""
from copy import deepcopy
from datetime import datetime, timezone
import os
import importlib.util
import sys
import types
from pathlib import Path
from contextlib import contextmanager
import unittest
from unittest.mock import patch, Mock
from fastapi import HTTPException
from app.services import it_battle_xp_service as xp

NOW=datetime(2026,12,28,14,59,tzinfo=timezone.utc)
NEXT=datetime(2026,12,28,15,0,tzinfo=timezone.utc)
AMOUNTS={"IT_BATTLE_EASY":10,"IT_BATTLE_NORMAL":20,"IT_BATTLE_HARD":30}

def run(mode="medium",scope="official",result="VICTORY",match=1,member=1,candidate=True):
    return {"member_id":member,"match_id":match,"status":result,
            "state":{"mode":mode,"rank_scope":scope,"rank_version":"1","result":result,
                     "cleared":5 if result=="VICTORY" else 2,"xp_candidate":candidate}}

class MemoryCursor:
    """Simulate the existing ledger/level tables and savepoint semantics."""
    def __init__(self):
        self.ledger={}
        self.levels={}
        self.row=None
        self.rowcount=1
        self.calls=[]
        self.snapshot=None
        self.conflict=False
        self.fail=None

    def execute(self,sql,params=()):
        sql=" ".join(sql.split())
        self.calls.append((sql,params))
        self.row=None
        if sql.startswith("SAVEPOINT"):
            self.snapshot=deepcopy((self.ledger,self.levels))
        elif sql.startswith("ROLLBACK TO SAVEPOINT"):
            self.ledger,self.levels=deepcopy(self.snapshot)
        elif sql.startswith("RELEASE SAVEPOINT"):
            self.snapshot=None
        elif sql.startswith("INSERT INTO public.member_levels"):
            self.levels.setdefault(params[0],{"total_xp":0,"level":1})
        elif sql.startswith("SELECT total_xp"):
            self.row={"total_xp":self.levels[params[0]]["total_xp"]}
        elif sql.startswith("SELECT 1 FROM public.member_xp_history"):
            self.row={"exists":1} if params in self.ledger else None
        elif sql.startswith("SELECT COALESCE(SUM"):
            member,day,activities=params
            self.row={"earned":sum(x["amount"] for (m,k),x in self.ledger.items()
                                    if m==member and x["day"]==day and x["activity"] in activities and x["amount"]>0)}
        elif sql.startswith("INSERT INTO public.member_xp_history"):
            member,activity,source,match,key,amount,day=params
            if self.conflict or (member,key) in self.ledger:return
            self.ledger[(member,key)]={"activity":activity,"source":source,"match":match,"amount":amount,"day":day}
            self.row={"history_id":len(self.ledger)}
        elif sql.startswith("UPDATE public.member_levels"):
            if self.fail:raise self.fail
            total,level,member=params
            self.levels[member].update(total_xp=total,level=level)
        else:raise AssertionError("unexpected SQL: "+sql)

    def fetchone(self):return self.row


class DBPolicyError(Exception):
    pgcode="23514"
class DBDeadlock(Exception):
    pgcode="40P01"

class XPTests(unittest.TestCase):
    def setUp(self):
        self.cur=MemoryCursor()
        self.env=patch.dict(os.environ,{"APP_ENV":"production"})
        self.env.start();self.addCleanup(self.env.stop)
        self.amount=patch.object(xp,"_read_amount",side_effect=lambda cur,k:AMOUNTS[k])
        self.amount.start();self.addCleanup(self.amount.stop)
        self.limit=patch.object(xp,"_read_limit",return_value=60)
        self.limit.start();self.addCleanup(self.limit.stop)
        self.level=patch.object(xp,"_calculate_level",side_effect=lambda cur,total:2 if total>=30 else 1)
        self.level.start();self.addCleanup(self.level.stop)

    def test_three_difficulties_and_overall_progress(self):
        results=[xp.finalize(self.cur,run(mode,match=i),NOW) for i,mode in enumerate(("easy","medium","hard"),1)]
        self.assertEqual([r.amount for r in results],[10,20,30])
        self.assertEqual(self.cur.levels[1],{"total_xp":60,"level":2})
        self.assertTrue(all(x["source"]=="IT_BATTLE" for x in self.cur.ledger.values()))
        self.assertEqual(len(self.cur.ledger),3)

    def test_same_mode_different_match_once(self):
        self.assertEqual(xp.finalize(self.cur,run(match=1),NOW).status,"AWARDED")
        self.assertEqual(xp.finalize(self.cur,run(match=2),NOW).status,"ALREADY")
        self.assertEqual(self.cur.levels[1]["total_xp"],20)
        self.assertEqual(len(self.cur.ledger),1)

    def test_same_match_retry_no_double_award(self):
        for _ in range(2):xp.finalize(self.cur,run(),NOW)
        self.assertEqual(len(self.cur.ledger),1)
        self.assertEqual(self.cur.levels[1]["total_xp"],20)

    def test_kst_midnight(self):
        self.assertEqual(xp.activity_date(NOW).isoformat(),"2026-12-28")
        self.assertEqual(xp.activity_date(NEXT).isoformat(),"2026-12-29")
        self.assertEqual(xp.finalize(self.cur,run(),NOW).amount,20)
        self.assertEqual(xp.finalize(self.cur,run(match=2),NEXT).amount,20)

    def test_different_members_independent(self):
        xp.finalize(self.cur,run(member=1),NOW)
        xp.finalize(self.cur,run(member=2),NOW)
        self.assertEqual(len(self.cur.ledger),2)
        self.assertEqual(self.cur.levels[1]["total_xp"],20)
        self.assertEqual(self.cur.levels[2]["total_xp"],20)

    def test_cap_no_partial_award(self):
        with patch.object(xp,"_read_limit",return_value=40):
            self.assertEqual(xp.finalize(self.cur,run("medium"),NOW).amount,20)
            r=xp.finalize(self.cur,run("hard",match=2),NOW)
            self.assertEqual((r.status,r.amount),("DAILY_LIMIT",0))
        self.assertEqual(self.cur.levels[1]["total_xp"],20)

    def test_other_games_not_in_it_battle_cap(self):
        self.cur.ledger[(1,"OTHER")]=dict(activity="OTHER_GAME",amount=999,day=xp.activity_date(NOW))
        self.assertEqual(xp.finalize(self.cur,run(),NOW).amount,20)

    def test_ineligible_no_db_access(self):
        for r in [run(scope="practice"),run(result="DEFEAT"),run(result="ABANDONED"),run(result="EXPIRED"),run(result="EXHAUSTED"),run(candidate=False)]:
            self.assertEqual(xp.finalize(self.cur,r,NOW).status,"INELIGIBLE")
        self.assertEqual(self.cur.calls,[])

    def test_development_never_awards_even_if_published(self):
        for env in ("development","test"):
            with patch.dict(os.environ,{"APP_ENV":env}):
                self.assertFalse(xp.mark_start(run()["state"])["xp_candidate"])
                self.assertEqual(xp.finalize(self.cur,run(),NOW).status,"INELIGIBLE")
        self.assertEqual(self.cur.calls,[])

    def test_legacy_run_not_paid(self):
        r=run()
        del r["state"]["xp_candidate"]
        self.assertEqual(xp.finalize(self.cur,r,NOW).status,"INELIGIBLE")
        self.assertEqual(xp.public_result(r)["status"],"NOT_RECORDED")

    def test_on_conflict_no_balance_increment(self):
        self.cur.conflict=True
        self.assertEqual(xp.finalize(self.cur,run(),NOW).status,"ALREADY")
        self.assertEqual(self.cur.levels[1]["total_xp"],0)

    def test_recoverable_after_ledger_insert_rolls_back(self):
        self.cur.fail=DBPolicyError()
        r=xp.finalize(self.cur,run(),NOW)
        self.assertEqual(r.status,"UNAVAILABLE")
        self.assertEqual(self.cur.ledger,{})
        self.assertEqual(self.cur.levels,{})
        self.assertTrue(any(sql.startswith("ROLLBACK TO SAVEPOINT") for sql,_ in self.cur.calls))

    def test_missing_policy_keeps_result_unavailable(self):
        with patch.object(xp,"_read_amount",side_effect=HTTPException(503,"missing")):
            self.assertIsNone(xp.policy_or_none(self.cur))
            self.assertEqual(xp.finalize(self.cur,run(),NOW).status,"UNAVAILABLE")
        self.assertEqual(self.cur.ledger,{})

    def test_unknown_db_error_propagates_for_outer_rollback(self):
        self.cur.fail=DBDeadlock()
        with self.assertRaises(DBDeadlock):
            xp.finalize(self.cur,run(),NOW)
        self.assertFalse(any(sql.startswith("ROLLBACK TO SAVEPOINT") for sql,_ in self.cur.calls))

    def test_public_outcome_allowlist(self):
        r=run()
        r["state"]["xp_outcome"]={**xp.XPResult("AWARDED",20,level=2).as_dict(),"event_key":"private"}
        self.assertEqual(xp.public_result(r),{"status":"AWARDED","amount":20,"reason":None,"level":2})

    def test_naive_timestamp_rejected(self):
        with self.assertRaises(ValueError):
            xp.activity_date(datetime(2026,12,28))

class IntegrationContractTests(unittest.TestCase):
    """Load actual service and test boundary calls without a live PostgreSQL."""
    def setUp(self):
        dummy=types.ModuleType("app.core.db_connect")
        @contextmanager
        def db_cursor(**kw):
            yield object()
        dummy.db_cursor=db_cursor
        service_path=Path(__file__).resolve().parents[1]/"app"/"services"/"it_battle_service.py"
        # Preserve the real parent package so the service's relative XP import
        # resolves to the same module patched by these contract tests.
        spec=importlib.util.spec_from_file_location("app.services._it_battle_xp_contract_service",service_path)
        self.service=importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules,{"app.core.db_connect":dummy}):
            spec.loader.exec_module(self.service)

    def test_finalized_before_grant_then_persist(self):
        events=[]
        before=run()
        before["status"]="RUNNING"
        finished=run()
        state=finished["state"]
        def save(*args):
            events.append("finish")
            return finished
        def grant(*args):
            events.append("xp")
            return xp.XPResult("AWARDED",20,level=2)
        def persist(cur,row,outcome):
            events.append("persist")
            return {**row,"state":{**row["state"],"xp_outcome":outcome}}
        with patch.object(self.service.repo,"save_state",side_effect=save),patch.object(xp,"finalize",side_effect=grant),patch.object(self.service.repo,"set_xp_outcome",side_effect=persist):
            result=self.service._save_state(object(),before,state,NOW)
        self.assertEqual(events,["finish","xp","persist"])
        self.assertEqual(xp.public_result(result)["amount"],20)

    def test_running_state_no_grant(self):
        active=run(result="RUNNING")
        with patch.object(self.service.repo,"save_state",return_value=active),patch.object(xp,"finalize") as grant,patch.object(self.service.repo,"set_xp_outcome") as persist:
            self.assertEqual(self.service._save_state(object(),active,active["state"],NOW),active)
        grant.assert_not_called()
        persist.assert_not_called()

    def test_request_replay_reads_persisted_reward_no_finalization(self):
        finished=run()
        finished["state"]["xp_outcome"]=xp.XPResult("AWARDED",20,level=2).as_dict()
        with patch.object(self.service,"_owned",return_value=(finished,NOW)),patch.object(self.service.repo,"attempt_by_request",return_value={"match_id":1,"question_id":22}),patch.object(self.service,"_view",side_effect=lambda r,t:xp.public_result(r)),patch.object(xp,"finalize") as grant:
            result=self.service.submit(1,1,22,"B","same-request")
        self.assertTrue(result["duplicate"])
        self.assertEqual(result["run"]["amount"],20)
        grant.assert_not_called()

if __name__=="__main__":unittest.main()
