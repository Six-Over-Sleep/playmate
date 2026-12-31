"""Typing XP (#306): lifetime first problem clear, a separate KST daily cap.

Pasted input is a client declaration, not proof of manual typing. The server verifies
the example and never trusts client accuracy, time, reward or member identifiers.
"""
import logging

import psycopg2.errors as pg_errors
from fastapi import HTTPException

from app.core.db_connect import db_cursor
from app.core import typing_bank as bank
from app.services.xp_service import calculate_level, read_xp_amount, read_xp_limit

logger = logging.getLogger(__name__)
AWARD_TYPES = tuple(f"TYPING_{d}" for d in bank.DIFFICULTIES)
LIMIT_KEY = "TYPING_DAILY_XP"
RECOVERABLE = (HTTPException, pg_errors.UndefinedTable, pg_errors.UndefinedColumn,
               pg_errors.InsufficientPrivilege, pg_errors.CheckViolation,
               pg_errors.NumericValueOutOfRange)


def response(status, *, earned=0, total=None, level=None):
    return {"status": status, "earned_xp": earned, "total_xp": total, "level": level}


def _award(cursor, member_id, problem_id, difficulty):
    cursor.execute("INSERT INTO public.member_levels (member_id) VALUES (%s) ON CONFLICT (member_id) DO NOTHING", (member_id,))
    # Same member lock as other activities: serialize total and cap updates across tabs/requests.
    cursor.execute("SELECT total_xp, level FROM public.member_levels WHERE member_id = %s FOR UPDATE", (member_id,))
    balance = cursor.fetchone()
    total = int(balance["total_xp"])
    key = bank.event_key(problem_id)
    cursor.execute("SELECT 1 FROM public.member_xp_history WHERE member_id = %s AND event_key = %s", (member_id, key))
    if cursor.fetchone() is not None:
        return response("ALREADY", total=total, level=balance["level"])

    amount = read_xp_amount(cursor, f"TYPING_{difficulty}")
    limit = read_xp_limit(cursor, LIMIT_KEY)
    if amount <= 0 or limit <= 0:
        raise HTTPException(503, "타자게임 XP 정책을 사용할 수 없습니다.")
    # Sample DB time after the balance lock; a request may have waited across midnight.
    cursor.execute("SELECT (clock_timestamp() AT TIME ZONE 'Asia/Seoul')::date AS today")
    today = cursor.fetchone()["today"]
    cursor.execute("""SELECT COALESCE(SUM(xp_change), 0) AS earned
        FROM public.member_xp_history
        WHERE member_id = %s AND activity_date = %s AND activity_type = ANY(%s)""",
        (member_id, today, list(AWARD_TYPES)))
    xp = max(0, min(amount, limit - int(cursor.fetchone()["earned"])))
    if xp == 0:
        return response("DAILY_LIMIT", total=total, level=balance["level"])
    cursor.execute("""INSERT INTO public.member_xp_history
        (member_id, activity_type, source_type, event_key, xp_change, activity_date)
        VALUES (%s, %s, 'TYPING', %s, %s, %s)
        ON CONFLICT (member_id, event_key) DO NOTHING RETURNING history_id""",
        (member_id, f"TYPING_{difficulty}", key, xp, today))
    if cursor.fetchone() is None:
        return response("ALREADY", total=total, level=balance["level"])
    level = calculate_level(cursor, total + xp)
    cursor.execute("""UPDATE public.member_levels SET total_xp = %s, level = %s,
        updated_at = CURRENT_TIMESTAMP WHERE member_id = %s""", (total + xp, level, member_id))
    return response("AWARDED", earned=xp, total=total + xp, level=level)


def award_completion(cursor, member_id, problem_id, difficulty):
    """Award a server-validated completion inside the caller's transaction."""
    cursor.execute("SAVEPOINT typing_xp")
    try:
        result = _award(cursor, member_id, problem_id, difficulty)
    except RECOVERABLE as exc:
        cursor.execute("ROLLBACK TO SAVEPOINT typing_xp")
        logger.warning("Typing XP unavailable (%s)", type(exc).__name__)
        result = response("UNAVAILABLE")
    cursor.execute("RELEASE SAVEPOINT typing_xp")
    return result


def complete(member_id, *, problem_id, version, difficulty, code, pasted):
    bank.validate_submission(problem_id, version, difficulty, code)
    if pasted:
        return response("PASTED")
    with db_cursor(commit=True) as cursor:
        return award_completion(cursor, member_id, problem_id, difficulty)


def progress(member_id):
    """One statement gives a coherent snapshot of reward policy and earned problems."""
    try:
        with db_cursor(read_only=True) as cursor:
            cursor.execute("""SELECT
                (SELECT json_object_agg(activity_type, xp_amount) FROM public.xp_award_policies
                    WHERE activity_type = ANY(%s)) AS policies,
                (SELECT limit_value FROM public.xp_limit_policies WHERE limit_key = %s) AS daily_limit,
                (SELECT COALESCE(SUM(xp_change), 0) FROM public.member_xp_history
                    WHERE member_id = %s AND activity_type = ANY(%s)
                    AND activity_date = (clock_timestamp() AT TIME ZONE 'Asia/Seoul')::date) AS today_xp,
                (SELECT COALESCE(array_agg(event_key), ARRAY[]::varchar[]) FROM public.member_xp_history
                    WHERE member_id = %s AND event_key = ANY(%s)) AS cleared""",
                (list(AWARD_TYPES), LIMIT_KEY, member_id, list(AWARD_TYPES), member_id,
                 [bank.event_key(pid) for pid in bank.PROBLEMS]))
            row = cursor.fetchone()
    except RECOVERABLE as exc:
        logger.warning("Typing XP progress unavailable (%s)", type(exc).__name__)
        row = {"policies": {}, "daily_limit": None, "today_xp": 0, "cleared": []}
    policies = row["policies"] or {}
    available = bool(row["daily_limit"] and row["daily_limit"] > 0
                     and all(policies.get(key, 0) > 0 for key in AWARD_TYPES))
    return {"available": available, "daily_limit": row["daily_limit"], "today_xp": row["today_xp"],
            "remaining_xp": max(0, (row["daily_limit"] or 0) - row["today_xp"]),
            "rewards": {d: policies.get(f"TYPING_{d}") for d in bank.DIFFICULTIES},
            "cleared_problem_ids": [pid for pid in bank.PROBLEMS if bank.event_key(pid) in row["cleared"]]}
