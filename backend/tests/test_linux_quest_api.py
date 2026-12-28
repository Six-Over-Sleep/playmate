"""LINUX QUEST API 테스트.

DB 대신 메모리 저장소(FakeRepo)로 서비스 계층을 대체해 라우터·인증·소유자 검증·서버 재실행 채점·
중복 요청·XP 1회 지급·타임어택 마감·점수 위조 차단을 확인한다. 실제 PostgreSQL 은 사용하지 않는다.
"""
import ast
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.core.auth import get_current_member_id
from app.linux_quest.stages import STAGES, TIME_ATTACK
from app.main import app
from app.services import linux_quest_service as service
from app.services.linux_quest_xp_service import capped_award

BASE = "/api/gamezone/linux-quest"


class FakeRepo:
    GAME_SLUG = "linux-quest"

    def __init__(self):
        self.now = datetime(2026, 3, 2, 9, 0, tzinfo=timezone.utc)
        self.ready = True
        self.cohorts = {1: 7, 2: 7}
        self.runs = {}
        self.attempts = []
        self.achievements = set()
        self.next_id = 100

    # 공통
    def official_ready(self, cursor):
        return self.ready

    def game_id(self, cursor):
        return 1

    def member_cohort(self, cursor, member_id):
        return self.cohorts.get(member_id)

    def lock_member_start(self, cursor, member_id):
        self.start_locks = getattr(self, "start_locks", 0) + 1

    def abandon_running(self, cursor, member_id, run_id=None):
        for run in self.runs.values():
            if run["member_id"] == member_id and run["run_status"] == "RUNNING" and run_id in (None, run["match_id"]):
                run.update(run_status="ABANDONED", finished_at=self.now)

    def create_run(self, cursor, *, member_id, game, cohort_id, mode, difficulty, stage_id, limit_seconds):
        self.next_id += 1
        run = {"match_id": self.next_id, "member_id": member_id, "play_mode": mode, "difficulty": difficulty,
               "stage_id": stage_id, "run_status": "RUNNING",
               "deadline_at": self.now + timedelta(seconds=limit_seconds) if limit_seconds else None,
               "cleared_count": 0, "score": 0, "hints_used": 0, "command_count": 0, "duration_ms": None,
               "xp_awarded": 0, "result": {}, "created_at": self.now, "finished_at": None, "started_at": self.now}
        self.runs[run["match_id"]] = run
        return dict(run)

    def _row(self, run_id, member_id):
        run = self.runs.get(run_id)
        if run is None or run["member_id"] != member_id:
            return None
        return dict(run, db_now=self.now)

    def lock_run(self, cursor, run_id, member_id):
        return self._row(run_id, member_id)

    def get_run(self, cursor, run_id, member_id):
        return self._row(run_id, member_id)

    def running_run(self, cursor, member_id):
        for run in self.runs.values():
            if run["member_id"] == member_id and run["run_status"] == "RUNNING":
                return {k: run[k] for k in ("match_id", "play_mode", "difficulty", "stage_id", "deadline_at")}
        return None

    def entries(self, cursor, run_id, member_id):
        return [a["submission"] for a in self.attempts if a["run_id"] == run_id and a["member_id"] == member_id]

    def request_seen(self, cursor, member_id, request_id):
        for a in self.attempts:
            if a["member_id"] == member_id and a["request_id"] == request_id:
                return a["run_id"]
        return None

    def add_attempt(self, cursor, *, run_id, member_id, attempt_no, request_id, submission, elapsed_ms):
        assert attempt_no == len(self.entries(cursor, run_id, member_id)) + 1
        self.attempts.append({"run_id": run_id, "member_id": member_id, "request_id": request_id,
                              "submission": dict(submission)})

    def update_progress(self, cursor, run_id, *, cleared_count, hints_used, command_count):
        self.runs[run_id].update(cleared_count=cleared_count, hints_used=hints_used, command_count=command_count)

    def finalize(self, cursor, run_id, member_id, *, status, score, duration_ms, cleared_count, hints_used,
                 command_count, xp_awarded, result):
        run = self.runs[run_id]
        assert run["run_status"] == "RUNNING"
        run.update(run_status=status, score=score, duration_ms=duration_ms, cleared_count=cleared_count,
                   hints_used=hints_used, command_count=command_count, xp_awarded=xp_awarded, result=result,
                   finished_at=self.now)

    def stage_records(self, cursor, member_id):
        """실제 저장소와 같이 CLEARED 스토리 경기에서 집계한다."""
        out = {}
        for r in self.runs.values():
            if r["member_id"] != member_id or r["play_mode"] != "STORY" or r["run_status"] != "CLEARED":
                continue
            rec = out.setdefault(r["stage_id"], {"stage_id": r["stage_id"], "difficulty": r["difficulty"],
                                                 "best_score": 0, "best_stars": 1, "clear_count": 0,
                                                 "xp_awarded": 0})
            rec["best_score"] = max(rec["best_score"], r["score"])
            rec["best_stars"] = max(rec["best_stars"], (r.get("result") or {}).get("stars", 1))
            rec["clear_count"] += 1
            rec["xp_awarded"] = max(rec["xp_awarded"], r["xp_awarded"])
        return [out[k] for k in sorted(out)]

    def time_attack_bests(self, cursor, member_id):
        return []

    def time_attack_ranking(self, cursor, difficulty):
        rows = [dict(r, nickname=f"user{r['member_id']}") for r in self.runs.values()
                if r["play_mode"] == "TIME_ATTACK" and r["difficulty"] == difficulty
                and r["run_status"] in ("FINISHED", "EXPIRED")]
        rows.sort(key=lambda r: (-r["cleared_count"], -r["score"], r["duration_ms"] or 0))
        return rows

    def xp_policy(self, cursor):
        return {"EASY": 10, "NORMAL": 20, "HARD": 30}

    def achievement_codes(self, cursor, member_id):
        return sorted(code for m, code in self.achievements if m == member_id)

    def grant_achievement(self, cursor, member_id, code, run_id):
        if (member_id, code) in self.achievements:
            return False
        self.achievements.add((member_id, code))
        return True


