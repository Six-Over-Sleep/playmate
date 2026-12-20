"""미로찾기 문제은행(shared/mazeBank.json) 검증 (이슈 #292).

결과표는 프론트 이동 연출과 서버 채점이 같이 쓰므로, 빌드 스크립트로 다시 실행한 결과와 한 글자도 다르면 안 된다.
"""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BANK = json.loads((ROOT / "shared" / "mazeBank.json").read_text(encoding="utf-8"))
SPEC = importlib.util.spec_from_file_location(
    "build_maze_bank", ROOT / "backend" / "scripts" / "build_maze_bank.py"
)
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)

LEVEL_KEYS = ["BEGINNER", "INTERMEDIATE", "ADVANCED"]


def test_levels_have_30_problems_each():
    assert list(BANK["levels"]) == LEVEL_KEYS
    for key in LEVEL_KEYS:
        assert len(BANK["levels"][key]["problems"]) == 30


def test_every_problem_has_unique_code():
    """칸 수만 바꾼 같은 코드가 중복 출제되지 않도록, 빈칸이 있는 코드 전체가 문제마다 달라야 한다."""
    seen = {}
    for key in LEVEL_KEYS:
        for problem in BANK["levels"][key]["problems"]:
            code = "\n".join(line.strip() for line in problem["lines"])
            assert code not in seen, f"{problem['id']} 코드가 {seen.get(code)}와 같다"
            seen[code] = problem["id"]


@pytest.mark.parametrize("key", LEVEL_KEYS)
def test_json_matches_fresh_build(key):
    """문제를 고치고 빌드를 다시 돌리지 않으면 실패한다."""
    level = builder.LEVELS[key]
    problems, _ = builder.build_problems(key, builder.BANKS[key], level)
    assert BANK["levels"][key] == {**level, "problems": problems}
    assert BANK["candidates"] == builder.CANDIDATES
    assert BANK["title"] == builder.TITLE


@pytest.mark.parametrize("key", LEVEL_KEYS)
def test_segments_reach_exit_and_every_segment_has_enough_problems(key):
    level = BANK["levels"][key]
    builder.walk(level)  # 벽 충돌이나 출구 미도달이면 SystemExit
    need = {}
    for _, steps in level["segments"]:
        need[steps] = need.get(steps, 0) + 1
    for steps, count in need.items():
        pool = [p for p in level["problems"] if p["steps"] == steps]
        assert len(pool) >= count * 3, f"{key} {steps}칸 문제가 너무 적음"
    assert {p["steps"] for p in level["problems"]} <= set(need)


@pytest.mark.parametrize("key", LEVEL_KEYS)
def test_answers_and_outcomes_are_consistent(key):
    ids = set()
    for p in BANK["levels"][key]["problems"]:
        assert p["id"] not in ids
        ids.add(p["id"])
        assert p["lines"] and sum(line.count("▢") for line in p["lines"]) == 1
        assert set(p["outcomes"]) == set(BANK["candidates"][p["kind"]])
        assert p["outcomes"][p["ans"]] == {"int": p["steps"]}
        assert p["ans"] in p["accepted"]
        assert p["accepted"] == [c for c, r in p["outcomes"].items() if r.get("int") == p["steps"]]
        assert all(r.get("err") != "TooLong" for r in p["outcomes"].values())


def test_runner_reports_runtime_errors_and_infinite_loops():
    assert builder.run(["steps = 10 // ▢"], "0") == {"err": "ZeroDivisionError"}
    assert builder.run(["steps = [1, 2][▢]"], "5") == {"err": "IndexError"}
    assert builder.run(["steps = 0", "while steps < 1:", "    steps -= ▢"], "1") == {"err": "TooLong"}
    assert builder.run(["steps = 7 / ▢"], "2") == {"float": 3.5}
