"""Pure server-side judgments for solo-v1. Never execute user code."""
from __future__ import annotations

import hashlib
import json
import secrets
from decimal import Decimal

from app.repositories.solo_record_repository import JudgedResult, SoloRecordError


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def typing_challenge(problem: dict | None, difficulty: str, version: int) -> dict:
    if problem is None or problem["difficulty"] != difficulty:
        raise SoloRecordError("TYPING_PROBLEM_INVALID", 422)
    if problem["version"] != version:
        raise SoloRecordError("BANK_CHANGED", 409)
    return {"problem_id": problem["id"], "version": version,
            "bank_hash": fingerprint(problem["code"])}


def grade_typing(challenge: dict, difficulty: str, problem: dict | None, code: str,
                 pasted: bool) -> tuple[JudgedResult, dict]:
    if (problem is None or problem["difficulty"] != difficulty
            or problem["id"] != challenge["problem_id"]
            or problem["version"] != challenge["version"]
            or fingerprint(problem["code"]) != challenge["bank_hash"]):
        raise SoloRecordError("BANK_CHANGED", 409)
    success = code == problem["code"]
    # Failed-round alignment is displayed by the existing UI, not trusted for DB stats.
    return (JudgedResult("SUCCESS" if success else "FAILURE", Decimal(100) if success else None),
            {"practice": pasted, "correct_chars": len(problem["code"]) if success else None})


def maze_challenge(level: dict | None, version, hearts: int) -> dict:
    if level is None:
        raise SoloRecordError("MAZE_DIFFICULTY_INVALID", 422)
    chosen = []
    for _, steps in level["segments"]:
        pool = [p["id"] for p in level["problems"] if p["steps"] == steps and p["id"] not in chosen]
        if not pool:
            raise SoloRecordError("MAZE_BANK_INVALID", 503)
        chosen.append(secrets.choice(pool))
    return {"problem_ids": chosen, "version": version, "hearts": hearts,
            "bank_hash": fingerprint(level)}


def grade_maze(challenge: dict, level: dict | None, version, hearts: int,
               events: list[tuple[str, str]]) -> tuple[JudgedResult, dict]:
    if (level is None or version != challenge["version"] or hearts != challenge["hearts"]
            or fingerprint(level) != challenge["bank_hash"]):
        raise SoloRecordError("BANK_CHANGED", 409)
    ids = challenge["problem_ids"]
    problems = {p["id"]: p for p in level["problems"]}
    if (len(ids) != len(level["segments"]) or len(set(ids)) != len(ids)
            or any(pid not in problems or problems[pid]["steps"] != segment[1]
                   for pid, segment in zip(ids, level["segments"]))):
        raise SoloRecordError("MAZE_BANK_INVALID", 503)
    index = wrong = 0
    # The client sends every heart-consuming or correct attempt, not just final answers.
    for pid, answer in events:
        if index == len(ids) or wrong == hearts or pid != ids[index]:
            raise SoloRecordError("MAZE_SEQUENCE_INVALID", 422)
        problem = problems[pid]
        if answer not in problem["outcomes"]:
            raise SoloRecordError("MAZE_ANSWER_INVALID", 422)
        if answer in problem["accepted"]:
            index += 1
        else:
            wrong += 1
    if index != len(ids) and wrong != hearts:
        raise SoloRecordError("MAZE_NOT_FINISHED", 422)
    success = index == len(ids)
    return (JudgedResult("SUCCESS" if success else "FAILURE"),
            {"practice": False, "wrong_count": wrong, "cleared_segments": index})
