"""Code Shuffle(python-block) 업무 로직.

서버가 진실의 원천이다.
- 클라이언트는 난이도·재도전 대상·제출 순서(발급된 공개 블록 ID 배열)·request_id만 보낸다.
  회원·기수·점수·XP·시각·공식 여부·문제·정답·스냅샷은 받지 않는다(스키마 extra="forbid").
- 출제 내용은 시작 시 스냅샷(python_block_runs.snapshot)으로 고정하고, 이후 판정·화면은 스냅샷만으로 복원한다.
  문제 파일이 바뀌어도 진행 중·종료 경기에는 영향이 없다.
- 시각은 모두 DB 시각이다. 경기 행을 잠근 뒤 clock_timestamp()를 다시 읽어 판정한다.
  마감 시각과 같거나 지나면 시간 초과(EXPIRED)이며 정답 점수를 계산하지 않는다.
- 스케줄러가 없다. 조회·제출·포기·시작 중 마감이 지난 RUNNING 경기를 발견하면 그 자리에서 EXPIRED로 확정하고 커밋한다.

트랜잭션 규칙
- 업무 1건 = db_cursor(commit=True) 1개. 응답 데이터(스냅샷 복원·화면 구성)는 커밋 이후에 만든다.
- PythonBlockError는 '그 시점까지의 쓰기를 그대로 커밋해도 되는 경우'에만 트랜잭션 안에서 발생시킨다.
  실제로는 (1) 아무것도 쓰지 않은 검증 단계, (2) 마감 확정(EXPIRED) 직후 두 경우뿐이다. _transaction은 이 오류를
  잡아 커밋을 마친 뒤 다시 발생시킨다(시간 초과 확정이 HTTP 오류 때문에 롤백되지 않게 한다).
- 그 밖의 예외(DB 오류·버그)는 db_cursor가 전체 롤백한다. CommitOutcomeUnknownError(커밋 결과 불명)는
  롤백으로 간주하지 않고 그대로 전파한다(전역 처리기가 503). 클라이언트는 같은 request_id로 재전송해 결과를 확인한다.

잠금 순서: 회원 시작 advisory lock(시작만) → python_block_runs FOR UPDATE → games FOR SHARE(새 경기 생성 직전만) →
game_matches → game_match_players → game_attempts → member_levels FOR UPDATE → member_xp_history.
조회·제출·포기는 games를 잠그지 않으므로 비공개 전환과 무관하게 기존 경기를 끝낼 수 있다.

요청 제한: 프로세스 메모리 기반 슬라이딩 윈도. 다중 워커·다중 서버에서는 워커별로 따로 센다(문서화된 한계).
최종 정합성(진행 중 경기 1개·제출 3회·XP 1회)은 요청 제한이 아니라 DB 잠금·제약이 보장한다.
"""
from __future__ import annotations

import logging
import secrets
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.core.db_connect import db_cursor
from app.python_block import hint_bank, scoring
from app.python_block.bank import ProblemBankError, get_bank
from app.python_block.grader import (
    IssueError,
    SubmissionError,
    from_snapshot,
    issue_problem,
    judge,
    public_view,
    reveal_view,
    to_snapshot,
)
from app.repositories import python_block_repository as repo
from app.services import python_block_readiness as readiness
from app.services import python_block_xp_service as xp

logger = logging.getLogger(__name__)

DIFFICULTIES = ("EASY", "NORMAL", "HARD")
MATCH_STATUS = {"CLEARED": "FINISHED", "FAILED": "FINISHED", "EXPIRED": "EXPIRED", "ABANDONED": "CANCELLED"}


class PythonBlockError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


NOT_FOUND = (404, "RUN_NOT_FOUND", "경기를 찾을 수 없습니다.")
DATA_INVALID = (500, "RUN_DATA_INVALID", "게임 기록을 불러오지 못했습니다.")


def _error(spec: tuple[int, str, str]) -> PythonBlockError:
    return PythonBlockError(*spec)


