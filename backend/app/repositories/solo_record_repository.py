"""Internal persistence for typing/maze runs; callers own the transaction.

No API is exposed here. The game service must validate the challenge and judge
submissions on the server before calling finalize. Never pass client scores.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal
from uuid import UUID


SCHEMA = "solo-v1"
SLUGS = frozenset({"typing-race", "maze"})
SESSION_TTL_SECONDS = 1800


class SoloRecordError(Exception):
    def __init__(self, code: str, status: int):
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class JudgedResult:
    outcome: Literal["SUCCESS", "FAILURE"]
    accuracy_pct: Decimal | None = None

    def __post_init__(self):
        if self.outcome not in ("SUCCESS", "FAILURE"):
            raise ValueError("Invalid outcome")
        if self.accuracy_pct is not None and (
            not isinstance(self.accuracy_pct, Decimal)
            or not self.accuracy_pct.is_finite()
            or not Decimal(0) <= self.accuracy_pct <= Decimal(100)
        ):
            raise ValueError("Invalid accuracy")


def _validate_slug(slug: str) -> None:
    if slug not in SLUGS:
        raise SoloRecordError("GAME_NOT_SUPPORTED", 422)


def _request_key(request_id: UUID) -> str:
    if not isinstance(request_id, UUID):
        raise ValueError("Expected a validated UUID")
    return str(request_id)


def start(cursor, *, slug: str, member_id: int, request_id: UUID,
          difficulty: str, selection_key: str, challenge: dict) -> dict:
    """Create/replay a session under a member+game advisory lock.

    Challenge is server-built (only IDs/versions); selection_key represents the
    stable validated request selection, not randomly generated challenge IDs.
    A DRAFT catalog row may be used for internal tests. The future router must
    enforce release readiness before exposing official play.
    """
    _validate_slug(slug)
    key = _request_key(request_id)
    cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                   (f"solo-v1:start:{slug}:{member_id}",))
    cursor.execute("""
        SELECT game_id FROM public.games
        WHERE slug = %s AND status <> 'ARCHIVED' AND 'SOLO' = ANY(supported_modes)
    """, (slug,))
    game = cursor.fetchone()
    if game is None:
        raise SoloRecordError("GAME_NOT_READY", 503)
    game_id = game["game_id"]
    cursor.execute("""
        SELECT match_id, status, started_at, deadline_at, rules_snapshot
        FROM public.game_matches
        WHERE game_id = %s AND host_member_id = %s AND game_mode = 'SOLO'
          AND rules_snapshot->>'record_schema' = 'solo-v1'
          AND rules_snapshot->>'start_request_id' = %s
        FOR UPDATE
    """, (game_id, member_id, key))
    old = cursor.fetchone()
    if old is not None:
        snapshot = old["rules_snapshot"]
        if (snapshot.get("difficulty"), snapshot.get("selection_key")) != (difficulty, selection_key):
            raise SoloRecordError("START_REQUEST_CONFLICT", 409)
        return dict(old) | {"created": False}

    cursor.execute("""
        SELECT cohort_id FROM public.member_enrollments
        WHERE member_id = %s AND enrollment_status IN ('ACTIVE', 'COMPLETED')
        ORDER BY (enrollment_status = 'ACTIVE') DESC, cohort_id DESC LIMIT 1
    """, (member_id,))
    cohort = cursor.fetchone()
    if cohort is None:
        raise SoloRecordError("COHORT_REQUIRED", 403)

    # Replacing a run does not fabricate a loss; stale runs are separately expired.
    cursor.execute("""
        UPDATE public.game_matches
        SET status = CASE WHEN deadline_at <= clock_timestamp() THEN 'EXPIRED' ELSE 'CANCELLED' END,
            finished_at = GREATEST(started_at, clock_timestamp())
        WHERE game_id = %s AND host_member_id = %s AND game_mode = 'SOLO'
          AND status = 'RUNNING' AND rules_snapshot->>'record_schema' = 'solo-v1'
        RETURNING match_id
    """, (game_id, member_id))
    old_ids = [row["match_id"] for row in cursor.fetchall()]
    if old_ids:
        cursor.execute("""
            UPDATE public.game_match_players SET player_status = 'LEFT'
            WHERE match_id = ANY(%s) AND member_id = %s
        """, (old_ids, member_id))

    snapshot = {"record_schema": SCHEMA, "start_request_id": key,
                "difficulty": difficulty, "selection_key": selection_key,
                "challenge": challenge}
    cursor.execute("""
        WITH t AS (SELECT clock_timestamp() AS now)
        INSERT INTO public.game_matches
            (game_id, game_mode, host_member_id, status, max_players,
             started_at, deadline_at, rules_snapshot)
        SELECT %s, 'SOLO', %s, 'RUNNING', 1, t.now,
               t.now + make_interval(secs => %s), %s::jsonb FROM t
        RETURNING match_id, status, started_at, deadline_at, rules_snapshot
    """, (game_id, member_id, SESSION_TTL_SECONDS, json.dumps(snapshot, ensure_ascii=False)))
    run = dict(cursor.fetchone())
    cursor.execute("""
        INSERT INTO public.game_match_players (match_id, member_id, cohort_id, player_status)
        VALUES (%s, %s, %s, 'JOINED')
    """, (run["match_id"], member_id, cohort["cohort_id"]))
    return run | {"created": True}


def lock_run(cursor, *, slug: str, member_id: int, match_id: int) -> dict:
    """Authorize and lock before judgment; sample DB time after the lock."""
    _validate_slug(slug)
    cursor.execute("""
        SELECT m.match_id, m.status, m.started_at, m.deadline_at, m.rules_snapshot
        FROM public.game_matches m
        JOIN public.games g ON g.game_id = m.game_id
        JOIN public.game_match_players p ON p.match_id = m.match_id AND p.member_id = %s
        WHERE m.match_id = %s AND m.host_member_id = %s AND g.slug = %s
          AND m.game_mode = 'SOLO' AND m.rules_snapshot->>'record_schema' = 'solo-v1'
        FOR UPDATE OF m
    """, (member_id, match_id, member_id, slug))
    row = cursor.fetchone()
    if row is None:
        raise SoloRecordError("RUN_NOT_FOUND", 404)
    cursor.execute("SELECT clock_timestamp() AS db_now")
    return dict(row) | {"db_now": cursor.fetchone()["db_now"]}


def finish_replay(cursor, *, run: dict, member_id: int, request_id: UUID,
                  request_hash: str | None = None) -> dict | None:
    """Call after lock_run and before judgment/XP. Replay only the same request."""
    key = _request_key(request_id)
    if run["status"] == "RUNNING":
        return None
    if run["status"] == "EXPIRED":
        return {"status": "EXPIRED", "match_id": str(run["match_id"])}
    if run["status"] != "FINISHED":
        raise SoloRecordError("RUN_NOT_ACTIVE", 409)
    cursor.execute("""
        SELECT a.submission, p.duration_ms, p.accuracy_pct
        FROM public.game_attempts a JOIN public.game_match_players p
          ON p.match_id = a.match_id AND p.member_id = a.member_id
        WHERE a.match_id = %s AND a.member_id = %s AND a.request_id = %s::uuid
          AND a.submission->>'record_schema' = 'solo-v1'
    """, (run["match_id"], member_id, key))
    row = cursor.fetchone()
    if row is None:
        raise SoloRecordError("RUN_ALREADY_FINISHED", 409)
    submission = row["submission"]
    if request_hash is not None and submission.get("request_hash") != request_hash:
        raise SoloRecordError("FINISH_REQUEST_CONFLICT", 409)
    response = {"status": "FINISHED", "match_id": str(run["match_id"]),
                "outcome": submission["outcome"], "duration_ms": row["duration_ms"],
                "accuracy_pct": row["accuracy_pct"], "xp_awarded": submission["xp_awarded"]}
    if "details" in submission:
        response["details"] = submission["details"]
    return response


def expire_if_due(cursor, *, run: dict, member_id: int) -> bool:
    """Call before awarding XP. If true, commit the expiration without an exception."""
    if run["status"] != "RUNNING" or run["db_now"] < run["deadline_at"]:
        return False
    cursor.execute("""
        UPDATE public.game_matches SET status = 'EXPIRED', finished_at = %s
        WHERE match_id = %s AND status = 'RUNNING'
    """, (run["db_now"], run["match_id"]))
    cursor.execute("""
        UPDATE public.game_match_players SET player_status = 'LEFT'
        WHERE match_id = %s AND member_id = %s
    """, (run["match_id"], member_id))
    return True


def finalize(cursor, *, run: dict, member_id: int, request_id: UUID,
             result: JudgedResult, xp_awarded: int = 0,
             details: dict | None = None, request_hash: str | None = None) -> dict:
    """Persist one judged outcome. Same locked transaction as the XP award.

    The caller must first call lock_run, finish_replay and expire_if_due, then
    judge and award XP in that same transaction. No client timing is accepted.
    is_valid=False intentionally excludes these first-stage personal records
    from the legacy official ranking view until a ranking policy is enabled.
    """
    if run["status"] != "RUNNING" or run["db_now"] >= run["deadline_at"]:
        raise SoloRecordError("RUN_NOT_ACTIVE", 409)
    if type(xp_awarded) is not int or xp_awarded < 0 or (result.outcome == "FAILURE" and xp_awarded):
        raise ValueError("Invalid XP award")
    key = _request_key(request_id)
    duration = max(0, int((run["db_now"] - run["started_at"]).total_seconds() * 1000))
    success = result.outcome == "SUCCESS"
    submission = {"record_schema": SCHEMA, "outcome": result.outcome, "xp_awarded": xp_awarded}
    if details is not None:
        submission["details"] = details
    if request_hash is not None:
        submission["request_hash"] = request_hash
    cursor.execute("""
        INSERT INTO public.game_attempts
            (match_id, member_id, attempt_no, request_id, submission, is_correct, elapsed_ms)
        VALUES (%s, %s, 1, %s::uuid, %s::jsonb, %s, %s)
        ON CONFLICT (member_id, request_id) DO NOTHING
    """, (run["match_id"], member_id, key,
          json.dumps(submission, ensure_ascii=False),
          success, duration))
    if cursor.rowcount != 1:
        # Any award in the same transaction is rolled back by the caller.
        raise SoloRecordError("FINISH_REQUEST_CONFLICT", 409)
    cursor.execute("""
        UPDATE public.game_match_players
        SET player_status = 'FINISHED', score = %s, duration_ms = %s, accuracy_pct = %s,
            is_valid = FALSE, finalized_at = %s
        WHERE match_id = %s AND member_id = %s AND finalized_at IS NULL
    """, (int(success), duration, result.accuracy_pct, run["db_now"], run["match_id"], member_id))
    if cursor.rowcount != 1:
        raise SoloRecordError("PLAYER_FINALIZATION_CONFLICT", 409)
    cursor.execute("""
        UPDATE public.game_matches SET status = 'FINISHED', finished_at = %s
        WHERE match_id = %s AND status = 'RUNNING'
    """, (run["db_now"], run["match_id"]))
    if cursor.rowcount != 1:
        raise SoloRecordError("RUN_FINALIZATION_CONFLICT", 409)
    from app.core.game_overview_live import mark_changed
    mark_changed(cursor)
    response = {"status": "FINISHED", "match_id": str(run["match_id"]),
                "outcome": result.outcome, "duration_ms": duration,
                "accuracy_pct": result.accuracy_pct, "xp_awarded": xp_awarded}
    if details is not None:
        response["details"] = details
    return response
