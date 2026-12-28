"""Shared typing examples. IDs identify lifetime rewards; versions identify content."""
import json
from pathlib import Path

BANK = json.loads((Path(__file__).resolve().parents[3] / "shared" / "typingBank.json").read_text(encoding="utf-8"))
DIFFICULTIES = ("EASY", "NORMAL", "HARD")
PROBLEMS = {}
for level in BANK["levels"]:
    if level["key"] not in DIFFICULTIES:
        raise ValueError("Unknown typing difficulty")
    for item in level["problems"]:
        if item["id"] in PROBLEMS or not item["code"] or type(item["version"]) is not int or item["version"] < 1:
            raise ValueError("Invalid typing problem")
        PROBLEMS[item["id"]] = dict(item, difficulty=level["key"])

MAX_CODE_LENGTH = 4096
if any(len(item["code"]) > MAX_CODE_LENGTH for item in PROBLEMS.values()):
    raise ValueError("Typing example exceeds submission limit")


def event_key(problem_id: str) -> str:
    return f"TYPING:PROBLEM:{problem_id}"


def validate_submission(problem_id: str, version: int, difficulty: str, code: str) -> None:
    from fastapi import HTTPException

    problem = PROBLEMS.get(problem_id)
    if problem is None or problem["difficulty"] != difficulty:
        raise HTTPException(422, "예제와 난이도를 확인해주세요.")
    if problem["version"] != version:
        raise HTTPException(409, "예제가 변경되었습니다. 새로고침 후 다시 도전해주세요.")
    # Exact match, including indentation, whitespace and newlines. Never execute submitted code.
    if problem["code"] != code:
        raise HTTPException(422, "예제를 빠짐없이 정확도 100%로 입력해야 XP를 받을 수 있어요.")
