"""IT Battle #303: daily first victory XP, using the existing overall XP ledger.

The caller has finalized the match and holds its run row lock in the same
transaction. No independent commit. An eligible win uses the DB finish timestamp.
"""
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo
import logging
import os

from fastapi import HTTPException
from app.it_battle import ranking

logger = logging.getLogger(__name__)
SOURCE_TYPE = "IT_BATTLE"
ACTIVITIES = {
    "easy": "IT_BATTLE_EASY", "medium": "IT_BATTLE_NORMAL", "hard": "IT_BATTLE_HARD",
}
LIMIT_KEY = "IT_BATTLE_DAILY_XP"
SAVEPOINT = "it_battle_xp"
# Same recoverable SQLSTATEs as the existing Code Shuffle implementation.
RECOVERABLE_SQLSTATES = {"42P01", "42703", "42501", "23514", "22003"}


class PolicyUnavailable(Exception):
    pass


@dataclass(frozen=True)
class XPResult:
    status: str
    amount: int = 0
    reason: str | None = None
    level: int | None = None

    def as_dict(self):
        return {"status": self.status, "amount": self.amount,
                "reason": self.reason, "level": self.level}


def production_enabled():
    # DRAFT plays and development/test environments must not change member XP.
    return os.getenv("APP_ENV", "production").strip().lower() == "production"


def activity_date(at: datetime):
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("DB finish timestamp must include timezone")
    return at.astimezone(ZoneInfo("Asia/Seoul")).date()


def event_key(mode, day):
    return f"{SOURCE_TYPE}:DAILY:{ACTIVITIES[mode]}:{day.isoformat()}"


def mark_start(state):
    return {**state, "xp_candidate": ranking.current_scope(state) == "official" and production_enabled()}


def ineligible_reason(run):
    state = run["state"]
    if run["status"] != "VICTORY" or state.get("result") != "VICTORY" or state.get("cleared") != 5:
        return "NOT_VICTORY"
    if ranking.current_scope(state) != "official":
        return "PRACTICE"
    if state.get("xp_candidate") is not True or not production_enabled():
        return "NOT_OFFICIAL_XP_RUN"
    return None


# Lazy imports keep the policy unit-testable without a DB driver and preserve
# the team's shared XP helper as the single source of policy/level calculation.
def _read_amount(cur, key):
    from app.services.xp_service import read_xp_amount
    return read_xp_amount(cur, key)


def _read_limit(cur, key):
    from app.services.xp_service import read_xp_limit
    return read_xp_limit(cur, key)


def _calculate_level(cur, total):
    from app.services.xp_service import calculate_level
    return calculate_level(cur, total)


def read_policy(cur):
    amounts = {mode: int(_read_amount(cur, key)) for mode, key in ACTIVITIES.items()}
    limit = int(_read_limit(cur, LIMIT_KEY))
    if limit <= 0 or any(amount <= 0 for amount in amounts.values()):
        raise PolicyUnavailable("XP policy values must be positive")
    return {"awards": amounts, "daily_limit": limit}


def recoverable(exc):
    return (isinstance(exc, PolicyUnavailable) or
            (isinstance(exc, HTTPException) and exc.status_code == 503) or
            getattr(exc, "pgcode", None) in RECOVERABLE_SQLSTATES)


def policy_or_none(cur):
    """For read-only config/leaderboard queries (db_cursor autocommit)."""
    try:
        return read_policy(cur)
    except Exception as exc:
        if not recoverable(exc):
            raise
        logger.warning("IT Battle XP policy unavailable: %s", type(exc).__name__)
        return None


def _award(cur, run, at):
    member_id, match_id = run["member_id"], run["match_id"]
    mode = run["state"]["mode"]
    policy = read_policy(cur)
    amount = policy["awards"][mode]
    day = activity_date(at)
    key = event_key(mode, day)

    # One common member-level row lock serializes all XP writes using this
    # project convention; ledger UNIQUE is the final deduplication guard.
    cur.execute("INSERT INTO public.member_levels (member_id) VALUES (%s) ON CONFLICT (member_id) DO NOTHING", (member_id,))
    cur.execute("SELECT total_xp FROM public.member_levels WHERE member_id=%s FOR UPDATE", (member_id,))
    total = int(cur.fetchone()["total_xp"])
    cur.execute("SELECT 1 FROM public.member_xp_history WHERE member_id=%s AND event_key=%s", (member_id, key))
    if cur.fetchone() is not None:
        return XPResult("ALREADY", reason="DAILY_DIFFICULTY_ALREADY")

    cur.execute("""SELECT COALESCE(SUM(xp_change),0) AS earned
        FROM public.member_xp_history
        WHERE member_id=%s AND activity_date=%s AND activity_type=ANY(%s)
          AND xp_change>0""", (member_id, day, list(ACTIVITIES.values())))
    earned = int(cur.fetchone()["earned"])
    # A fixed first-clear reward is all-or-nothing; never exceed the policy cap.
    if earned + amount > policy["daily_limit"]:
        return XPResult("DAILY_LIMIT", reason="DAILY_CAP")

    cur.execute("""INSERT INTO public.member_xp_history
        (member_id,activity_type,source_type,source_id,event_key,xp_change,activity_date)
        VALUES (%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (member_id,event_key) DO NOTHING RETURNING history_id""",
        (member_id, ACTIVITIES[mode], SOURCE_TYPE, match_id, key, amount, day))
    if cur.fetchone() is None:
        return XPResult("ALREADY", reason="DAILY_DIFFICULTY_ALREADY")
    new_total = total + amount
    level = _calculate_level(cur, new_total)
    cur.execute("""UPDATE public.member_levels
        SET total_xp=%s,level=%s,updated_at=CURRENT_TIMESTAMP WHERE member_id=%s""",
        (new_total, level, member_id))
    if cur.rowcount != 1:
        raise RuntimeError("IT Battle member level update failed")
    return XPResult("AWARDED", amount, level=level)


def finalize(cur, run, at):
    reason = ineligible_reason(run)
    if reason:
        return XPResult("INELIGIBLE", reason=reason)
    cur.execute(f"SAVEPOINT {SAVEPOINT}")
    try:
        result = _award(cur, run, at)
    except Exception as exc:
        if not recoverable(exc):
            # Connection/timeout/deadlock/unknown errors roll back the outer
            # transaction, allowing the exact same submission UUID to retry.
            raise
        cur.execute(f"ROLLBACK TO SAVEPOINT {SAVEPOINT}")
        cur.execute(f"RELEASE SAVEPOINT {SAVEPOINT}")
        logger.warning("IT Battle XP unavailable match_id=%s: %s", run["match_id"], type(exc).__name__)
        return XPResult("UNAVAILABLE", reason="XP_POLICY_OR_STORAGE_UNAVAILABLE")
    cur.execute(f"RELEASE SAVEPOINT {SAVEPOINT}")
    return result


def public_result(run):
    state = run["state"]
    outcome = state.get("xp_outcome")
    if isinstance(outcome, dict):
        # Allowlist; never expose ledger keys or other private state.
        return {"status": outcome["status"], "amount": outcome["amount"],
                "reason": outcome.get("reason"), "level": outcome.get("level")}
    if run["status"] == "RUNNING":
        return XPResult("PENDING" if state.get("xp_candidate") is True else "INELIGIBLE").as_dict()
    return XPResult("NOT_RECORDED", reason="BEFORE_XP_RELEASE").as_dict()