# ----------------------------------------------------------------- rate limit
class RateLimiter:
    """프로세스 메모리 기반 슬라이딩 윈도(회원·구간별). 다중 워커에서는 워커별로 적용된다."""

    def __init__(self):
        self._hits: dict[tuple[str, int], deque] = {}
        self._hint_hits: OrderedDict[int, deque] = OrderedDict()
        self._lock = threading.Lock()

    def check(self, bucket: str, member_id: int, limit: int, window: float) -> None:
        with self._lock:
            now = time.monotonic()
            if bucket == "hint":
                # 마지막 허용 시각 순으로 만료 회원을 제거한다. 포화 시 기존 한도를 우회하지 않는다.
                while self._hint_hits and now - next(iter(self._hint_hits.values()))[-1] >= window:
                    self._hint_hits.popitem(last=False)
                if member_id not in self._hint_hits and len(self._hint_hits) >= HINT_MEMBER_LIMIT:
                    raise PythonBlockError(429, "RATE_LIMITED", "잠시 후 다시 시도해주세요.")
                hits = self._hint_hits.setdefault(member_id, deque())
            else:
                hits = self._hits.setdefault((bucket, member_id), deque())
            while hits and (now - hits[0] >= window if bucket == "hint" else now - hits[0] > window):
                hits.popleft()
            if len(hits) >= limit:
                raise PythonBlockError(429, "RATE_LIMITED", "요청이 너무 많습니다. 잠시 후 다시 시도해주세요.")
            hits.append(now)
            if bucket == "hint":
                self._hint_hits.move_to_end(member_id)
                return
            if len(self._hits) > 20000:
                self._hits = {k: v for k, v in self._hits.items() if v and now - v[-1] <= 600}

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
            self._hint_hits.clear()


LIMITER = RateLimiter()
HINT_MEMBER_LIMIT = 20000
LIMITS = {
    "hint": (20, 60.0),
    "start": (20, 600.0),
    "submit": (30, 60.0),
    "abandon": (20, 60.0),
    "read": (120, 60.0),
}


def _limit(bucket: str, member_id: int) -> None:
    limit, window = LIMITS[bucket]
    LIMITER.check(bucket, member_id, limit, window)


# ----------------------------------------------------------------- readiness
READINESS_STATUS = {"GAME_NOT_PUBLISHED": 403}


def _readiness_error(reason: str) -> PythonBlockError:
    return PythonBlockError(READINESS_STATUS.get(reason, 503), reason,
                            readiness.REASON_MESSAGES.get(reason, "게임을 사용할 수 없습니다."))


def _require_core() -> readiness.Readiness:
    state = readiness.current()
    if not state.core_ready:
        if state.missing:
            logger.warning("python-block 준비 안 됨(%s): %s", state.core_reason, ", ".join(state.missing))
        raise _readiness_error(state.core_reason)
    return state


