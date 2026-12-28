"""미로찾기 API(이슈 #292): 서버 재채점, 최초 클리어 1회 XP, 진행 현황, Python 스킬 XP 합산.

DB 없이 XP 원장(member_levels·member_xp_history·xp_award_policies·level_policies)을 메모리로 흉내 낸다.
"""
from contextlib import contextmanager

import pytest

from app.core import maze_bank as bank
from app.services import maze_service as service
from app.services import maze_xp_service

POLICY = {"MAZE_BEGINNER": 5, "MAZE_INTERMEDIATE": 5, "MAZE_ADVANCED": 10}
LEVELS = [(1, 0), (2, 100), (3, 300)]


class FakeLedger:
    """SQL 종류별로 메모리 원장을 읽고 쓴다. 실행된 SQL 수를 센다."""

    def __init__(self, policy=POLICY, total_xp=95):
        self.policy = dict(policy)
        self.levels = {1: {"total_xp": total_xp, "level": 1}}
        self.history = {}
        self.queries = 0
        self.commits = 0
        self._result = None

    def execute(self, sql, params=()):
        self.queries += 1
        q = " ".join(sql.split())
        if q.startswith("INSERT INTO member_levels"):
            self.levels.setdefault(params[0], {"total_xp": 0, "level": 1})
            self._result = None
        elif q.startswith("SELECT total_xp, level FROM member_levels"):
            self._result = [dict(self.levels[params[0]])]
        elif q.startswith("SELECT xp_amount FROM xp_award_policies"):
            amount = self.policy.get(params[0])
            self._result = [] if amount is None else [{"xp_amount": amount}]
        elif q.startswith("INSERT INTO member_xp_history"):
            member_id, activity_type, source_type, event_key, xp, _ = params
            if (member_id, event_key) in self.history:
                self._result = []
            else:
                self.history[(member_id, event_key)] = (activity_type, source_type, xp)
                self._result = [{"history_id": len(self.history)}]
        elif q.startswith("SELECT level, min_xp FROM level_policies"):
            self._result = [{"level": lv, "min_xp": xp} for lv, xp in LEVELS]
        elif q.startswith("UPDATE member_levels"):
            total, level, member_id = params
            self.levels[member_id] = {"total_xp": total, "level": level}
            self._result = None
        elif "unnest(" in q:
            difficulties, policy_keys, event_keys, member_id = params
            self._result = [
                {"difficulty": d, "xp_amount": self.policy.get(p), "cleared": (member_id, e) in self.history}
                for d, p, e in zip(difficulties, policy_keys, event_keys)
            ]
        else:
            raise AssertionError(f"예상하지 못한 SQL: {q[:80]}")

    def fetchone(self):
        return self._result[0] if self._result else None

    def fetchall(self):
        return list(self._result)


@pytest.fixture
def ledger(monkeypatch):
    fake = FakeLedger()

    @contextmanager
    def db_cursor(*, commit=False, read_only=False):
        yield fake
        if commit:
            fake.commits += 1

    monkeypatch.setattr(service, "db_cursor", db_cursor)
    return fake


def correct_run(difficulty):
    """미로 구간 순서대로, 칸 수가 맞는 서로 다른 문제와 대표 정답."""
    problems = bank.BANK["levels"][difficulty]["problems"]
    used, answers = set(), []
    for _, steps in bank.BANK["levels"][difficulty]["segments"]:
        p = next(p for p in problems if p["steps"] == steps and p["id"] not in used)
        used.add(p["id"])
        answers.append({"problem_id": p["id"], "answer": p["ans"]})
    return answers


def wrong_answer(problem):
    return next(c for c, r in problem["outcomes"].items() if r.get("int") != problem["steps"])


# ---------------------------------------------------------------- 서버 재채점
@pytest.mark.parametrize("difficulty", bank.DIFFICULTIES)
def test_grade_accepts_full_correct_run(difficulty):
    bank.grade(difficulty, [(a["problem_id"], a["answer"]) for a in correct_run(difficulty)])


def test_grade_rejects_every_kind_of_bad_submission():
    run = [(a["problem_id"], a["answer"]) for a in correct_run("BEGINNER")]
    by_id = {p["id"]: p for p in bank.BANK["levels"]["BEGINNER"]["problems"]}
    first = by_id[run[0][0]]
    other_steps = next(p for p in by_id.values() if p["steps"] != first["steps"])
    cases = {
        "알 수 없는 난이도": ("EXPERT", run),
        "구간 수": ("BEGINNER", run[:-1]),
        "두 번": ("BEGINNER", [run[0], run[0], *run[2:]]),
        "구간에 맞지 않는": ("BEGINNER", [(other_steps["id"], other_steps["ans"]), *run[1:]]),
        "없는 문제": ("BEGINNER", [("M01", ">"), *run[1:]]),
        "정답이 아닌": ("BEGINNER", [(first["id"], wrong_answer(first)), *run[1:]]),
    }
    for name, (difficulty, answers) in cases.items():
        with pytest.raises(bank.GradeError):
            bank.grade(difficulty, answers)


def test_grade_accepts_any_answer_with_the_same_result():
    by_id = {p["id"]: p for p in bank.BANK["levels"]["ADVANCED"]["problems"]}
    run = [(a["problem_id"], by_id[a["problem_id"]]["accepted"][-1]) for a in correct_run("ADVANCED")]
    assert any(answer != by_id[pid]["ans"] for pid, answer in run)  # 대표 정답이 아닌 다른 정답(예: 음수 인덱스)
    bank.grade("ADVANCED", run)


