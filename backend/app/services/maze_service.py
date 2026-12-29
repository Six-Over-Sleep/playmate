"""미로찾기(이슈 #292): 난이도별 최초 클리어 XP. 새 테이블 없이 기존 XP 원장·정책·레벨을 쓴다.

- 플레이 중에는 API를 부르지 않는다. 프론트가 같은 문제은행 결과표로 이동·오답을 처리한다.
- 진행 현황: 쿼리 1개로 난이도별 지급량(xp_award_policies)과 클리어 여부(member_xp_history)를 같이 읽는다.
- 클리어: 문제은행으로 서버 재채점 → 정책 지급량 → maze_xp_service.award_once (event_key UNIQUE 로 1회).
- 퀴즈 일일 XP 상한과는 별개다(최초 1회 보상).
"""
from fastapi import HTTPException

from app.core import maze_bank as bank
from app.core.db_connect import db_cursor
from app.services.maze_xp_service import award_once
from app.services.xp_service import read_xp_amount


def progress(member_id: int) -> dict:
    with db_cursor(read_only=True) as cursor:
        cursor.execute(
            """
            SELECT k.difficulty, p.xp_amount, (h.history_id IS NOT NULL) AS cleared
            FROM unnest(%s::text[], %s::text[], %s::text[]) AS k(difficulty, activity_type, event_key)
            LEFT JOIN public.xp_award_policies AS p ON p.activity_type = k.activity_type
            LEFT JOIN public.member_xp_history AS h ON h.member_id = %s AND h.event_key = k.event_key
            """,
            (list(bank.DIFFICULTIES), [bank.policy_key(d) for d in bank.DIFFICULTIES], bank.EVENT_KEYS, member_id),
        )
        rows = {row["difficulty"]: row for row in cursor.fetchall()}
    return {"difficulties": [
        {"difficulty": d, "xp": rows[d]["xp_amount"], "cleared": rows[d]["cleared"]} for d in bank.DIFFICULTIES
    ]}


def award_clear(cursor, member_id: int, difficulty: str) -> dict:
    """Award a server-validated clear inside the caller's transaction."""
    try:
        xp = read_xp_amount(cursor, bank.policy_key(difficulty))
    except HTTPException:
        xp = 0
    if xp <= 0:
        # 정책 행이 없거나 0 이하면(082 미적용·롤백) 클리어는 인정하고 XP만 미지원으로 알린다.
        return {"difficulty": difficulty, "status": "UNAVAILABLE", "earned_xp": 0, "total_xp": None, "level": None}
    result = award_once(cursor, member_id, activity_type=bank.policy_key(difficulty),
                        source_type=bank.SOURCE_TYPE, event_key=bank.event_key(difficulty), xp=xp)
    return {"difficulty": difficulty, "status": "AWARDED" if result["awarded"] else "ALREADY",
            "earned_xp": result["earned_xp"], "total_xp": result["total_xp"], "level": result["level"]}


def clear(member_id: int, difficulty: str, answers: list[tuple[str, str]]) -> dict:
    try:
        bank.grade(difficulty, answers)
    except bank.GradeError as exc:
        raise HTTPException(422, str(exc)) from exc
    with db_cursor(commit=True) as cursor:
        return award_clear(cursor, member_id, difficulty)