class FakeLedger:
    """member_xp_history UNIQUE(member_id, event_key) 동작을 흉내 낸다."""

    def __init__(self):
        self.events = {}

    def award(self, cursor, member_id, stage_id, difficulty):
        key = (member_id, f"LINUX_QUEST:STAGE:{stage_id}")
        if key in self.events:
            return {"status": "ALREADY", "xp": 0, "level": None}
        xp = {"EASY": 10, "NORMAL": 20, "HARD": 30}[difficulty]
        self.events[key] = xp
        return {"status": "AWARDED", "xp": xp, "level": 1}


@pytest.fixture
def fake(monkeypatch):
    repo = FakeRepo()
    ledger = FakeLedger()

    @contextmanager
    def fake_cursor(**_):
        yield object()

    for name in dir(repo):
        if not name.startswith("_") and callable(getattr(repo, name)):
            monkeypatch.setattr(service.repo, name, getattr(repo, name))
    monkeypatch.setattr(service, "db_cursor", fake_cursor)
    monkeypatch.setattr(service, "award_first_clear", ledger.award)
    service.CACHE.clear()
    service.LIMITER.reset()
    repo.ledger = ledger
    yield repo
    service.CACHE.clear()
    service.LIMITER.reset()


def rid():
    return str(uuid.uuid4())


def start(client, **body):
    res = client.post(f"{BASE}/runs", json=body)
    assert res.status_code == 201, res.text
    return res.json()


def cmd(client, run_id, line, request_id=None):
    return client.post(f"{BASE}/runs/{run_id}/commands", json={"command": line, "request_id": request_id or rid()})


def solve(client, run_id, stage_id):
    data = None
    for line in STAGES[stage_id].solution:
        res = cmd(client, run_id, line)
        assert res.status_code == 200, res.text
        data = res.json()
    return data


# --------------------------------------------------------------- catalog
def test_catalog_lists_thirty_stages_without_answers(client, fake):
    res = client.get(f"{BASE}/catalog")
    assert res.status_code == 200
    body = res.json()
    assert body["stage_count"] == 30
    assert [d["key"] for d in body["difficulties"]] == ["EASY", "NORMAL", "HARD"]
    assert all(len(d["stages"]) == 10 for d in body["difficulties"])
    text = res.text
    assert "solution" not in text and "checks" not in text


def test_requires_login(fake):
    import asyncio

    import httpx

    app.dependency_overrides.pop(get_current_member_id, None)

    async def send():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            return await c.get(f"{BASE}/catalog")

    assert asyncio.run(send()).status_code == 401


