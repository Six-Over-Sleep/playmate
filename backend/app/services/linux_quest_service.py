"""LINUX QUEST 업무 로직.

공식 기록(스토리/타임어택)은 서버가 진실의 원천이다.
- 경기 상태 = 스테이지 초기 상태 + game_attempts 에 저장된 입력 로그. 서버가 처음부터 재실행해 결과를 확정한다.
- 클라이언트가 보내는 것은 '명령 문자열/힌트/초기화/건너뛰기' 뿐이며 성공 여부·점수·시간은 받지 않는다.
- 시간은 DB 시각(clock_timestamp)으로 계산한다. 타임어택 마감은 서버가 강제한다.
- XP 는 스테이지 최초 클리어 1회만, 기존 XP 원장의 event_key UNIQUE 로 중복을 막는다.

비공식(연습) 실행은 DB에 쓰지 않는 무상태 재실행이며 응답에 official=False 를 명시한다.
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict, deque

from fastapi import HTTPException

from app.core.db_connect import db_cursor
from app.linux_quest.commands import REGISTRY
from app.linux_quest.session import MOTD, GameSession, SessionError
from app.linux_quest.scoring import time_attack_bonus
from app.linux_quest.stages import DIFFICULTIES, DIFFICULTY_META, STAGES, TIME_ATTACK, stages_for
from app.repositories import linux_quest_repository as repo
from app.services.linux_quest_xp_service import award_first_clear

MAX_PRACTICE_ENTRIES = 300
CACHE_SIZE = 256
RESULT_HISTORY = 40

ACHIEVEMENTS = {
    "LQ_FIRST_COMMAND": "First Command",
    "LQ_HELLO_LINUX": "Hello Linux",
    "LQ_FILE_MASTER": "File Master",
    "LQ_PERMISSION_MASTER": "Permission Master",
    "LQ_LOG_DETECTIVE": "Log Detective",
    "LQ_PROCESS_MANAGER": "Process Manager",
    "LQ_LINUX_ENGINEER": "Linux Engineer",
    "LQ_DEVOPS_MASTER": "DevOps Master",
    "LQ_TERMINAL_LEGEND": "Terminal Legend",
}
STAGE_ACHIEVEMENTS = {
    "LQ_FILE_MASTER": {"easy-10"},
    "LQ_PERMISSION_MASTER": {"normal-03", "hard-07"},
    "LQ_LOG_DETECTIVE": {"normal-06", "hard-02"},
    "LQ_PROCESS_MANAGER": {"normal-09", "hard-04"},
}


class LinuxQuestError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


# ----------------------------------------------------------------- rate limit
class RateLimiter:
    """프로세스 메모리 기반 슬라이딩 윈도. 다중 워커에서는 워커별로 적용된다(문서화된 한계)."""

    def __init__(self):
        self._hits: dict[tuple[str, int], deque] = {}
        self._lock = threading.Lock()

    def check(self, bucket: str, member_id: int, limit: int, window: float) -> None:
        now = time.monotonic()
        with self._lock:
            hits = self._hits.setdefault((bucket, member_id), deque())
            while hits and now - hits[0] > window:
                hits.popleft()
            if len(hits) >= limit:
                raise LinuxQuestError(429, "RATE_LIMITED", "요청이 너무 많습니다. 잠시 후 다시 시도해주세요.")
            hits.append(now)
            if len(self._hits) > 20000:
                self._hits = {k: v for k, v in self._hits.items() if v and now - v[-1] <= 600}

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


LIMITER = RateLimiter()
LIMITS = {
    "action": (90, 60.0),
    "start": (20, 600.0),
    "practice": (120, 60.0),
}


def _limit(bucket: str, member_id: int) -> None:
    limit, window = LIMITS[bucket]
    LIMITER.check(bucket, member_id, limit, window)


# --------------------------------------------------------------- replay cache
class SessionCache:
    """(회원, 경기) → 재실행된 GameSession. 캐시는 성능용이며, 항목 수가 DB 로그와 다르면 버리고 다시 재실행한다."""

    def __init__(self, size: int = CACHE_SIZE):
        self.size = size
        self._items: OrderedDict[tuple[int, int], GameSession] = OrderedDict()
        self._lock = threading.Lock()

    def take(self, member_id: int, run_id: int) -> GameSession | None:
        with self._lock:
            return self._items.pop((member_id, run_id), None)

    def put(self, member_id: int, run_id: int, session: GameSession) -> None:
        with self._lock:
            self._items[(member_id, run_id)] = session
            self._items.move_to_end((member_id, run_id))
            while len(self._items) > self.size:
                self._items.popitem(last=False)

    def drop(self, member_id: int, run_id: int) -> None:
        with self._lock:
            self._items.pop((member_id, run_id), None)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


CACHE = SessionCache()


# ------------------------------------------------------------------- helpers
def _ms(delta) -> int:
    return max(0, int(delta.total_seconds() * 1000))


def _replay(run: dict, entries: list[dict]) -> GameSession:
    try:
        return GameSession.replay(run["play_mode"], run["difficulty"], run["stage_id"], entries)
    except SessionError as exc:  # 저장된 로그가 재실행되지 않으면 데이터 무결성 문제
        raise LinuxQuestError(500, "REPLAY_FAILED", "게임 기록을 복원하지 못했습니다.") from exc


def _session_for(cursor, run: dict, member_id: int) -> GameSession:
    session = CACHE.take(member_id, run["match_id"])
    stored = repo.entries(cursor, run["match_id"], member_id)
    if session is None or len(session.entries) != len(stored):
        session = _replay(run, stored)
    return session


def _remaining_ms(run: dict) -> int | None:
    if run.get("deadline_at") is None:
        return None
    if run["run_status"] != "RUNNING":
        return 0
    return _ms(run["deadline_at"] - run["db_now"]) if run["deadline_at"] > run["db_now"] else 0


def _run_meta(run: dict) -> dict:
    return {
        "run_id": run["match_id"],
        "mode": run["play_mode"],
        "difficulty": run["difficulty"],
        "stage_id": run["stage_id"],
        "status": run["run_status"],
        "official": True,
        "remaining_ms": _remaining_ms(run),
        "time_limit_ms": (TIME_ATTACK[run["difficulty"]]["limit_seconds"] * 1000
                          if run["play_mode"] == "TIME_ATTACK" else None),
        "elapsed_ms": _ms((run.get("finished_at") or run["db_now"]) - run["started_at"]),
    }


def _compact_result(result: dict) -> dict:
    result = dict(result)
    history = result.get("history") or []
    result["history"] = [
        {**item, "output": (item.get("output") or "")[:300]} for item in history[-RESULT_HISTORY:]
    ]
    return result


def _ta_summary(session: GameSession, run: dict, elapsed_ms: int, *, expired: bool) -> dict:
    limit_s = TIME_ATTACK[run["difficulty"]]["limit_seconds"]
    stages = []
    base = 0
    hints = 0
    for sid in session.stage_ids:
        progress = session.progress[sid]
        stage = STAGES[sid]
        hints += progress.hints
        base += progress.score if progress.cleared else 0
        stages.append({"stage_id": sid, "title": stage.title, "cleared": progress.cleared,
                       "skipped": progress.skipped, "hints_used": progress.hints,
                       "command_count": progress.commands, "score": progress.score if progress.cleared else 0})
    cleared = session.cleared_count()
    remaining_s = 0 if expired else max(0, limit_s - elapsed_ms // 1000)
    bonus = time_attack_bonus(remaining_s, cleared, len(session.stage_ids))
    return {
        "mode": "TIME_ATTACK", "difficulty": run["difficulty"], "cleared_count": cleared,
        "total": len(session.stage_ids), "base_score": base, "time_bonus": bonus, "score": base + bonus,
        "hints_used": hints, "command_count": session.total_commands,
        "duration_ms": min(elapsed_ms, limit_s * 1000), "expired": expired, "stages": stages,
    }


def _finalize_time_attack(cursor, run: dict, session: GameSession, member_id: int, *, expired: bool) -> dict:
    elapsed = _ms(run["db_now"] - run["started_at"])
    summary = _ta_summary(session, run, elapsed, expired=expired)
    repo.finalize(cursor, run["match_id"], member_id, status="EXPIRED" if expired else "FINISHED",
                  score=summary["score"], duration_ms=summary["duration_ms"],
                  cleared_count=summary["cleared_count"], hints_used=summary["hints_used"],
                  command_count=summary["command_count"], xp_awarded=0,
                  result={**summary, "xp": {"status": "NOT_APPLICABLE", "xp": 0}})
    summary["xp"] = {"status": "NOT_APPLICABLE", "xp": 0}
    summary["official"] = True
    return summary


def _story_achievements(cursor, member_id: int, stage_id: str, run_id: int) -> list[str]:
    granted = []
    candidates = ["LQ_HELLO_LINUX"] + [code for code, ids in STAGE_ACHIEVEMENTS.items() if stage_id in ids]
    # 이번 경기는 아직 확정 전이므로 집계에 직접 포함한다.
    records = {row["stage_id"] for row in repo.stage_records(cursor, member_id)} | {stage_id}
    if {s.id for s in stages_for("NORMAL")} <= records:
        candidates.append("LQ_LINUX_ENGINEER")
    if {s.id for s in stages_for("HARD")} <= records:
        candidates.append("LQ_DEVOPS_MASTER")
    if set(STAGES) <= records:
        candidates.append("LQ_TERMINAL_LEGEND")
    for code in candidates:
        if repo.grant_achievement(cursor, member_id, code, run_id):
            granted.append(code)
    return granted


def _finalize_story(cursor, run: dict, session: GameSession, member_id: int) -> dict:
    stage = STAGES[run["stage_id"]]
    result = session.stage_result(stage.id)
    duration = _ms(run["db_now"] - run["started_at"])
    xp = award_first_clear(cursor, member_id, stage.id, stage.difficulty)
    achievements = _story_achievements(cursor, member_id, stage.id, run["match_id"])
    result.update({"duration_ms": duration, "xp": xp, "achievements": achievements, "official": True,
                   "mode": "STORY"})
    stored = _compact_result(result)
    repo.finalize(cursor, run["match_id"], member_id, status="CLEARED", score=result["score"],
                  duration_ms=duration, cleared_count=1, hints_used=result["hints_used"],
                  command_count=result["command_count"], xp_awarded=xp["xp"], result=stored)
    return stored


def _require_official(cursor) -> int:
    if not repo.official_ready(cursor):
        raise LinuxQuestError(503, "OFFICIAL_UNAVAILABLE",
                              "공식 기록 저장소(DB 마이그레이션 079)가 준비되지 않았습니다. 연습 모드로 플레이할 수 있습니다.")
    game = repo.game_id(cursor)
    if game is None:
        raise LinuxQuestError(503, "OFFICIAL_UNAVAILABLE", "LINUX QUEST 게임이 공개 상태가 아닙니다.")
    return game


def _validate_target(mode: str, difficulty: str | None, stage_id: str | None) -> tuple[str, str | None]:
    if mode == "STORY":
        stage = STAGES.get(stage_id or "")
        if stage is None:
            raise LinuxQuestError(404, "STAGE_NOT_FOUND", "존재하지 않는 스테이지입니다.")
        return stage.difficulty, stage.id
    if mode == "TIME_ATTACK":
        if difficulty not in TIME_ATTACK:
            raise LinuxQuestError(422, "INVALID_DIFFICULTY", "난이도를 선택해주세요.")
        return difficulty, None
    raise LinuxQuestError(422, "INVALID_MODE", "공식 기록은 스토리·타임어택 모드에서만 지원합니다.")


# ------------------------------------------------------------------ catalog
def catalog() -> dict:
    difficulties = []
    for key in DIFFICULTIES:
        meta = DIFFICULTY_META[key]
        difficulties.append({
            "key": key, **meta,
            "stages": [{"id": s.id, "order": s.order, "title": s.title, "sender": s.sender,
                        "sender_role": s.sender_role, "commands": list(s.commands), "tags": list(s.tags),
                        "base_score": s.base_score, "simulated": bool(s.simulated_note)}
                       for s in stages_for(key)],
            "time_attack": {"seconds": TIME_ATTACK[key]["limit_seconds"], "stage_count": len(TIME_ATTACK[key]["stages"])},
        })
    return {"game": {"slug": repo.GAME_SLUG, "title": "LINUX QUEST", "slogan": "Master the Terminal."},
            "difficulties": difficulties, "achievements": [{"code": c, "name": n} for c, n in ACHIEVEMENTS.items()],
            "stage_count": len(STAGES), "manual": _manual()}


def _manual() -> list[dict]:
    """Manual 창·Tab 자동 완성용 명령어 사전(엔진의 Command Registry 가 원천)."""
    return [{"name": spec.name, "summary": spec.summary, "usage": spec.usage, "category": spec.category,
             "options": [{"flag": flag, "text": text} for flag, text in spec.options],
             "examples": list(spec.examples)}
            for spec in sorted(REGISTRY.values(), key=lambda item: (item.category, item.name))]


def stage_detail(stage_id: str) -> dict:
    stage = STAGES.get(stage_id)
    if stage is None:
        raise LinuxQuestError(404, "STAGE_NOT_FOUND", "존재하지 않는 스테이지입니다.")
    return stage.public()


# ----------------------------------------------------------------- progress
def progress(member_id: int) -> dict:
    with db_cursor(read_only=True) as cursor:
        if not repo.official_ready(cursor):
            return {"official": False, "reason": "OFFICIAL_UNAVAILABLE", "stages": [], "time_attack": [],
                    "achievements": [], "running": None, "can_play_official": False, "xp_policy": {}}
        records = [dict(row) for row in repo.stage_records(cursor, member_id)]
        bests = [dict(row) for row in repo.time_attack_bests(cursor, member_id)]
        achievements = repo.achievement_codes(cursor, member_id)
        running = repo.running_run(cursor, member_id)
        cohort = repo.member_cohort(cursor, member_id)
        game = repo.game_id(cursor)
        xp_policy = repo.xp_policy(cursor)
    for row in records + bests:
        for key in ("first_cleared_at", "finished_at"):
            if row.get(key) is not None:
                row[key] = row[key].isoformat()
    return {
        "official": True,
        "can_play_official": cohort is not None and game is not None,
        "reason": None if cohort is not None else "NO_COHORT",
        "stages": records,
        "time_attack": bests,
        "achievements": achievements,
        "xp_policy": xp_policy,
        "running": dict(running, deadline_at=running["deadline_at"].isoformat() if running and running["deadline_at"] else None)
        if running else None,
    }


# ------------------------------------------------------------------- runs
def start_run(member_id: int, mode: str, difficulty: str | None, stage_id: str | None) -> dict:
    difficulty, stage_id = _validate_target(mode, difficulty, stage_id)
    _limit("start", member_id)
    limit_seconds = TIME_ATTACK[difficulty]["limit_seconds"] if mode == "TIME_ATTACK" else None
    with db_cursor(commit=True) as cursor:
        game = _require_official(cursor)
        cohort = repo.member_cohort(cursor, member_id)
        if cohort is None:
            raise LinuxQuestError(409, "NO_COHORT",
                                  "기수 등록이 확인된 회원만 공식 기록을 남길 수 있습니다. 연습 모드로 플레이할 수 있습니다.")
        repo.lock_member_start(cursor, member_id)
        repo.abandon_running(cursor, member_id)
        run = repo.create_run(cursor, member_id=member_id, game=game, cohort_id=cohort, mode=mode,
                              difficulty=difficulty, stage_id=stage_id, limit_seconds=limit_seconds)
        run = repo.get_run(cursor, run["match_id"], member_id)
    session = GameSession(mode, difficulty, stage_id)
    CACHE.put(member_id, run["match_id"], session)
    return {"run": _run_meta(run), "view": session.initial_view(), "transcript": []}


def _expire_if_due(cursor, run: dict, member_id: int) -> tuple[dict, dict | None]:
    if run["run_status"] != "RUNNING" or run["deadline_at"] is None or run["db_now"] < run["deadline_at"]:
        return run, None
    session = _session_for(cursor, run, member_id)
    run = dict(run, db_now=run["deadline_at"])
    summary = _finalize_time_attack(cursor, run, session, member_id, expired=True)
    CACHE.drop(member_id, run["match_id"])
    return repo.get_run(cursor, run["match_id"], member_id), summary


def get_run(member_id: int, run_id: int) -> dict:
    with db_cursor(commit=True) as cursor:
        run = repo.lock_run(cursor, run_id, member_id)
        if run is None:
            raise LinuxQuestError(404, "RUN_NOT_FOUND", "게임 세션을 찾을 수 없습니다.")
        run, _ = _expire_if_due(cursor, run, member_id)
        session = _session_for(cursor, run, member_id)
    if run["run_status"] == "RUNNING":
        CACHE.put(member_id, run_id, session)
    view = session.initial_view()
    view["output"] = ""
    return {"run": _run_meta(run), "view": view, "transcript": session.transcript(),
            "result": run["result"] if run["run_status"] != "RUNNING" else None}


def act(member_id: int, run_id: int, kind: str, text: str | None, request_id: str) -> dict:
    _limit("action", member_id)
    entry = {"kind": kind, **({"text": text or ""} if kind == "command" else {})}
    session: GameSession | None = None
    with db_cursor(commit=True) as cursor:
        run = repo.lock_run(cursor, run_id, member_id)
        if run is None:
            raise LinuxQuestError(404, "RUN_NOT_FOUND", "게임 세션을 찾을 수 없습니다.")
        seen = repo.request_seen(cursor, member_id, request_id)
        if seen is not None:
            if seen != run_id:
                raise LinuxQuestError(409, "DUPLICATE_REQUEST", "이미 사용된 요청 ID입니다.")
            session = _session_for(cursor, run, member_id)
            view = session.initial_view()
            view.update(output="", duplicate=True)
            response = {"run": _run_meta(run), "view": view, "result": run["result"] or None}
        else:
            run, expired_summary = _expire_if_due(cursor, run, member_id)
            if expired_summary is not None:
                return {"run": _run_meta(run), "view": None, "result": expired_summary, "events": ["TIME_UP"]}
            if run["run_status"] != "RUNNING":
                raise LinuxQuestError(409, "RUN_FINISHED", "이미 종료된 게임입니다. 새 게임을 시작해주세요.")
            session = _session_for(cursor, run, member_id)
            attempt_no = len(session.entries) + 1
            try:
                view = session.apply(entry)
            except SessionError as exc:
                CACHE.drop(member_id, run_id)
                raise LinuxQuestError(409, "ACTION_REJECTED", str(exc)) from exc
            repo.add_attempt(cursor, run_id=run_id, member_id=member_id, attempt_no=attempt_no,
                             request_id=request_id, submission=session.entries[-1],
                             elapsed_ms=_ms(run["db_now"] - run["started_at"]))
            hints = sum(p.hints for p in session.progress.values())
            repo.update_progress(cursor, run_id, cleared_count=session.cleared_count(), hints_used=hints,
                                 command_count=session.total_commands)
            result = None
            if kind == "command" and session.total_commands == 1 and text and text.strip():
                if repo.grant_achievement(cursor, member_id, "LQ_FIRST_COMMAND", run_id):
                    view["events"].append("ACHIEVEMENT:LQ_FIRST_COMMAND")
            if run["play_mode"] == "STORY" and "STAGE_CLEARED" in view["events"]:
                result = _finalize_story(cursor, run, session, member_id)
                view["events"].extend(f"ACHIEVEMENT:{code}" for code in result["achievements"])
            elif run["play_mode"] == "TIME_ATTACK" and session.finished:
                result = _finalize_time_attack(cursor, run, session, member_id, expired=False)
            run = repo.get_run(cursor, run_id, member_id)
            response = {"run": _run_meta(run), "view": view, "result": result}
    if run["run_status"] == "RUNNING" and session is not None:
        CACHE.put(member_id, run_id, session)
    else:
        CACHE.drop(member_id, run_id)
    return response


def finish(member_id: int, run_id: int) -> dict:
    """타임어택 조기 종료(현재 기록 확정) 또는 스토리 경기 포기."""
    with db_cursor(commit=True) as cursor:
        run = repo.lock_run(cursor, run_id, member_id)
        if run is None:
            raise LinuxQuestError(404, "RUN_NOT_FOUND", "게임 세션을 찾을 수 없습니다.")
        run, expired = _expire_if_due(cursor, run, member_id)
        if expired is not None:
            return {"run": _run_meta(run), "result": expired}
        if run["run_status"] != "RUNNING":
            return {"run": _run_meta(run), "result": run["result"] or None}
        if run["play_mode"] == "TIME_ATTACK":
            session = _session_for(cursor, run, member_id)
            result = _finalize_time_attack(cursor, run, session, member_id, expired=False)
        else:
            repo.abandon_running(cursor, member_id, run_id)
            result = None
        run = repo.get_run(cursor, run_id, member_id)
    CACHE.drop(member_id, run_id)
    return {"run": _run_meta(run), "result": result}


def run_result(member_id: int, run_id: int) -> dict:
    with db_cursor(read_only=True) as cursor:
        run = repo.get_run(cursor, run_id, member_id)
    if run is None:
        raise LinuxQuestError(404, "RUN_NOT_FOUND", "게임 세션을 찾을 수 없습니다.")
    if run["run_status"] == "RUNNING":
        raise LinuxQuestError(409, "RUN_RUNNING", "아직 진행 중인 게임입니다.")
    return {"run": _run_meta(run), "result": run["result"] or None}


def rankings(member_id: int, difficulty: str) -> dict:
    if difficulty not in DIFFICULTIES:
        raise LinuxQuestError(422, "INVALID_DIFFICULTY", "난이도를 선택해주세요.")
    with db_cursor(read_only=True) as cursor:
        if not repo.official_ready(cursor):
            return {"difficulty": difficulty, "official": False, "items": [], "me": None}
        rows = repo.time_attack_ranking(cursor, difficulty)
    items = []
    me = None
    for index, row in enumerate(rows, start=1):
        item = {"rank": index, "nickname": row["nickname"], "cleared_count": row["cleared_count"],
                "score": row["score"], "duration_ms": row["duration_ms"],
                "finished_at": row["finished_at"].isoformat() if row["finished_at"] else None,
                "is_me": row["member_id"] == member_id}
        if item["is_me"]:
            me = item
        if index <= 50:
            items.append(item)
    return {"difficulty": difficulty, "official": True, "items": items, "me": me}


# --------------------------------------------------------- unofficial replay
def practice_execute(member_id: int, mode: str, difficulty: str | None, stage_id: str | None,
                     history: list[dict], entry: dict) -> dict:
    """비공식 무상태 실행. 클라이언트가 보관한 입력 로그를 서버가 재실행할 뿐이므로 기록·XP·랭킹이 없다."""
    _limit("practice", member_id)
    if len(history) > MAX_PRACTICE_ENTRIES:
        raise LinuxQuestError(413, "TOO_MANY_ENTRIES", "연습 기록이 너무 깁니다. 환경을 초기화해주세요.")
    try:
        session = GameSession(mode, difficulty, stage_id)
        for item in history:
            session.apply(item)
        view = session.apply(entry) if entry else session.initial_view()
    except SessionError as exc:
        raise LinuxQuestError(409, "ACTION_REJECTED", str(exc)) from exc
    result = None
    if mode == "STORY" and session.finished and "STAGE_CLEARED" in view["events"]:
        result = _compact_result(session.stage_result(session.stage_ids[0]))
        result.update(official=False, mode="STORY", xp={"status": "UNOFFICIAL", "xp": 0}, achievements=[])
    elif mode == "TIME_ATTACK" and session.finished and "TIME_ATTACK_COMPLETE" in view["events"]:
        fake_run = {"difficulty": difficulty}
        result = _ta_summary(session, fake_run, 0, expired=False)
        result.update(official=False, time_bonus=0, score=result["base_score"],
                      xp={"status": "UNOFFICIAL", "xp": 0})
    if mode == "PRACTICE" and not entry:
        view["output"] = MOTD
    return {"view": view, "result": result, "official": False, "entries": session.entries}