# ---------------------------------------------------------------- 클리어 API
def test_first_clear_awards_policy_xp_once_and_returns_updated_level(client, ledger):
    body = {"difficulty": "ADVANCED", "answers": correct_run("ADVANCED")}
    first = client.post("/api/gamezone/maze/clear", json=body)
    assert first.status_code == 200
    assert first.json() == {"difficulty": "ADVANCED", "status": "AWARDED", "earned_xp": 10,
                            "total_xp": 105, "level": 2}
    assert ledger.history[(1, "MAZE:ADVANCED")] == ("MAZE_ADVANCED", "MAZE", 10)

    again = client.post("/api/gamezone/maze/clear", json=body)
    assert again.json() == {"difficulty": "ADVANCED", "status": "ALREADY", "earned_xp": 0,
                            "total_xp": 105, "level": 2}
    assert len(ledger.history) == 1 and ledger.commits == 2


def test_wrong_answer_is_rejected_before_touching_the_database(client, ledger):
    answers = correct_run("BEGINNER")
    problem = next(p for p in bank.BANK["levels"]["BEGINNER"]["problems"] if p["id"] == answers[0]["problem_id"])
    answers[0]["answer"] = wrong_answer(problem)
    response = client.post("/api/gamezone/maze/clear", json={"difficulty": "BEGINNER", "answers": answers})
    assert response.status_code == 422
    assert response.json()["detail"] == "정답이 아닌 답이 있습니다."
    assert ledger.queries == 0


@pytest.mark.parametrize("body", [
    {"difficulty": "BEGINNER", "answers": []},
    {"difficulty": "BEGINNER", "answers": [{"problem_id": "B01", "answer": "+"}] * (bank.MAX_SEGMENTS + 1)},
    {"difficulty": "BEGINNER", "answers": [{"problem_id": "B01", "answer": "+", "xp": 999}]},
    {"difficulty": "BEGINNER", "answers": correct_run("BEGINNER"), "xp": 999},
])
def test_request_schema_rejects_oversized_or_extra_fields(client, ledger, body):
    assert client.post("/api/gamezone/maze/clear", json=body).status_code == 422
    assert ledger.queries == 0


def test_missing_policy_still_accepts_clear_without_xp(client, ledger):
    ledger.policy.pop("MAZE_BEGINNER")
    body = {"difficulty": "BEGINNER", "answers": correct_run("BEGINNER")}
    response = client.post("/api/gamezone/maze/clear", json=body)
    assert response.json()["status"] == "UNAVAILABLE"
    assert ledger.history == {} and ledger.levels[1]["total_xp"] == 95


# ---------------------------------------------------------------- 진행 현황
def test_progress_reads_policy_and_clears_in_one_query(client, ledger):
    client.post("/api/gamezone/maze/clear", json={"difficulty": "BEGINNER", "answers": correct_run("BEGINNER")})
    ledger.queries = 0
    response = client.get("/api/gamezone/maze/progress")
    assert response.status_code == 200
    assert ledger.queries == 1
    assert response.json() == {"difficulties": [
        {"difficulty": "BEGINNER", "xp": 5, "cleared": True},
        {"difficulty": "INTERMEDIATE", "xp": 5, "cleared": False},
        {"difficulty": "ADVANCED", "xp": 10, "cleared": False},
    ]}


# ---------------------------------------------------------------- Python 스킬 XP 합산
class SkillCursor:
    def __init__(self, xp):
        self.xp, self.calls = xp, []

    def execute(self, sql, params=()):
        self.calls.append((" ".join(sql.split()), params))

    def fetchone(self):
        return {"xp": self.xp}


def test_skill_xp_adds_maze_xp_only_to_skill_total_with_one_query():
    rows = [{"category_code": bank.SKILL_CATEGORY, "total_xp": 30, "today_xp": 10},
            {"category_code": "sql", "total_xp": 40, "today_xp": 0}]
    cursor = SkillCursor(xp=15)
    result = maze_xp_service.add_skill_xp(cursor, 7, rows)
    assert result == [{"category_code": bank.SKILL_CATEGORY, "total_xp": 45, "today_xp": 10},
                      {"category_code": "sql", "total_xp": 40, "today_xp": 0}]
    assert len(cursor.calls) == 1
    sql, params = cursor.calls[0]
    assert "event_key = ANY(%s)" in sql and params == (7, bank.EVENT_KEYS)


def test_skill_xp_skips_query_without_skill_row():
    cursor = SkillCursor(xp=15)
    rows = [{"category_code": "sql", "total_xp": 40, "today_xp": 0}]
    assert maze_xp_service.add_skill_xp(cursor, 7, rows) == rows
    assert cursor.calls == []


def test_xp_history_rows_get_maze_labels_from_bank_names():
    rows = [
        {"activity_type": bank.policy_key("ADVANCED"), "activity_label": None},
        {"activity_type": "QUIZ_COMPLETE", "activity_label": "학습실 문제 풀이 완료"},
        {"activity_type": "POST", "activity_label": None},
    ]
    labeled = bank.with_activity_labels(rows)
    name = bank.BANK["levels"]["ADVANCED"]["name"]
    assert [r["activity_label"] for r in labeled] == [f"{bank.TITLE} {name} 최초 클리어", "학습실 문제 풀이 완료", None]
