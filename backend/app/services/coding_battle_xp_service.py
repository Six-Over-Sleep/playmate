"""Coding Battle XP service - Issue #301."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import psycopg2.errors as pg_errors
from fastapi import HTTPException

from app.services.xp_service import (
    calculate_level,
    read_xp_amount,
    read_xp_limit,
)

logger = logging.getLogger(__name__)

KST = ZoneInfo("Asia/Seoul")
SOURCE_TYPE = "CODING_BATTLE"
DAILY_LIMIT_KEY = "CODING_BATTLE_DAILY_XP"
SAVEPOINT = "coding_battle_xp"

DIFFICULTIES = {
    1: "CODING_BATTLE_EASY",
    3: "CODING_BATTLE_NORMAL",
    5: "CODING_BATTLE_HARD",
}

RECOVERABLE_ERRORS = (
    HTTPException,
    pg_errors.UndefinedTable,
    pg_errors.UndefinedColumn,
    pg_errors.InsufficientPrivilege,
    pg_errors.CheckViolation,
    pg_errors.NumericValueOutOfRange,
)


@dataclass(frozen=True)
class XpResult:
    status: str
    amount: int
    level: int | None = None


def event_key(match_id: int) -> str:
    if type(match_id) is not int or match_id <= 0:
        raise ValueError("Invalid match ID")

    return f"CODING_BATTLE:MATCH:{match_id}"


def activity_date(at: datetime):
    if not isinstance(at, datetime) or at.utcoffset() is None:
        raise ValueError("Timezone-aware timestamp required")

    return at.astimezone(KST).date()


def capped_award(
    amount: int,
    daily_limit: int,
    earned_today: int,
) -> int:
    return max(0, min(amount, daily_limit - earned_today))


def _award(
    cursor,
    *,
    member_id: int,
    match_id: int,
    difficulty: int,
    at: datetime,
) -> XpResult:

    if type(member_id) is not int or member_id <= 0:
        raise ValueError("Invalid member ID")

    if type(difficulty) is not int or difficulty not in DIFFICULTIES:
        raise ValueError("Invalid difficulty")

    activity_type = DIFFICULTIES[difficulty]
    key = event_key(match_id)
    today = activity_date(at)

    amount = read_xp_amount(cursor, activity_type)
    daily_limit = read_xp_limit(cursor, DAILY_LIMIT_KEY)

    # Serialize XP updates for the same member.
    cursor.execute(
        """
        INSERT INTO public.member_levels (member_id)
        VALUES (%s)
        ON CONFLICT (member_id) DO NOTHING
        """,
        (member_id,),
    )

    cursor.execute(
        """
        SELECT total_xp
        FROM public.member_levels
        WHERE member_id = %s
        FOR UPDATE
        """,
        (member_id,),
    )

    total_xp = int(cursor.fetchone()["total_xp"])

    # Prevent duplicate rewards for the same match.
    cursor.execute(
        """
        SELECT 1
        FROM public.member_xp_history
        WHERE member_id = %s
          AND event_key = %s
        """,
        (member_id, key),
    )

    if cursor.fetchone() is not None:
        return XpResult("ALREADY", 0)

    # Calculate XP earned from Coding Battle today.
    cursor.execute(
        """
        SELECT COALESCE(SUM(xp_change), 0) AS earned
        FROM public.member_xp_history
        WHERE member_id = %s
          AND activity_date = %s
          AND activity_type = ANY(%s)
        """,
        (member_id, today, list(DIFFICULTIES.values())),
    )

    earned_today = int(cursor.fetchone()["earned"])
    xp = capped_award(amount, daily_limit, earned_today)

    if xp <= 0:
        return XpResult("DAILY_LIMIT", 0)

    cursor.execute(
        """
        INSERT INTO public.member_xp_history (
            member_id,
            activity_type,
            source_type,
            source_id,
            event_key,
            xp_change,
            activity_date
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (member_id, event_key) DO NOTHING
        RETURNING history_id
        """,
        (
            member_id,
            activity_type,
            SOURCE_TYPE,
            match_id,
            key,
            xp,
            today,
        ),
    )

    if cursor.fetchone() is None:
        return XpResult("ALREADY", 0)

    new_total = total_xp + xp
    level = calculate_level(cursor, new_total)

    cursor.execute(
        """
        UPDATE public.member_levels
        SET total_xp = %s,
            level = %s,
            updated_at = CURRENT_TIMESTAMP
        WHERE member_id = %s
        """,
        (new_total, level, member_id),
    )

    return XpResult("AWARDED", xp, level)


def award(
    cursor,
    *,
    member_id: int,
    match_id: int,
    difficulty: int,
    at: datetime,
) -> XpResult:
    """Award XP inside the caller's transaction."""

    # Production XP requires explicit opt-in.
    app_env = os.getenv("APP_ENV", "production").lower()

    xp_enabled = (
        app_env in {"development", "test"}
        or (
            app_env == "production"
            and os.getenv("PLAYMATE_BATTLE_XP_ENABLED") == "1"
        )
    )

    if not xp_enabled:
        return XpResult("DISABLED", 0)

    cursor.execute(f"SAVEPOINT {SAVEPOINT}")

    try:
        result = _award(
            cursor,
            member_id=member_id,
            match_id=match_id,
            difficulty=difficulty,
            at=at,
        )

    except RECOVERABLE_ERRORS as exc:
        cursor.execute(f"ROLLBACK TO SAVEPOINT {SAVEPOINT}")
        cursor.execute(f"RELEASE SAVEPOINT {SAVEPOINT}")

        logger.warning(
            "Coding Battle XP unavailable: match_id=%s error=%s",
            match_id,
            type(exc).__name__,
        )

        return XpResult("UNAVAILABLE", 0)

    cursor.execute(f"RELEASE SAVEPOINT {SAVEPOINT}")

    return result


ACTIVITY_LABELS = {
    "CODING_BATTLE_EASY": "코딩 배틀 하 난이도 승리",
    "CODING_BATTLE_NORMAL": "코딩 배틀 중 난이도 승리",
    "CODING_BATTLE_HARD": "코딩 배틀 상 난이도 승리",
}


def with_activity_labels(rows):
    """Add Coding Battle labels without replacing existing labels."""
    for row in rows:
        if not row.get("activity_label"):
            label = ACTIVITY_LABELS.get(row.get("activity_type"))

            if label is not None:
                row["activity_label"] = label

    return rows


def add_skill_xp(cursor, member_id: int, rows: list[dict]) -> list[dict]:
    """Include earned Coding Battle XP in Python skill progress."""
    targets = [
        row for row in rows
        if row["category_code"].upper() == "PYTHON"
    ]

    if not targets:
        return rows

    cursor.execute(
        """
        SELECT COALESCE(SUM(xp_change), 0) AS xp
        FROM public.member_xp_history
        WHERE member_id = %s
          AND source_type = %s
          AND activity_type = ANY(%s)
        """,
        (
            member_id,
            SOURCE_TYPE,
            list(DIFFICULTIES.values()),
        ),
    )

    earned = int(cursor.fetchone()["xp"])

    for row in targets:
        row["total_xp"] += earned

    return rows
