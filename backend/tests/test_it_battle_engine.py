"""Offline gameplay tests: no PostgreSQL or OAuth required."""
import random
import unittest
from datetime import datetime, timedelta, timezone
from app.it_battle import engine

NOW = datetime(2026, 12, 28, tzinfo=timezone.utc)

def row(n=1, level=1, concept=None):
    return {"question_id": n, "difficulty": level, "prompt": "IT question",
            "public_payload": {"category": "CS", "options": [
                {"id": k, "text": "Answer " + k} for k in "ABCD"]},
            "answer_key": {"correct_answer":"A", "explanation":"secret explanation"},
            "judge_config": {"concept_id": concept or f"concept-{n}"}}

def issue(state=None, n=1, level=1, concept=None):
    return engine.issue(state or engine.start_state("easy"), row(n,level,concept), NOW, random.Random(n))

def answer(state, correct=True, elapsed=5):
    q=state["question"]
    chosen=q["correct_id"] if correct else next(k for k in "ABCD" if k!=q["correct_id"])
    return engine.submit(state, q["id"], chosen, NOW+timedelta(seconds=elapsed))[0]

class BattleTests(unittest.TestCase):
    def test_weights(self):
        self.assertEqual(engine.choose_level("hard",{1,3},random.Random(0)),3)
        self.assertIsNone(engine.choose_level("easy",{5}))
        self.assertEqual(engine.choose_level("medium",{5}),5)

    def test_initial(self):
        s=issue()
        self.assertEqual((s["hp"],s["enemy_hp"],s["score"]), (100,60,0))
        self.assertEqual(engine.public_view(s,NOW)["remaining_ms"],15000)

    def test_no_answer_leak(self):
        s=issue()
        v=engine.public_view(s,NOW)
        self.assertIsNone(v["feedback"])
        self.assertNotIn("correct_id",v["question"])
        self.assertNotIn("explanation",str(v))
        self.assertNotIn("used_concepts",v)
        self.assertEqual(next(x["text"] for x in v["question"]["options"] if x["id"]==s["question"]["correct_id"]),"Answer A")

    def test_correct_points(self):
        s=issue(engine.start_state("medium"),level=3)
        a=answer(s)
        self.assertEqual((a["score"],a["combo"],a["enemy_hp"]), (225,1,40))
        self.assertTrue(a["feedback"]["correct"])
        self.assertEqual(s["score"],0)

    def test_wrong(self):
        a=answer(issue(),False)
        self.assertEqual((a["hp"],a["score"],a["wrong"],a["combo"]), (90,0,1,0))

    def test_deadline(self):
        s=issue()
        a=answer(s,elapsed=15)
        self.assertTrue(a["feedback"]["expired"])
        self.assertFalse(a["feedback"]["correct"])
        self.assertEqual(a["score"],0)

    def test_premature_timeout(self):
        with self.assertRaises(engine.RuleError):
            engine.submit(issue(),1,None,NOW)

    def test_stale_and_duplicate(self):
        s=issue()
        with self.assertRaises(engine.RuleError):
            engine.submit(s,2,"A",NOW)
        a=answer(s)
        with self.assertRaises(engine.RuleError):
            engine.submit(a,1,"A",NOW)

    def test_critical_stage_bonus_once(self):
        s=issue()
        s["combo"]=2
        s["hp"]=60
        s["enemy_hp"]=40
        a=answer(s)
        self.assertEqual(a["feedback"]["attack"],40)
        self.assertEqual(a["feedback"]["bonus"],500)
        self.assertTrue(a["feedback"]["critical"])
        n=engine.prepare_next(a)
        self.assertEqual((n["stage"],n["hp"],n["enemy_hp"]),(1,75,80))

    def test_combo_heal_cap(self):
        s=issue()
        s.update(combo=4,hp=96)
        self.assertEqual(answer(s)["hp"],100)

    def test_no_repeat_concepts(self):
        s=issue()
        with self.assertRaises(engine.RuleError):
            issue(s,n=2,concept="concept-1")

    def test_victory(self):
        s=engine.start_state("easy")
        n=1
        while s["result"] is None:
            s=answer(issue(s,n))
            n+=1
            if s["phase"]=="feedback":
                s=engine.prepare_next(s)
        self.assertEqual((s["result"],s["cleared"]),("VICTORY",5))
        self.assertEqual(s["feedback"]["bonus"],1500)

    def test_defeat(self):
        s=issue()
        s["hp"]=5
        a=answer(s,False)
        self.assertEqual((a["result"],a["hp"]),("DEFEAT",0))

    def test_exhausted(self):
        s=engine.issue(engine.start_state("easy"),None,NOW)
        self.assertEqual(s["result"],"EXHAUSTED")

    def test_abandon_does_not_disclose(self):
        v=engine.public_view(engine.end(issue(),"ABANDONED"),NOW)
        self.assertIsNone(v["question"])
        self.assertIsNone(v["feedback"])

    def test_request_schema(self):
        from app.schemas.it_battle import RunStartRequest, SubmissionRequest
        from pydantic import ValidationError
        from uuid import uuid4
        rid=str(uuid4())
        self.assertEqual(RunStartRequest(difficulty="easy",request_id=rid).difficulty,"easy")
        self.assertIsNone(SubmissionRequest(question_id=1,selected=None,request_id=rid).selected)
        with self.assertRaises(ValidationError):
            SubmissionRequest(question_id=1,selected="A",request_id=rid,score=99999)
        with self.assertRaises(ValidationError):
            SubmissionRequest(question_id=1,selected="E",request_id=rid)

if __name__=="__main__":
    unittest.main()
