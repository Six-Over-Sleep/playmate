"""Code Shuffle(python-block) 개인 기록·개인 랭킹 조회.

집계는 모두 PostgreSQL에서 하고 Python은 응답 모양만 만든다. 스냅샷·제출 배열·정답은 읽지 않는다.

기록 계약
- 종료 경기만 집계한다. 요청 회원 자신의 마감 지난 RUNNING 경기는 먼저 EXPIRED로 확정(기존 로직)해 포함하고,
  마감 전 RUNNING 경기는 제외한다. 다른 회원의 경기는 건드리지 않는다.
- difficulty는 요약과 최근 목록에, mode는 최근 목록에만 적용한다(요약은 항상 전체·공식·연습을 나눠 준다).
- 비율은 백분율(소수 1자리). 분모가 0이면 0.0(코딩 배틀 win_rate와 같은 관례). 최고 점수·최단 시간은 기록이 없으면 null.
  clear_rate = CLEARED / 종료 경기, submission_accuracy = 정답 제출 / 유효 제출(형식 오류 422는 유효 제출이 아님).
- 점수(최고·누적)는 현재 점수 정책 버전의 경기만 쓴다. 횟수·시간·XP는 모든 버전을 센다.
- XP는 경기에 확정된 실제 지급량(xp_awarded) 합계이다.
- 진행률은 현재 활성 문제 기준(난이도 필터와 무관하게 항상 전체 난이도). 문제은행 오류면 진행률만 확인 불가로 준다.

랭킹 계약
- 공식(is_ranked) CLEARED, is_valid, 확정 완료, ACTIVE 회원, 현재 점수 정책 버전의 점수 합계. RANK() 공동 순위.
- retired 문제에서 얻은 점수도 유지한다. member_id는 같은 순위 안의 정렬에만 쓰고 응답하지 않는다.
"""
from __future__ import annotations

from app.core.db_connect import db_cursor
from app.python_block import scoring
from app.python_block.bank import DIFFICULTIES, ProblemBankError, get_bank
from app.repositories import python_block_repository as repo
from app.services import python_block_readiness as readiness
from app.services import python_block_service as game

RANKING_SIZE = 50
MODE_RANKED = {"ALL": None, "RANKED": True, "PRACTICE": False}


def _difficulty_filter(difficulty: str) -> str | None:
    return None if difficulty == "ALL" else difficulty


def _rate(part: int, whole: int) -> float:
    return round(part / whole * 100, 1) if whole else 0.0


def _stats_view(row: dict | None) -> dict:
    row = row or {}
    finished, cleared = row.get("finished_count", 0), row.get("cleared_count", 0)
    submissions = row.get("submission_count", 0)
    return {
        "finished_count": finished,
        "cleared_count": cleared,
        "failed_count": row.get("failed_count", 0),
        "expired_count": row.get("expired_count", 0),
        "abandoned_count": row.get("abandoned_count", 0),
        "clear_rate": _rate(cleared, finished),
        "best_score": row.get("best_score"),
        "fastest_clear_ms": row.get("fastest_clear_ms"),
        "submission_count": submissions,
        "correct_submission_count": cleared,  # 정답 제출은 경기를 끝내므로 CLEARED 경기당 정확히 1회
        "submission_accuracy": _rate(cleared, submissions),
        "total_score": row.get("total_score", 0),
        "xp_awarded": row.get("xp_awarded", 0),
    }


def _active_problems() -> list[tuple[str, str]] | None:
    try:
        bank = get_bank()
    except ProblemBankError:
        return None
    return [(problem.id, difficulty) for difficulty in DIFFICULTIES for problem in bank.active(difficulty)]


def _progress_view(rows: list[dict] | None) -> dict:
    if rows is None:
        return {"available": False, "reason": "BANK_INVALID",
                "reason_message": readiness.REASON_MESSAGES["BANK_INVALID"], "difficulties": []}
    found = {row["difficulty"]: row for row in rows}
    items = []
    for difficulty in DIFFICULTIES:
        row = found.get(difficulty) or {"active_count": 0, "attempted_count": 0, "cleared_count": 0}
        items.append({
            "difficulty": difficulty,
            "active_count": row["active_count"],
            "attempted_count": row["attempted_count"],
            "cleared_count": row["cleared_count"],
            "remaining_count": row["active_count"] - row["attempted_count"],
        })
    return {"available": True, "reason": None, "reason_message": None, "difficulties": items}


def _records_tx(cursor, member_id: int, difficulty: str | None, ranked: bool | None, limit: int, offset: int,
                active: list[tuple[str, str]] | None):
    game.expire_own_run(cursor, member_id)
    version = scoring.SCORE_POLICY_VERSION
    return (
        repo.record_summary(cursor, member_id, difficulty, version),
        repo.recent_runs(cursor, member_id, difficulty, ranked, limit, offset),
        repo.problem_progress(cursor, member_id, active) if active is not None else None,
    )


def records(member_id: int, difficulty: str = "ALL", mode: str = "ALL", limit: int = 20, offset: int = 0) -> dict:
    game.limit_request("read", member_id)
    game.require_core()
    rows, runs, progress = game.run_transaction(
        _records_tx, member_id, _difficulty_filter(difficulty), MODE_RANKED[mode], limit, offset, _active_problems())
    summary = {name: _stats_view(rows.get(name)) for name in ("all", "ranked", "practice")}
    total = summary["all" if mode == "ALL" else mode.lower()]["finished_count"]
    return {
        "difficulty": difficulty,
        "mode": mode,
        "score_policy_version": scoring.SCORE_POLICY_VERSION,
        "summary": summary,
        "progress": _progress_view(progress),
        "runs": {"items": runs, "total": total, "limit": limit, "offset": offset},
    }


def rankings(member_id: int, difficulty: str = "ALL") -> dict:
    game.limit_request("read", member_id)
    game.require_core()
    with db_cursor(read_only=True) as cursor:
        rows = repo.ranking(cursor, member_id, _difficulty_filter(difficulty), scoring.SCORE_POLICY_VERSION,
                            RANKING_SIZE)
    items, me = [], None
    for row in rows:
        item = {key: row[key] for key in ("rank", "nickname", "total_score", "cleared_count", "best_score")}
        item["is_me"] = row["member_id"] == member_id
        if item["is_me"]:
            me = item
        if row["position"] <= RANKING_SIZE:
            items.append(item)
    return {
        "difficulty": difficulty,
        "score_policy_version": scoring.SCORE_POLICY_VERSION,
        "total_participants": rows[0]["total_participants"] if rows else 0,
        "items": items,
        "me": me,
    }
