"""Code Shuffle 테스트 전용 장애 주입 데이터(테스트 수집 대상 아님).

실제 학습용 문제(backend/app/python_block/problems)와 분리하기 위해 테스트 안에서만 만들고
pytest tmp_path 폴더에 기록한다. 운영 문제 은행에는 포함되지 않는다.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

FOLDERS = {"EASY": "easy", "NORMAL": "normal", "HARD": "hard"}


def make_problem(pid: str = "pb-9001", **overrides: Any) -> dict[str, Any]:
    """정적 검증을 통과하는 EASY 문제 원본. overrides로 필드를 바꿔 오류를 주입한다."""
    raw: dict[str, Any] = {
        "id": pid,
        "version": 1,
        "difficulty": "EASY",
        "topic": "variables",
        "title": f"테스트 문제 {pid}",
        "description": "테스트용 설명입니다.",
        "blocks": [
            {"key": "a", "indent": 0, "code": f"value = {int(pid[3:])}"},
            {"key": "b", "indent": 0, "code": "value += 1"},
            {"key": "c", "indent": 0, "code": "print(value)"},
        ],
        "answers": [["a", "b", "c"]],
        "solution": f"value = {int(pid[3:])}\nvalue += 1\nprint(value)",
        "expected_output": str(int(pid[3:]) + 1),
        "explanation": "테스트용 해설입니다.",
        "status": "active",
    }
    raw.update(copy.deepcopy(overrides))
    return raw


def hard_problem(pid: str = "pb-9101", count: int = 10) -> dict[str, Any]:
    """블록 수를 지정할 수 있는 HARD 문제(각 줄이 서로 다른 출력)."""
    blocks = [{"key": f"k{i}", "indent": 0, "code": f"print({i})"} for i in range(count)]
    return make_problem(
        pid,
        difficulty="HARD",
        topic="loops",
        blocks=blocks,
        answers=[[b["key"] for b in blocks]],
        solution="\n".join(b["code"] for b in blocks),
        expected_output="\n".join(str(i) for i in range(count)),
    )


def write_bank(root: Path, files: dict[str, list[dict[str, Any]]] | None = None, *,
               raw_files: dict[str, str] | None = None) -> Path:
    """files: {"easy/x.json": [문제, ...]} / raw_files: {"easy/bad.json": "그대로 쓸 텍스트"}"""
    for name, problems in (files or {}).items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schema_version": 1, "problems": problems}, ensure_ascii=False),
                        encoding="utf-8")
    for name, text in (raw_files or {}).items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root