# --------------------------------------------------------------- story
def test_story_clear_scores_on_server_and_awards_xp_once(client, fake):
    run = start(client, mode="STORY", stage_id="easy-04")
    run_id = run["run"]["run_id"]
    assert run["view"]["mission"]["stage"]["id"] == "easy-04"
    hint = client.post(f"{BASE}/runs/{run_id}/hints", json={"request_id": rid()})
    assert hint.status_code == 200 and hint.json()["view"]["mission"]["hints_used"] == 1
    data = solve(client, run_id, "easy-04")
    assert "STAGE_CLEARED" in data["view"]["events"]
    result = data["result"]
    assert result["score"] == 90 and result["stars"] == 2 and result["official"] is True
    assert result["xp"] == {"status": "AWARDED", "xp": 10, "level": 1}
    assert "LQ_HELLO_LINUX" in result["achievements"]
    assert fake.runs[run_id]["run_status"] == "CLEARED"

    # 같은 스테이지를 다시 클리어해도 XP 는 다시 지급되지 않는다.
    again = start(client, mode="STORY", stage_id="easy-04")
    data = solve(client, again["run"]["run_id"], "easy-04")
    assert data["result"]["xp"]["status"] == "ALREADY" and data["result"]["score"] == 100
    assert sum(fake.ledger.events.values()) == 10
    record = next(r for r in fake.stage_records(None, 1) if r["stage_id"] == "easy-04")
    assert record["clear_count"] == 2 and record["xp_awarded"] > 0


def test_commands_without_state_change_do_not_clear(client, fake):
    run_id = start(client, mode="STORY", stage_id="easy-04")["run"]["run_id"]
    for line in ["mkdir --help", "echo mkdir workspace", "ls"]:
        data = cmd(client, run_id, line).json()
        assert data["result"] is None
    assert fake.runs[run_id]["run_status"] == "RUNNING"


def test_forged_score_fields_are_rejected(client, fake):
    run_id = start(client, mode="STORY", stage_id="easy-01")["run"]["run_id"]
    res = client.post(f"{BASE}/runs/{run_id}/commands",
                      json={"command": "pwd", "request_id": rid(), "score": 999, "cleared": True})
    assert res.status_code == 422
    res = client.post(f"{BASE}/runs", json={"mode": "STORY", "stage_id": "easy-01", "score": 100})
    assert res.status_code == 422
    assert fake.runs[run_id]["score"] == 0


def test_duplicate_request_id_is_not_applied_twice(client, fake):
    run_id = start(client, mode="STORY", stage_id="easy-04")["run"]["run_id"]
    request_id = rid()
    first = cmd(client, run_id, "mkdir a", request_id)
    second = cmd(client, run_id, "mkdir a", request_id)
    assert first.status_code == 200 and second.status_code == 200
    assert second.json()["view"]["duplicate"] is True
    assert len(fake.entries(None, run_id, 1)) == 1


def test_other_members_run_is_not_accessible(client, fake):
    run_id = start(client, mode="STORY", stage_id="easy-01")["run"]["run_id"]
    app.dependency_overrides[get_current_member_id] = lambda: 2
    assert client.get(f"{BASE}/runs/{run_id}").status_code == 404
    assert cmd(client, run_id, "pwd").status_code == 404
    assert client.post(f"{BASE}/runs/{run_id}/finish").status_code == 404


def test_runs_have_isolated_filesystems(client, fake):
    a = start(client, mode="STORY", stage_id="easy-04")["run"]["run_id"]
    cmd(client, a, "touch secret-a.txt")
    app.dependency_overrides[get_current_member_id] = lambda: 2
    b = start(client, mode="STORY", stage_id="easy-04")["run"]["run_id"]
    data = cmd(client, b, "ls").json()
    assert "secret-a.txt" not in data["view"]["output"]
    assert not any(f["name"] == "secret-a.txt" for f in data["view"]["state"]["files"])


def test_refresh_restores_state_by_replay(client, fake):
    run_id = start(client, mode="STORY", stage_id="easy-04")["run"]["run_id"]
    cmd(client, run_id, "mkdir keep-me")
    service.CACHE.clear()  # 새 워커/재시작을 가정
    data = client.get(f"{BASE}/runs/{run_id}").json()
    assert any(f["path"] == "/home/player/keep-me" for f in data["view"]["state"]["files"])
    assert data["transcript"][-1]["command"] == "mkdir keep-me"


