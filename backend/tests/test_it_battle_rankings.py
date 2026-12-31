"""Offline ranking policy and actual query logic (SQLite compatibility harness).
No real PostgreSQL/Discord credentials needed. PostgreSQL integration is separate.
"""
import json
import re
import sqlite3
import unittest
from app.it_battle import ranking
from app.repositories import it_battle_ranking_repository as repo

def portable(sql):
    # Window clauses, JSON ->> for strings, CAST and joins run in SQLite too.
    return re.sub(r"%\((\w+)\)s", r":\1", sql.replace("public.", ""))

class RankingTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        self.db.executescript("""
        CREATE TABLE it_battle_runs(match_id integer,member_id integer,status text,state text,finished_at text);
        CREATE TABLE game_match_players(match_id integer,member_id integer,score integer,finalized_at text);
        CREATE TABLE game_matches(match_id integer,status text,game_id integer);
        CREATE TABLE games(game_id integer,slug text);
        CREATE TABLE members(member_id integer,nickname text,member_status text);
        INSERT INTO games VALUES (1,'it-quiz'),(2,'python-block');
        INSERT INTO members VALUES (1,'Alpha','ACTIVE'),(2,'Beta','ACTIVE'),(3,'Gamma','ACTIVE'),
          (4,'Delta','INACTIVE'),(5,'  ','ACTIVE'),(6,'Zeta','ACTIVE');
        """)
        self.num=0
    def tearDown(self): self.db.close()

    def add(self,member,score,status="VICTORY",mode="medium",scope="official",
            combo=4,correct=8,wrong=2,version="1",finalized=True,game_id=1):
        self.num+=1
        mid=self.num
        state=dict(mode=mode,score=score,best_combo=combo,correct=correct,wrong=wrong,cleared=5 if status=="VICTORY" else 2)
        if scope is not None: state.update(rank_scope=scope,rank_version=version)
        ended=status!="RUNNING"
        finished=f"2026-12-28T00:{mid:02}:00+00:00" if ended else None
        self.db.execute("INSERT INTO it_battle_runs VALUES (?,?,?,?,?)",(mid,member,status,json.dumps(state),finished))
        self.db.execute("INSERT INTO game_match_players VALUES (?,?,?,?)",(mid,member,score,finished if finalized else None))
        self.db.execute("INSERT INTO game_matches VALUES (?,?,?)",(mid,"FINISHED" if status in ("VICTORY","DEFEAT","EXHAUSTED") else "CANCELLED" if ended else "RUNNING",game_id))
        return mid
    def rows(self,member=1,mode="medium",scope="official",limit=20):
        return self.db.execute(portable(repo.LEADERBOARD_SQL),dict(member_id=member,mode=mode,scope=scope,version="1",limit=limit)).fetchall()
    def stats(self,member=1,mode="medium",scope="official"):
        row=self.db.execute(portable(repo.STATS_SQL),dict(member_id=member,mode=mode,scope=scope,version="1")).fetchone()
        return ranking.personal_stats(row)
    def test_best_score_one_row_per_member(self):
        self.add(1,10);self.add(1,50);self.add(1,40);self.add(2,30)
        rows=self.rows()
        self.assertEqual([(r["member_id"],r["score"]) for r in rows],[(1,50),(2,30)])
        self.assertEqual(rows[0]["total_participants"],2)
    def test_ties_share_rank_with_gap(self):
        self.add(1,50);self.add(2,50);self.add(3,10)
        self.assertEqual([r["rank"] for r in self.rows()],[1,1,3])
    def test_same_member_tie_uses_earliest_attempt(self):
        self.add(1,100,combo=3);self.add(1,100,combo=9)
        self.assertEqual(self.rows()[0]["best_combo"],3)
    def test_modes_separate(self):
        self.add(1,9999,mode="hard");self.add(2,10,mode="medium")
        self.assertEqual(self.rows()[0]["member_id"],2)
        self.assertEqual(self.rows(mode="hard")[0]["member_id"],1)
    def test_unranked_endings_and_inactive_filtered(self):
        for status in ("EXHAUSTED","ABANDONED","EXPIRED","RUNNING"):
            self.add(1,1000,status=status)
        self.add(4,9999);self.add(2,10,status="DEFEAT")
        self.assertEqual([r["member_id"] for r in self.rows()],[2])
    def test_old_and_draft_records_are_practice_only(self):
        self.add(1,5000,scope=None);self.add(2,1000,scope="practice");self.add(3,10)
        self.assertEqual([r["member_id"] for r in self.rows()],[3])
        self.assertEqual([r["member_id"] for r in self.rows(scope="practice")],[1,2])
    def test_new_policy_version_and_other_game_excluded(self):
        self.add(1,1000,version="2");self.add(2,900,game_id=2);self.add(3,30)
        self.assertEqual([r["member_id"] for r in self.rows()],[3])
    def test_unfinalized_record_excluded(self):
        self.add(1,200,finalized=False);self.add(2,40)
        self.assertEqual(self.rows()[0]["member_id"],2)
    def test_my_rank_below_limit_and_private_fields_hidden(self):
        self.add(1,10);self.add(2,100);self.add(3,90)
        rows=self.rows(limit=1)
        result=ranking.leaderboard_payload(rows,self.stats(),1,"medium","official",1)
        self.assertEqual(len(result["items"]),1)
        self.assertEqual(result["me"]["rank"],3)
        self.assertTrue(result["me"]["is_me"])
        self.assertNotIn("member_id",result["me"])
        self.assertNotIn("member_id",result["items"][0])
        self.assertEqual(result["total_participants"],3)
    def test_stats_keep_other_endings_without_counting_as_loss(self):
        self.add(1,100,correct=8,wrong=2,combo=5)
        self.add(1,20,status="DEFEAT",correct=1,wrong=4,combo=1)
        self.add(1,500,status="ABANDONED",correct=2,wrong=3,combo=7)
        self.add(1,999,status="RUNNING")
        s=self.stats()
        self.assertEqual((s["played"],s["completed"],s["wins"],s["losses"],s["other_endings"]),(3,2,1,1,1))
        self.assertEqual(s["best_score"],100)
        self.assertEqual(s["win_rate"],50)
        self.assertEqual(s["accuracy"],55)
        self.assertEqual(s["best_combo"],7)
    def test_empty_stats(self):
        s=self.stats()
        self.assertIsNone(s["best_score"])
        self.assertIsNone(s["win_rate"])
        self.assertIsNone(s["accuracy"])
        self.assertEqual(s["played"],0)
    def test_scope_never_promotes_and_can_downgrade(self):
        practice=ranking.mark_start({},"practice")
        official=ranking.mark_start({},"official")
        self.assertEqual(ranking.preserve_scope(practice,"official"),practice)
        self.assertEqual(ranking.current_scope(ranking.preserve_scope(official,None)),"practice")
        self.assertFalse(ranking.ranked({"state":{},"status":"VICTORY"}))
        self.assertTrue(ranking.ranked({"state":official,"status":"DEFEAT"}))
        self.assertFalse(ranking.ranked({"state":official,"status":"ABANDONED"}))
    def test_unavailable_and_practice_scope(self):
        self.assertIsNone(ranking.scope_for_game({"status":"DRAFT"},False))
        self.assertEqual(ranking.scope_for_game({"status":"DRAFT"},True),"practice")
        self.assertEqual(ranking.scope_for_game({"status":"PUBLISHED"},True),"official")
        self.assertFalse(ranking.leaderboard_payload([],None,1,"medium",None,20)["available"])
    def test_no_nickname_fallback(self):
        self.add(5,10)
        self.assertEqual(self.rows()[0]["nickname"],"회원")

if __name__ == '__main__': unittest.main()
