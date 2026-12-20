"""Category-capped XP, in the caller's grading transaction."""
from fastapi import HTTPException
from backend.app.services.xp_service import calculate_level, read_xp_amount, read_xp_limit
from backend.app.core.code_runner_bank import EVENT_KEYS as CODE_RUNNER_EVENT_KEYS, SKILL_CATEGORY as CODE_RUNNER_SKILL

AWARD_TYPE = "QUIZ_COMPLETE"
LIMIT_KEY = "QUIZ_CATEGORY_DAILY_XP"


def calculate_award(correct_count: int, per_correct: int, daily_limit: int, already_earned: int) -> int:
    return min(correct_count * per_correct, max(0, daily_limit - already_earned))


def get_quiz_policy(cursor):
    rate = read_xp_amount(cursor, AWARD_TYPE)
    limit = read_xp_limit(cursor, LIMIT_KEY)
    if rate <= 0 or limit <= 0:
        raise HTTPException(503, "학습 XP 지급 정책이 올바르지 않습니다.")
    return rate, limit


def award_quiz_xp(cursor, member_id: int, session_id: int) -> int:
    # Caller locks the session. Balance row serializes all awards for this member.
    cursor.execute("""SELECT category_code, correct_count,
        (submitted_at AT TIME ZONE 'Asia/Seoul')::date AS award_date
        FROM public.quiz_sessions WHERE session_id = %s AND member_id = %s
        AND status = 'completed'""", (session_id, member_id))
    session = cursor.fetchone()
    if session is None:
        raise HTTPException(409, "완료된 학습 회차가 필요합니다.")
    if session['correct_count'] == 0:
        return 0
    rate, limit = get_quiz_policy(cursor)
    day = session['award_date']
    cursor.execute("""INSERT INTO public.member_levels (member_id) VALUES (%s)
        ON CONFLICT (member_id) DO NOTHING""", (member_id,))
    cursor.execute("""SELECT total_xp FROM public.member_levels
        WHERE member_id = %s FOR UPDATE""", (member_id,))
    total = cursor.fetchone()['total_xp']
    # Read after acquiring the lock (READ COMMITTED). Include legacy fixed awards.
    cursor.execute("""SELECT COALESCE(SUM(xp_earned), 0) AS earned
        FROM public.quiz_sessions WHERE member_id = %s AND category_code = %s
        AND status = 'completed' AND xp_earned > 0 AND session_id <> %s
        AND submitted_at >= (%s::date::timestamp AT TIME ZONE 'Asia/Seoul')
        AND submitted_at < ((%s::date + 1)::timestamp AT TIME ZONE 'Asia/Seoul')""",
        (member_id, session['category_code'], session_id, day, day))
    earned = calculate_award(session['correct_count'], rate, limit, cursor.fetchone()['earned'])
    if earned == 0:
        return 0
    event_key = f"{AWARD_TYPE}:SESSION:{session_id}"
    cursor.execute("""INSERT INTO public.member_xp_history
        (member_id, activity_type, event_key, xp_change, activity_date)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT DO NOTHING RETURNING history_id""",
        (member_id, AWARD_TYPE, event_key, earned, day))
    if cursor.fetchone() is None:
        # A new in-progress session cannot already have a committed award.
        # Fail atomically rather than hiding a schema or ledger inconsistency.
        raise HTTPException(409, "학습 XP 지급 기록이 충돌했습니다.")
    new_total = total + earned
    level = calculate_level(cursor, new_total)
    cursor.execute("""UPDATE public.member_levels SET total_xp = %s, level = %s,
        updated_at = CURRENT_TIMESTAMP WHERE member_id = %s""",
        (new_total, level, member_id))
    return earned


def category_xp_progress(cursor, member_id: int):
    """Canonical quiz skill XP = actual earned quiz-session XP, not a second ledger.

    CODE RUNNER 최초 클리어 XP(#292)는 같은 쿼리에서 해당 스킬 총 XP에만 더한다(오늘 XP·일일 한도와 무관).
    member_xp_history UNIQUE(member_id, event_key) 인덱스로 찾고, 상관없는 서브쿼리라 한 번만 계산된다.
    """
    rate, limit = get_quiz_policy(cursor)
    cursor.execute("""SELECT c.category_code, c.category_name,
        (COALESCE(SUM(s.xp_earned), 0) + CASE WHEN c.category_code = %s THEN (
            SELECT COALESCE(SUM(h.xp_change), 0) FROM public.member_xp_history h
            WHERE h.member_id = %s AND h.event_key = ANY(%s)) ELSE 0 END)::bigint AS total_xp,
        COALESCE(SUM(s.xp_earned) FILTER (WHERE
            (s.submitted_at AT TIME ZONE 'Asia/Seoul')::date =
            (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul')::date), 0)::bigint AS today_xp
        FROM public.quiz_categories c
        LEFT JOIN public.quiz_sessions s ON s.category_code = c.category_code
            AND s.member_id = %s AND s.status = 'completed' AND s.xp_earned > 0
        WHERE c.is_active = TRUE
        GROUP BY c.category_code, c.category_name, c.display_order
        ORDER BY c.display_order, c.category_code""",
        (CODE_RUNNER_SKILL, member_id, CODE_RUNNER_EVENT_KEYS, member_id))
    return [dict(row, daily_limit=limit, xp_per_correct=rate,
                 daily_remaining_xp=max(0, limit-row['today_xp'])) for row in cursor.fetchall()]