def test_reset_and_finished_run(client, fake):
    run_id = start(client, mode="STORY", stage_id="easy-04")["run"]["run_id"]
    cmd(client, run_id, "mkdir junk")
    data = client.post(f"{BASE}/runs/{run_id}/reset", json={"request_id": rid()}).json()
    assert not any(f["name"] == "junk" for f in data["view"]["state"]["files"])
    solve(client, run_id, "easy-04")
    res = cmd(client, run_id, "pwd")
    assert res.status_code == 409 and res.json()["code"] == "RUN_FINISHED"
    assert client.get(f"{BASE}/runs/{run_id}/result").json()["result"]["score"] == 100


def test_new_run_abandons_previous(client, fake):
    first = start(client, mode="STORY", stage_id="easy-01")["run"]["run_id"]
    start(client, mode="STORY", stage_id="easy-02")
    assert fake.runs[first]["run_status"] == "ABANDONED"


def test_official_unavailable_and_no_cohort(client, fake):
    fake.cohorts.pop(1)
    res = client.post(f"{BASE}/runs", json={"mode": "STORY", "stage_id": "easy-01"})
    assert res.status_code == 409 and res.json()["code"] == "NO_COHORT"
    fake.ready = False
    res = client.post(f"{BASE}/runs", json={"mode": "STORY", "stage_id": "easy-01"})
    assert res.status_code == 503 and res.json()["code"] == "OFFICIAL_UNAVAILABLE"
    assert client.get(f"{BASE}/progress").json()["official"] is False


def test_progress_reports_records_and_policy(client, fake):
    run_id = start(client, mode="STORY", stage_id="easy-01")["run"]["run_id"]
    solve(client, run_id, "easy-01")
    body = client.get(f"{BASE}/progress").json()
    assert body["official"] is True and body["can_play_official"] is True
    assert body["xp_policy"]["HARD"] == 30
    assert [r["stage_id"] for r in body["stages"]] == ["easy-01"]
    assert {"LQ_FIRST_COMMAND", "LQ_HELLO_LINUX"} <= set(body["achievements"])


def test_invalid_inputs(client, fake):
    assert client.post(f"{BASE}/runs", json={"mode": "STORY", "stage_id": "../etc"}).status_code == 422
    assert client.post(f"{BASE}/runs", json={"mode": "STORY", "stage_id": "easy-99"}).status_code == 404
    assert client.post(f"{BASE}/runs", json={"mode": "PRACTICE"}).status_code == 422
    run_id = start(client, mode="STORY", stage_id="easy-01")["run"]["run_id"]
    assert cmd(client, run_id, "a" * 1001).status_code == 422
    assert client.post(f"{BASE}/runs/{run_id}/commands", json={"command": "pwd", "request_id": "x"}).status_code == 422
    assert client.get(f"{BASE}/runs/0").status_code == 422


def test_xss_input_returned_as_plain_json_text(client, fake):
    run_id = start(client, mode="STORY", stage_id="easy-01")["run"]["run_id"]
    res = cmd(client, run_id, "echo '<img src=x onerror=alert(1)>'")
    assert res.headers["content-type"].startswith("application/json")
    assert res.json()["view"]["output"] == "<img src=x onerror=alert(1)>\n"


