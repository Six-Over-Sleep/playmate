"""미로찾기 XP(이슈 #292): 난이도 최초 클리어 1회만, 기존 XP 원장(member_xp_history)과 레벨 정책을 재사용한다.

- 지급량: xp_award_policies 의 MAZE_<난이도> (082). 읽기는 호출자(maze_service)가 한다.
- 중복 방지: member_xp_history UNIQUE(member_id, event_key), event_key = MAZE:<난이도>
- 공통 XP 파일(xp_service)은 바꾸지 않고 calculate_level 만 가져다 쓴다(LINUX QUEST 전용 XP 파일과 같은 구조).
- 스킬 레벨: 마이페이지 스킬 API가 학습실 퀴즈 XP 결과에 add_skill_xp 로 미로찾기 XP를 더한다(학습실 파일은 바꾸지 않음).
"""
from datetime import datetime
from zoneinfo import ZoneInfo

from app.core.maze_bank import EVENT_KEYS, SKILL_CATEGORY
from app.services.xp_service import calculate_level


def award_once(cursor, member_id: int, *, activity_type: str, source_type: str, event_key: str, xp: int) -> dict:
    """event_key 당 한 번만 XP를 지급하고 종합 레벨을 갱신한다(호출자 트랜잭션 안에서 실행).

    회원 레벨 행을 잠가 동시 지급을 직렬화하고, member_xp_history UNIQUE(member_id, event_key)로 중복을 막는다.
    이미 지급된 event_key면 awarded=False와 현재 XP·레벨을 돌려준다.
    """
    if xp <= 0:
        raise ValueError("지급 XP는 양수여야 합니다.")
    cursor.execute(
        "INSERT INTO member_levels (member_id) VALUES (%s) ON CONFLICT (member_id) DO NOTHING",
        (member_id,),
    )
    cursor.execute(
        "SELECT total_xp, level FROM member_levels WHERE member_id = %s FOR UPDATE",
        (member_id,),
    )
    row = cursor.fetchone()
    total_xp, level = (row["total_xp"], row["level"]) if isinstance(row, dict) else row
    cursor.execute(
        """
        INSERT INTO member_xp_history
            (member_id, activity_type, source_type, event_key, xp_change, activity_date)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (member_id, event_key) DO NOTHING
        RETURNING history_id
        """,
        (member_id, activity_type, source_type, event_key, xp,
         datetime.now(ZoneInfo("Asia/Seoul")).date()),
    )
    if cursor.fetchone() is None:
        return {"awarded": False, "earned_xp": 0, "total_xp": total_xp, "level": level}
    new_xp = total_xp + xp
    new_level = calculate_level(cursor, new_xp)
    cursor.execute(
        "UPDATE member_levels SET total_xp = %s, level = %s, updated_at = CURRENT_TIMESTAMP WHERE member_id = %s",
        (new_xp, new_level, member_id),
    )
    return {"awarded": True, "earned_xp": xp, "total_xp": new_xp, "level": new_level}


def add_skill_xp(cursor, member_id: int, rows: list[dict]) -> list[dict]:
    """스킬별 XP 행(quiz_xp_service.category_xp_progress 결과) 중 미로찾기 스킬(Python) 총 XP에 최초 클리어 XP를 더한다.

    오늘 XP·일일 한도는 학습실 퀴즈 기준이라 건드리지 않는다.
    해당 스킬 행이 없으면 조회하지 않고, 있으면 UNIQUE(member_id, event_key) 인덱스로 난이도 수만큼만 찾는다.
    """
    targets = [row for row in rows if row["category_code"] == SKILL_CATEGORY]
    if targets:
        cursor.execute(
            "SELECT COALESCE(SUM(xp_change), 0) AS xp FROM member_xp_history WHERE member_id = %s AND event_key = ANY(%s)",
            (member_id, EVENT_KEYS),
        )
        xp = cursor.fetchone()["xp"]
        for row in targets:
            row["total_xp"] += xp
    return rows