# ----------------------------------------------------------------- helpers
def _ms(delta: timedelta) -> int:
    return max(0, delta // timedelta(milliseconds=1))


def _transaction(fn, *args):
    """업무 1건을 한 트랜잭션으로 실행한다. PythonBlockError는 커밋 후 다시 발생시킨다(모듈 설명 참조)."""
    deferred: PythonBlockError | None = None
    with db_cursor(commit=True) as cursor:
        try:
            outcome = fn(cursor, *args)
        except PythonBlockError as exc:
            deferred = exc
    if deferred is not None:
        raise deferred
    return outcome


def _restore(row: dict):
    """스냅샷으로 출제를 복원한다. 손상·불일치는 내부 정보 없이 RUN_DATA_INVALID."""
    try:
        issue = from_snapshot(row["snapshot"])
    except ProblemBankError:
        logger.error("python-block 스냅샷 복원 실패 match_id=%s", row["match_id"])
        raise _error(DATA_INVALID) from None
    problem = issue.problem
    if (problem.id != row["problem_id"] or problem.version != row["problem_version"]
            or problem.content_hash != row["problem_hash"] or problem.difficulty != row["difficulty"]):
        logger.error("python-block 스냅샷 메타데이터 불일치 match_id=%s", row["match_id"])
        raise _error(DATA_INVALID)
    return issue


def _finish(cursor, run: dict, status: str, now: datetime, *, score: int = 0, remaining: int | None = None):
    """경기 종료(전용 상태 → 공용 경기 → 참가자)와 XP 확정을 같은 트랜잭션에서 실행한다."""
    if status == "EXPIRED":
        finished_at, duration = run["deadline_at"], run["time_limit_ms"]
    else:
        finished_at, duration = now, _ms(now - run["started_at"])
    repo.finish_run(cursor, run, status=status, finished_at=finished_at,
                    count_submission=status in ("CLEARED", "FAILED"), remaining_ms=remaining, score=score,
                    duration_ms=duration, finalized_at=now)
    return xp.finalize(cursor, {**run, "run_status": status}, now, repo.set_xp)


def _expire_if_due(cursor, run: dict, now: datetime) -> bool:
    """잠긴 RUNNING 경기가 마감을 지났으면 EXPIRED로 확정한다(호출자 트랜잭션에서 커밋)."""
    if run["run_status"] == "RUNNING" and scoring.is_expired(now, run["deadline_at"]):
        _finish(cursor, run, "EXPIRED", now)
        return True
    return False


@dataclass
class Snapshot:
    """커밋 직전 상태(응답은 커밋 후 이것으로 만든다)."""
    row: dict
    now: datetime


def _capture(cursor, run_id: int, member_id: int) -> Snapshot:
    row = repo.get_run(cursor, run_id, member_id)
    return Snapshot(dict(row), repo.db_now(cursor))


def _run_view(state: Snapshot, issue=None) -> dict:
    row, now = state.row, state.now
    issue = issue or _restore(row)
    running = row["run_status"] == "RUNNING"
    return {
        "run_id": row["match_id"],
        "difficulty": row["difficulty"],
        "is_ranked": bool(row["is_ranked"]),
        "run_status": row["run_status"],
        "attempts_used": row["attempts_used"],
        "max_attempts": row["max_attempts"],
        "remaining_attempts": row["max_attempts"] - row["attempts_used"] if running else 0,
        "time_limit_ms": row["time_limit_ms"],
        "started_at": row["started_at"],
        "deadline_at": row["deadline_at"],
        "server_now": now,
        "remaining_ms": scoring.remaining_ms(now, row["deadline_at"]) if running else 0,
        "finished_at": None if running else row["finished_at"],
        "score": None if running else row["score"],
        "xp_status": None if running else row["xp_status"],
        "xp_awarded": 0 if running else row["xp_awarded"],
        "problem": public_view(issue),
    }


# ----------------------------------------------------------------- config
def config(member_id: int) -> dict:
    _limit("read", member_id)
    state = readiness.current()
    return {
        "available": state.core_ready,
        "can_start": state.can_start,
        "reason": state.start_reason,
        "reason_message": readiness.REASON_MESSAGES.get(state.start_reason) if state.start_reason else None,
        "xp_available": state.xp_ready,
        "xp_reason": state.xp_reason,
        "score_policy_version": scoring.SCORE_POLICY_VERSION,
        "max_attempts": scoring.MAX_ATTEMPTS,
        "daily_xp_limit": state.daily_xp_limit if state.xp_ready else None,
        "difficulties": [
            {
                "difficulty": difficulty,
                "time_limit_ms": scoring.time_limit_ms(difficulty),
                "xp_amount": state.xp_amounts.get(difficulty) if state.xp_ready else None,
                "problem_count": state.problem_counts.get(difficulty, 0),
            }
            for difficulty in DIFFICULTIES
        ],
    }


# ----------------------------------------------------------------- start
def _pick_problem(cursor, member_id: int, difficulty: str, bank):
    """미플레이(공식 기록 없는) 활성 문제를 우선 출제(공식). 모두 플레이했으면 연습(직전 문제 제외)."""
    active = bank.active(difficulty)
    if not active:
        raise _readiness_error("NO_PROBLEMS")
    played = repo.ranked_problem_ids(cursor, member_id)
    fresh = [problem for problem in active if problem.id not in played]
    rng = secrets.SystemRandom()
    if fresh:
        return rng.choice(fresh), True
    last = repo.last_problem_id(cursor, member_id, difficulty)
    pool = [problem for problem in active if problem.id != last] or list(active)
    return rng.choice(pool), False


def _require_published(game: dict | None) -> dict:
    if game is None:
        raise _readiness_error("GAME_MISSING")
    if game["status"] != "PUBLISHED":
        raise _readiness_error("GAME_NOT_PUBLISHED")
    return game


def _start_tx(cursor, member_id: int, difficulty: str, retry_of: int | None, bank):
    _require_published(repo.game(cursor))  # 빠른 거부. 최종 판정은 생성 직전 잠금 조회로 한다
    cohort_id = repo.member_cohort(cursor, member_id)
    if cohort_id is None:
        raise PythonBlockError(403, "NO_COHORT", "기수 정보가 확인된 회원만 게임을 시작할 수 있습니다.")
    repo.lock_member_start(cursor, member_id)
    running = repo.lock_running_run(cursor, member_id)
    # 시각은 반드시 행 잠금을 얻은 뒤에 읽는다(잠금 대기 중 마감이 지날 수 있다)
    if running is not None and not _expire_if_due(cursor, running, repo.db_now(cursor)):
        if running["difficulty"] == difficulty and retry_of is None:
            return False, _capture(cursor, running["match_id"], member_id), None
        raise PythonBlockError(409, "RUN_IN_PROGRESS", "진행 중인 경기가 있습니다. 먼저 끝내거나 포기해주세요.")

    if retry_of is not None:
        previous = repo.get_run(cursor, retry_of, member_id)
        if previous is None:
            raise _error(NOT_FOUND)
        if previous["run_status"] == "RUNNING":
            raise PythonBlockError(409, "RETRY_NOT_FINISHED", "끝난 경기만 다시 도전할 수 있습니다.")
        if previous["difficulty"] != difficulty:
            raise PythonBlockError(422, "DIFFICULTY_MISMATCH", "재도전 경기와 난이도가 다릅니다.")
        problem = bank.get(previous["problem_id"])
        if problem is None or not problem.active:
            raise PythonBlockError(409, "PROBLEM_RETIRED", "더 이상 출제되지 않는 문제입니다.")
        if problem.difficulty != difficulty:
            raise PythonBlockError(409, "PROBLEM_DIFFICULTY_CHANGED", "문제의 난이도가 바뀌어 다시 도전할 수 없습니다.")
        is_ranked = False  # 명시적 재도전은 항상 연습
    else:
        problem, is_ranked = _pick_problem(cursor, member_id, difficulty, bank)

    try:
        issue = issue_problem(problem)
    except IssueError:
        logger.error("python-block 출제 실패 problem_id=%s", problem.id)
        raise PythonBlockError(503, "PROBLEM_UNAVAILABLE", "문제를 출제하지 못했습니다.") from None
    # 앞선 잠금 대기 중 비공개로 바뀌었을 수 있다. 최신 상태를 FOR SHARE로 다시 확인하고 커밋까지 유지한다
    game = _require_published(repo.lock_game(cursor))
    run_id = repo.create_run(
        cursor, game_id=game["game_id"], member_id=member_id, cohort_id=cohort_id, difficulty=difficulty,
        problem_id=problem.id, problem_version=problem.version, problem_hash=problem.content_hash,
        is_ranked=is_ranked, time_limit_ms=scoring.time_limit_ms(difficulty), max_attempts=scoring.MAX_ATTEMPTS,
        score_policy_version=scoring.SCORE_POLICY_VERSION, snapshot=to_snapshot(issue),
    )
    return True, _capture(cursor, run_id, member_id), issue


def start_run(member_id: int, difficulty: str, retry_of: int | None = None) -> tuple[bool, dict]:
    """반환: (새로 만들었는지, 경기 화면). 같은 난이도 진행 중 경기가 있으면 그 경기를 돌려준다."""
    _limit("start", member_id)
    state = _require_core()
    if difficulty not in DIFFICULTIES:
        raise PythonBlockError(422, "INVALID_DIFFICULTY", "알 수 없는 난이도입니다.")
    if not state.can_start and state.start_reason != "GAME_NOT_PUBLISHED":
        raise _readiness_error(state.start_reason)  # 게임 공개 여부는 트랜잭션 안에서 최신 값으로 다시 본다
    try:
        bank = get_bank()
    except ProblemBankError:
        raise _readiness_error("BANK_INVALID") from None
    created, snapshot, issue = _transaction(_start_tx, member_id, difficulty, retry_of, bank)
    return created, _run_view(snapshot, issue)


# ----------------------------------------------------------------- reads
def _hint_tx(cursor, member_id: int, run_id: int, level: int, bank: hint_bank.HintBank) -> dict:
    run = repo.lock_run(cursor, run_id, member_id)
    if run is None:
        raise _error(NOT_FOUND)
    if run["run_status"] != "RUNNING":
        raise PythonBlockError(409, "RUN_FINISHED", "이미 끝난 경기입니다.")
    if _expire_if_due(cursor, run, repo.db_now(cursor)):
        raise PythonBlockError(409, "RUN_EXPIRED", "제한 시간이 지나 경기가 종료되었습니다.")
    if run["is_ranked"] is not False:
        raise PythonBlockError(403, "HINT_PRACTICE_ONLY", "연습 경기에서만 힌트를 볼 수 있어요.")
    problem = _restore(run).problem
    hint = bank.entries.get((problem.id, problem.version, problem.content_hash))
    if _expire_if_due(cursor, run, repo.db_now(cursor)):
        raise PythonBlockError(409, "RUN_EXPIRED", "제한 시간이 지나 경기가 종료되었습니다.")
    if hint is None:
        raise PythonBlockError(503, "HINT_UNAVAILABLE", "이 문제의 힌트를 사용할 수 없어요.")
    return {"run_id": run_id, "level": level, "text": hint.texts[level - 1]}


def get_hint(member_id: int, run_id: int, level: int) -> dict:
    if type(level) is not int or level not in (1, 2):
        raise PythonBlockError(422, "INVALID_HINT_LEVEL", "힌트 단계를 확인해주세요.")
    _limit("hint", member_id)
    _require_core()
    return _transaction(_hint_tx, member_id, run_id, level, hint_bank.get_hints())


def _read_tx(cursor, member_id: int, run_id: int) -> Snapshot:
    row = repo.get_run(cursor, run_id, member_id)
    if row is None:
        raise _error(NOT_FOUND)
    if row["run_status"] == "RUNNING" and scoring.is_expired(repo.db_now(cursor), row["deadline_at"]):
        locked = repo.lock_run(cursor, run_id, member_id)
        _expire_if_due(cursor, locked, repo.db_now(cursor))
    return _capture(cursor, run_id, member_id)


def get_run(member_id: int, run_id: int) -> dict:
    _limit("read", member_id)
    _require_core()
    return _run_view(_transaction(_read_tx, member_id, run_id))


def expire_own_run(cursor, member_id: int) -> None:
    """회원 자신의 마감 지난 RUNNING 경기만 확정한다(기록 조회용, 만료가 아니면 잠그지 않는다)."""
    running = repo.running_deadline(cursor, member_id)
    if running is None or not scoring.is_expired(repo.db_now(cursor), running["deadline_at"]):
        return
    locked = repo.lock_run(cursor, running["match_id"], member_id)
    _expire_if_due(cursor, locked, repo.db_now(cursor))


def _current_tx(cursor, member_id: int):
    run_id = repo.latest_running_id(cursor, member_id)
    if run_id is None:
        return None, None
    state = _read_tx(cursor, member_id, run_id)
    if state.row["run_status"] != "RUNNING":
        # 확인하는 사이 다른 요청이 정답·실패·포기로 끝냈을 수 있다. 실제 EXPIRED만 만료로 알린다
        return None, run_id if state.row["run_status"] == "EXPIRED" else None
    return state, None


def current_run(member_id: int) -> dict:
    _limit("read", member_id)
    _require_core()
    state, expired_id = _transaction(_current_tx, member_id)
    return {"run": _run_view(state) if state else None, "expired_run_id": expired_id}


def _attempt_view(row: dict) -> dict:
    order = row["submission"].get("order") if isinstance(row["submission"], dict) else None
    return {"attempt_no": row["attempt_no"], "correct": bool(row["is_correct"]),
            "order": list(order) if isinstance(order, list) else []}


def _result_tx(cursor, member_id: int, run_id: int):
    state = _read_tx(cursor, member_id, run_id)
    if state.row["run_status"] == "RUNNING":
        raise PythonBlockError(409, "RUN_IN_PROGRESS", "진행 중인 경기는 결과를 볼 수 없습니다.")
    return state, repo.attempts(cursor, run_id, member_id)


def result(member_id: int, run_id: int) -> dict:
    _limit("read", member_id)
    _require_core()
    state, attempts = _transaction(_result_tx, member_id, run_id)
    issue = _restore(state.row)
    return {
        "run": _run_view(state, issue),
        "attempts": [_attempt_view(row) for row in attempts],
        "reveal": reveal_view(issue),
    }


# ----------------------------------------------------------------- submit
def _submit_tx(cursor, member_id: int, run_id: int, request_id: str, order: list):
    # 1) 소유 경기 잠금(다른 회원 경기는 404)  2) 잠금 후 DB 시각
    run = repo.lock_run(cursor, run_id, member_id)
    if run is None:
        raise _error(NOT_FOUND)
    now = repo.db_now(cursor)
    # 3) request_id 재전송: 같은 경기·같은 배열이면 저장된 결과 재생, 아니면 409(다른 경기 정보는 응답하지 않음)
    seen = repo.attempt_by_request(cursor, member_id, request_id)
    if seen is not None:
        _expire_if_due(cursor, run, now)  # 재전송이어도 마감 지난 RUNNING은 확정한다(기록·횟수·점수 추가 없음)
        if seen["match_id"] == run_id and seen["submission"] == {"order": list(order)}:
            return seen, True, _capture(cursor, run_id, member_id)
        raise PythonBlockError(409, "REQUEST_ID_REUSED", "이미 다른 요청에 사용한 request_id입니다.")
    # 4) 종료된 경기 거부  5) 마감 경과 → EXPIRED 확정 후 커밋하고 409
    if run["run_status"] != "RUNNING":
        raise PythonBlockError(409, "RUN_FINISHED", "이미 끝난 경기입니다.")
    if _expire_if_due(cursor, run, now):
        raise PythonBlockError(409, "RUN_EXPIRED", "제한 시간이 지나 경기가 종료되었습니다.")
    # 6) 스냅샷 복원  7) 형식·발급 ID 검증(실패는 422, 제출 횟수 미소모)
    issue = _restore(run)
    try:
        correct = judge(issue, order).correct
    except SubmissionError as exc:
        raise PythonBlockError(422, exc.code, "제출 형식이 올바르지 않습니다.") from None
    # 8) 점수 계산(DB 시각)  9) game_attempts 기록(request_id UNIQUE 경쟁은 409)
    attempt_no = run["attempts_used"] + 1
    remaining = scoring.remaining_ms(now, run["deadline_at"]) if correct else None
    points = scoring.clear_score(remaining_ms=remaining, time_limit_ms=run["time_limit_ms"],
                                 previous_wrong=run["attempts_used"]) if correct else 0
    inserted = repo.insert_attempt(cursor, run_id=run_id, member_id=member_id, attempt_no=attempt_no,
                                   request_id=request_id, order=list(order), is_correct=correct, points=points,
                                   elapsed_ms=_ms(now - run["started_at"]), submitted_at=now)
    if not inserted:
        raise PythonBlockError(409, "REQUEST_ID_REUSED", "이미 다른 요청에 사용한 request_id입니다.")
    # 10) 경기 상태 갱신(정답 CLEARED / 마지막 오답 FAILED / 그 외 제출 수 +1)  11) 종료 시 XP 확정
    if correct:
        _finish(cursor, run, "CLEARED", now, score=points, remaining=remaining)
    elif attempt_no >= run["max_attempts"]:
        _finish(cursor, run, "FAILED", now)
    else:
        repo.record_wrong(cursor, run_id)
    attempt = {"attempt_no": attempt_no, "is_correct": correct, "submission": {"order": list(order)}}
    return attempt, False, _capture(cursor, run_id, member_id)


def submit(member_id: int, run_id: int, request_id: str, order: list) -> dict:
    _limit("submit", member_id)
    _require_core()
    attempt, replayed, state = _transaction(_submit_tx, member_id, run_id, request_id, order)
    return {
        "attempt_no": attempt["attempt_no"],
        "correct": bool(attempt["is_correct"]),
        "replayed": replayed,
        "run": _run_view(state),
    }


# ----------------------------------------------------------------- abandon
def _abandon_tx(cursor, member_id: int, run_id: int) -> Snapshot:
    run = repo.lock_run(cursor, run_id, member_id)
    if run is None:
        raise _error(NOT_FOUND)
    now = repo.db_now(cursor)
    if run["run_status"] == "RUNNING" and not _expire_if_due(cursor, run, now):
        _finish(cursor, run, "ABANDONED", now)
    elif run["run_status"] in ("CLEARED", "FAILED"):
        raise PythonBlockError(409, "RUN_FINISHED", "이미 끝난 경기입니다.")
    # ABANDONED·EXPIRED 경기에 대한 재요청은 변경 없이 현재 상태를 돌려준다(멱등)
    return _capture(cursor, run_id, member_id)


def abandon(member_id: int, run_id: int) -> dict:
    _limit("abandon", member_id)
    _require_core()
    return _run_view(_transaction(_abandon_tx, member_id, run_id))


# 같은 게임의 조회 서비스(python_block_records_service)가 재사용하는 공통 처리
limit_request = _limit
require_core = _require_core
run_transaction = _transaction
