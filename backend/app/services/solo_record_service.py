"""Atomic personal records and existing XP awards for typing and maze.

The new endpoints are opt-in until migration 087 and the client rollout are tested.
Both legacy endpoints remain unchanged for older clients.
"""
from __future__ import annotations

import os
from uuid import UUID

from app.core import solo_record_rules as rules
from app.repositories import solo_record_repository as repo


def require_enabled() -> None:
    if os.getenv("PLAYMATE_SOLO_RECORDS_ENABLED") != "1":
        raise repo.SoloRecordError("SOLO_RECORDS_DISABLED", 503)


def _require_migration(cursor) -> None:
    cursor.execute("""
        SELECT count(*) = 2 AS ready
        FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
        WHERE i.indrelid = 'public.game_matches'::regclass
          AND c.relname IN ('uq_gamezone_solo_start_request_087', 'uq_gamezone_solo_running_087')
          AND i.indisvalid AND i.indisunique
    """)
    if not cursor.fetchone()["ready"]:
        raise repo.SoloRecordError("SOLO_MIGRATION_REQUIRED", 503)


def _start_tx(cursor, *, slug: str, member_id: int, request_id: UUID,
              difficulty: str, selection_key: str, challenge: dict) -> dict:
    _require_migration(cursor)
    run = repo.start(cursor, slug=slug, member_id=member_id, request_id=request_id,
                     difficulty=difficulty, selection_key=selection_key, challenge=challenge)
    if not run["created"] and run["status"] == "RUNNING":
        locked = repo.lock_run(cursor, slug=slug, member_id=member_id, match_id=run["match_id"])
        if repo.expire_if_due(cursor, run=locked, member_id=member_id):
            run["status"] = "EXPIRED"
    stored = run["rules_snapshot"]
    # Do not expose bank hashes, raw snapshots, or other internal data.
    public = {k: v for k, v in stored["challenge"].items() if k != "bank_hash"}
    return {"match_id": str(run["match_id"]), "created": run["created"], "status": run["status"],
            "difficulty": stored["difficulty"], "challenge": public,
            "started_at": run["started_at"], "deadline_at": run["deadline_at"]}


def start_typing(member_id: int, request_id: UUID, difficulty: str, problem_id: str, version: int) -> dict:
    require_enabled()
    from app.core import typing_bank
    from app.core.db_connect import db_cursor

    challenge = rules.typing_challenge(typing_bank.PROBLEMS.get(problem_id), difficulty, version)
    with db_cursor(commit=True) as cursor:
        return _start_tx(cursor, slug="typing-race", member_id=member_id, request_id=request_id,
                         difficulty=difficulty, selection_key=f"{problem_id}:{version}", challenge=challenge)


def start_maze(member_id: int, request_id: UUID, difficulty: str) -> dict:
    require_enabled()
    from app.core import maze_bank
    from app.core.db_connect import db_cursor

    bank = maze_bank.BANK
    challenge = rules.maze_challenge(bank["levels"].get(difficulty), bank["version"], bank["hearts"])
    with db_cursor(commit=True) as cursor:
        return _start_tx(cursor, slug="maze", member_id=member_id, request_id=request_id,
                         difficulty=difficulty, selection_key=difficulty, challenge=challenge)


def _finish_tx(cursor, *, slug: str, member_id: int, match_id: int, request_id: UUID,
               payload: dict, judge, award) -> dict:
    request_hash = rules.fingerprint(payload)
    run = repo.lock_run(cursor, slug=slug, member_id=member_id, match_id=match_id)
    replay = repo.finish_replay(cursor, run=run, member_id=member_id, request_id=request_id,
                                request_hash=request_hash)
    if replay is not None:
        return replay
    if repo.expire_if_due(cursor, run=run, member_id=member_id):
        return {"status": "EXPIRED", "match_id": str(match_id)}
    result, details = judge(run["rules_snapshot"])
    # Neither a loss nor pasted practice can consume a first-clear reward.
    if details["practice"]:
        reward = {"status": "PASTED", "earned_xp": 0}
    elif result.outcome == "SUCCESS":
        reward = award(cursor, run["rules_snapshot"])
    else:
        reward = {"status": "INELIGIBLE", "earned_xp": 0}
    details = details | {"reward_status": reward["status"]}
    return repo.finalize(cursor, run=run, member_id=member_id, request_id=request_id,
                         result=result, xp_awarded=reward["earned_xp"], details=details,
                         request_hash=request_hash)


def finish_typing(member_id: int, match_id: int, request_id: UUID, code: str, pasted: bool) -> dict:
    require_enabled()
    from app.core import typing_bank
    from app.core.db_connect import db_cursor
    from app.services import typing_service

    def judge(snapshot):
        challenge = snapshot["challenge"]
        return rules.grade_typing(challenge, snapshot["difficulty"],
                                  typing_bank.PROBLEMS.get(challenge["problem_id"]), code, pasted)

    def award(cursor, snapshot):
        return typing_service.award_completion(cursor, member_id, snapshot["challenge"]["problem_id"],
                                               snapshot["difficulty"])

    with db_cursor(commit=True) as cursor:
        return _finish_tx(cursor, slug="typing-race", member_id=member_id, match_id=match_id,
                          request_id=request_id, payload={"code": code, "pasted": pasted}, judge=judge, award=award)


def finish_maze(member_id: int, match_id: int, request_id: UUID, events: list[tuple[str, str]]) -> dict:
    require_enabled()
    from app.core import maze_bank
    from app.core.db_connect import db_cursor
    from app.services import maze_service

    bank = maze_bank.BANK

    def judge(snapshot):
        return rules.grade_maze(snapshot["challenge"], bank["levels"].get(snapshot["difficulty"]),
                                bank["version"], bank["hearts"], events)

    def award(cursor, snapshot):
        return maze_service.award_clear(cursor, member_id, snapshot["difficulty"])

    with db_cursor(commit=True) as cursor:
        return _finish_tx(cursor, slug="maze", member_id=member_id, match_id=match_id,
                          request_id=request_id, payload={"events": events}, judge=judge, award=award)


def cancel(slug: str, member_id: int, match_id: int) -> dict:
    require_enabled()
    from app.core.db_connect import db_cursor

    with db_cursor(commit=True) as cursor:
        run = repo.lock_run(cursor, slug=slug, member_id=member_id, match_id=match_id)
        status = run["status"]
        if status == "RUNNING":
            if repo.expire_if_due(cursor, run=run, member_id=member_id):
                status = "EXPIRED"
            else:
                cursor.execute("""UPDATE public.game_matches SET status='CANCELLED', finished_at=%s
                                  WHERE match_id=%s AND status='RUNNING'""", (run["db_now"], match_id))
                cursor.execute("""UPDATE public.game_match_players SET player_status='LEFT'
                                  WHERE match_id=%s AND member_id=%s""", (match_id, member_id))
                status = "CANCELLED"
        return {"status": status, "match_id": str(match_id)}