def test_rate_limit(client, fake, monkeypatch):
    monkeypatch.setitem(service.LIMITS, "action", (3, 60.0))
    run_id = start(client, mode="STORY", stage_id="easy-01")["run"]["run_id"]
    codes = [cmd(client, run_id, "pwd").status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


# --------------------------------------------------------------- time attack
def test_time_attack_complete_ranking(client, fake):
    run = start(client, mode="TIME_ATTACK", difficulty="EASY")
    run_id = run["run"]["run_id"]
    assert run["run"]["remaining_ms"] == TIME_ATTACK["EASY"]["limit_seconds"] * 1000
    data = None
    for sid in TIME_ATTACK["EASY"]["stages"]:
        fake.now += timedelta(seconds=10)
        data = solve(client, run_id, sid)
    result = data["result"]
    assert result["cleared_count"] == 5 and result["time_bonus"] > 0
    assert result["score"] == 500 + result["time_bonus"] and result["xp"]["status"] == "NOT_APPLICABLE"
    ranking = client.get(f"{BASE}/rankings", params={"difficulty": "EASY"}).json()
    assert ranking["items"][0]["is_me"] and ranking["items"][0]["cleared_count"] == 5
    assert fake.ledger.events == {}  # 타임어택은 XP 없음


def test_time_attack_deadline_enforced_by_server(client, fake):
    run_id = start(client, mode="TIME_ATTACK", difficulty="NORMAL")["run"]["run_id"]
    solve(client, run_id, TIME_ATTACK["NORMAL"]["stages"][0])
    fake.now += timedelta(seconds=TIME_ATTACK["NORMAL"]["limit_seconds"] + 1)
    res = cmd(client, run_id, "pwd")
    body = res.json()
    assert res.status_code == 200 and body["events"] == ["TIME_UP"]
    assert body["result"]["expired"] is True and body["result"]["cleared_count"] == 1
    assert body["result"]["time_bonus"] == 0
    assert fake.runs[run_id]["run_status"] == "EXPIRED"
    assert cmd(client, run_id, "pwd").status_code == 409


def test_time_attack_finish_early_and_skip(client, fake):
    run_id = start(client, mode="TIME_ATTACK", difficulty="HARD")["run"]["run_id"]
    data = client.post(f"{BASE}/runs/{run_id}/skip", json={"request_id": rid()}).json()
    assert "STAGE_SKIPPED" in data["view"]["events"]
    res = client.post(f"{BASE}/runs/{run_id}/finish").json()
    assert res["result"]["cleared_count"] == 0 and fake.runs[run_id]["run_status"] == "FINISHED"


# --------------------------------------------------------------- practice (unofficial)
def test_practice_is_stateless_and_unofficial(client, fake):
    res = client.post(f"{BASE}/practice/execute", json={"mode": "PRACTICE", "history": [],
                                                       "entry": {"kind": "command", "text": "mkdir lab"}})
    body = res.json()
    assert res.status_code == 200 and body["official"] is False
    history = body["entries"]
    res = client.post(f"{BASE}/practice/execute", json={"mode": "PRACTICE", "history": history,
                                                       "entry": {"kind": "command", "text": "ls"}})
    assert "lab" in res.json()["view"]["output"]
    assert fake.runs == {} and fake.attempts == []


def test_unofficial_story_result_has_no_xp(client, fake):
    history = []
    body = None
    for line in STAGES["easy-01"].solution:
        body = client.post(f"{BASE}/practice/execute", json={"mode": "STORY", "stage_id": "easy-01",
                                                            "history": history,
                                                            "entry": {"kind": "command", "text": line}}).json()
        history = body["entries"]
    assert body["result"]["official"] is False and body["result"]["xp"]["status"] == "UNOFFICIAL"
    assert fake.ledger.events == {}


def test_practice_history_limit(client, fake):
    history = [{"kind": "command", "text": "true"}] * 301
    res = client.post(f"{BASE}/practice/execute", json={"mode": "PRACTICE", "history": history})
    assert res.status_code == 422


# --------------------------------------------------------------- XP policy math
def test_xp_daily_cap():
    assert capped_award(10, 150, 0) == 10
    assert capped_award(30, 150, 140) == 10
    assert capped_award(30, 150, 150) == 0


# --------------------------------------------------------------- static security
FORBIDDEN_CALLS = {"system", "popen", "Popen", "run", "call", "check_output", "check_call", "spawn",
                   "execv", "execve", "execvp", "eval", "exec", "compile", "__import__", "open"}
FORBIDDEN_MODULES = {"subprocess", "os", "shutil", "socket", "pty", "ctypes", "importlib", "requests", "httpx",
                     "urllib", "pathlib"}


def _engine_files():
    root = Path(__file__).resolve().parents[1] / "app" / "linux_quest"
    return sorted(root.rglob("*.py"))


def test_engine_never_touches_real_shell_fs_or_network():
    """가상 엔진 패키지는 실제 셸·파일 시스템·네트워크·환경변수 모듈을 import 하거나 호출하지 않는다."""
    assert len(_engine_files()) >= 15
    for path in _engine_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in FORBIDDEN_MODULES, (path, alias.name)
            elif isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] not in FORBIDDEN_MODULES, (path, node.module)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in {"eval", "exec", "compile", "__import__", "open"}, (path, node.func.id)
            elif isinstance(node, ast.Attribute):
                assert node.attr not in {"system", "popen", "Popen", "environ", "getenv"}, (path, node.attr)


def test_service_and_router_do_not_execute_input():
    root = Path(__file__).resolve().parents[1] / "app"
    for rel in ("services/linux_quest_service.py", "routers/linux_quest.py",
                "repositories/linux_quest_repository.py", "services/linux_quest_xp_service.py"):
        tree = ast.parse((root / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                assert not any(n.split(".")[0] in {"subprocess", "os", "shutil", "pty"} for n in names), rel
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in {"eval", "exec", "compile"}, rel
