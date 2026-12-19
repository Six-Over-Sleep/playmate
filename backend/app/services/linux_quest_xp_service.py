"""LINUX QUEST XP: 스테이지 최초 클리어 1회만, 기존 XP 원장(member_xp_history)과 레벨 정책을 재사용한다.

- 지급량: xp_award_policies 의 LINUX_QUEST_EASY / NORMAL / HARD (079)
- 하루 상한: xp_limit_policies 의 LINUX_QUEST_DAILY_XP (079)
- 중복 방지: member_xp_history UNIQUE(member_id, event_key), event_key = LINUX_QUEST:STAGE:<stage_id>
- 정책 행이 없으면 게임은 그대로 진행하고 XP만 '미지원'으로 응답한다(기존 정책 값은 변경하지 않음).
호출자는 같은 트랜잭션 안에서 실행 중인 경기 행을 잠근 상태여야 한다.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from backend.app.services.xp_service import calculate_level, read_xp_amount, read_xp_limit

ACTIVITY_PREFIX = "LINUX_QUEST_"
DAILY_LIMIT_KEY = "LINUX_QUEST_DAILY_XP"


def policy_amount(cursor, difficulty: str) -> int:
    if difficulty == "EASY":
        return read_xp_amount(cursor, "LINUX_QUEST_EASY")
    if difficulty == "NORMAL":
        return read_xp_amount(cursor, "LINUX_QUEST_NORMAL")
    if difficulty == "HARD":
        return read_xp_amount(cursor, "LINUX_QUEST_HARD")
    raise HTTPException(422, "알 수 없는 난이도입니다.")


def capped_award(amount: int, daily_limit: int, earned_today: int) -> int:
    return max(0, min(amount, daily_limit - earned_today))


def award_first_clear(cursor, member_id: int, stage_id: str, difficulty: str) -> dict:
    """반환: {"status": "AWARDED"|"ALREADY"|"DAILY_LIMIT"|"UNAVAILABLE", "xp": int, "level": int|None}"""
    try:
        amount = policy_amount(cursor, difficulty)
        daily_limit = read_xp_limit(cursor, DAILY_LIMIT_KEY)
    except HTTPException:
        return {"status": "UNAVAILABLE", "xp": 0, "level": None}
    event_key = f"LINUX_QUEST:STAGE:{stage_id}"
    today = datetime.now(ZoneInfo("Asia/Seoul")).date()
    cursor.execute(
        """
        INSERT INTO public.member_levels (member_id) VALUES (%s)
        ON CONFLICT (member_id) DO NOTHING
        """,
        (member_id,),
    )
    cursor.execute(
        """
        SELECT total_xp FROM public.member_levels WHERE member_id = %s FOR UPDATE
        """,
        (member_id,),
    )
    total = cursor.fetchone()["total_xp"]
    cursor.execute(
        """
        SELECT 1 FROM public.member_xp_history WHERE member_id = %s AND event_key = %s
        """,
        (member_id, event_key),
    )
    if cursor.fetchone() is not None:
        return {"status": "ALREADY", "xp": 0, "level": None}
    cursor.execute(
        """
        SELECT COALESCE(SUM(xp_change), 0) AS earned
        FROM public.member_xp_history
        WHERE member_id = %s AND activity_date = %s AND activity_type LIKE 'LINUX\\_QUEST\\_%%'
        """,
        (member_id, today),
    )
    xp = capped_award(amount, daily_limit, int(cursor.fetchone()["earned"]))
    if xp <= 0:
        return {"status": "DAILY_LIMIT", "xp": 0, "level": None}
    cursor.execute(
        """
        INSERT INTO public.member_xp_history
            (member_id, activity_type, source_type, event_key, xp_change, activity_date)
        VALUES (%s, %s, 'LINUX_QUEST', %s, %s, %s)
        ON CONFLICT DO NOTHING
        RETURNING history_id
        """,
        (member_id, ACTIVITY_PREFIX + difficulty, event_key, xp, today),
    )
    if cursor.fetchone() is None:
        return {"status": "ALREADY", "xp": 0, "level": None}
    new_total = total + xp
    level = calculate_level(cursor, new_total)
    cursor.execute(
        """
        UPDATE public.member_levels SET total_xp = %s, level = %s, updated_at = CURRENT_TIMESTAMP
        WHERE member_id = %s
        """,
        (new_total, level, member_id),
    )
    return {"status": "AWARDED", "xp": xp, "level": level}
