"""Code Shuffle 문제은행 1,000개 전체 검사 (DB·HTTP·문제 코드 실행 없음).

초기 30문제의 불변 검사는 test_python_block_bank.py에 따로 둔다.
문제 코드를 실제로 실행하는 검증은 개발용 도구(backend/scripts/verify_python_block_execution.py)가 한다.
"""
from __future__ import annotations

import ast
import json
from collections import Counter
from random import Random

import pytest

from app.python_block.bank import (
    BLOCK_RANGE,
    DIFFICULTIES,
    MAX_ANSWERS,
    MAX_FILE_BYTES,
    MAX_PROBLEM_BYTES,
    PROBLEMS_DIR,
    TOPICS,
    assemble,
    load_bank,
    similar_pairs,
)
from app.python_block.grader import (
    from_snapshot,
    issue_problem,
    judge,
    problem_to_raw,
    public_view,
    reveal_view,
    to_snapshot,
)

BANK = load_bank()
PROBLEMS = [BANK.problems[pid] for pid in sorted(BANK.problems)]
SECRET_KEYS = {"answers", "answer_order", "solution", "expected_output", "explanation", "key", "content_hash", "status"}


def leaves(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from leaves(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from leaves(item)
    else:
        yield value


def keys(value):
    if isinstance(value, dict):
        yield from value
        for item in value.values():
            yield from keys(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from keys(item)


# ------------------------------------------------------------------ 개수·ID·크기
def test_full_bank_has_exactly_one_thousand_active_problems():
    assert len(PROBLEMS) == 1000
    assert BANK.counts() == {"EASY": 400, "NORMAL": 350, "HARD": 250}
    assert all(p.active and p.version == 1 for p in PROBLEMS)


def test_full_bank_ids_are_contiguous_and_do_not_reveal_difficulty():
    assert [p.id for p in PROBLEMS] == [f"pb-{n:04d}" for n in range(1, 1001)]
    added = [p for p in PROBLEMS if p.id > "pb-0030"]
    assert Counter(p.difficulty for p in added) == {"EASY": 390, "NORMAL": 340, "HARD": 240}


def test_full_bank_block_counts_topics_and_answers():
    for problem in PROBLEMS:
        low, high = BLOCK_RANGE[problem.difficulty]
        assert low <= len(problem.blocks) <= high, problem.id
        assert problem.topic in TOPICS, problem.id
        assert 1 <= len(problem.answers) <= MAX_ANSWERS, problem.id
        assert len(problem.canonical_answers()) == len(problem.answers), problem.id
    for difficulty in DIFFICULTIES:  # 한 주제·한 블록 수에 몰리지 않는다
        group = BANK.active(difficulty)
        assert len({p.topic for p in group}) >= 11, difficulty
        assert max(Counter(p.topic for p in group).values()) <= len(group) * 0.3, difficulty
        assert {len(p.blocks) for p in group} == set(range(BLOCK_RANGE[difficulty][0], BLOCK_RANGE[difficulty][1] + 1))


def test_full_bank_titles_solutions_and_texts_are_unique():
    for field in ("title", "solution", "description", "explanation"):
        repeated = [text for text, n in Counter(getattr(p, field) for p in PROBLEMS).items() if n > 1]
        assert repeated == [], field


def test_full_bank_file_and_problem_sizes_and_json_shape():
    files = sorted(PROBLEMS_DIR.glob("*/*.json"))
    assert {path.parent.name for path in files} == {"easy", "normal", "hard"}
    count = 0
    for path in files:
        data = path.read_bytes()
        assert len(data) <= MAX_FILE_BYTES // 4, path.name  # 한도에 여유를 둔 크기로 나눈다
        raw = json.loads(data.decode("utf-8"))
        assert raw["schema_version"] == 1
        for item in raw["problems"]:
            count += 1
            assert len(json.dumps(item, ensure_ascii=False).encode("utf-8")) <= MAX_PROBLEM_BYTES, item["id"]
    assert count == 1000


def test_full_bank_every_registered_answer_is_valid_python():
    for problem in PROBLEMS:
        blocks = problem.block_map()
        for answer in problem.answers:
            ast.parse(assemble(blocks[key] for key in answer))
        assert problem.solution == assemble(blocks[key] for key in problem.answers[0]), problem.id


def test_full_bank_has_no_similar_solution_pairs():
    assert similar_pairs(PROBLEMS) == []


def test_full_bank_keeps_multi_answer_multi_line_and_identical_block_coverage():
    for difficulty in DIFFICULTIES:
        group = BANK.active(difficulty)
        assert any(len(p.answers) > 1 for p in group)
        assert any("\n" in b.code for p in group for b in p.blocks)
        assert any(len({b.canon for b in p.blocks}) < len(p.blocks) for p in group)


# ------------------------------------------------------------------ 출제·채점·스냅샷
@pytest.mark.parametrize("difficulty", DIFFICULTIES)
def test_full_bank_issue_and_grading(difficulty):
    """모든 문제: 발급 순서는 정답이 아니고, 등록한 정답은 모두 정답이며, 동일 블록 교환도 정답이다."""
    for problem in BANK.active(difficulty):
        for seed in range(5):
            issue = issue_problem(problem, rng=Random(seed))
            assert not judge(issue, list(issue.public_ids())).correct, problem.id
        id_of = {item.key: item.public_id for item in issue.blocks}
        blocks = problem.block_map()
        for answer in problem.answers:
            order = [id_of[key] for key in answer]
            assert judge(issue, order).correct, problem.id
            same = {}
            for at, key in enumerate(answer):
                same.setdefault(blocks[key].canon, []).append(at)
            for spots in same.values():
                if len(spots) > 1:
                    first, last = spots[0], spots[-1]
                    order[first], order[last] = order[last], order[first]
                    assert judge(issue, order).correct, problem.id


@pytest.mark.parametrize("difficulty", DIFFICULTIES)
def test_full_bank_snapshot_round_trip(difficulty):
    for index, problem in enumerate(BANK.active(difficulty)):
        issue = issue_problem(problem, rng=Random(index))
        stored = json.loads(json.dumps(to_snapshot(issue), ensure_ascii=False))
        restored = from_snapshot(stored)
        assert problem_to_raw(restored.problem) == problem_to_raw(problem), problem.id
        assert restored.problem.content_hash == problem.content_hash, problem.id
        assert restored.blocks == issue.blocks, problem.id
        id_of = {item.key: item.public_id for item in restored.blocks}
        assert judge(restored, [id_of[key] for key in problem.answers[-1]]).correct, problem.id


@pytest.mark.parametrize("difficulty", DIFFICULTIES)
def test_full_bank_public_view_hides_answers(difficulty):
    for problem in BANK.active(difficulty):
        issue = issue_problem(problem, rng=Random(1))
        view = public_view(issue)
        text = json.dumps(view, ensure_ascii=False)
        assert not SECRET_KEYS & set(keys(view)), problem.id
        assert problem.solution not in list(leaves(view)), problem.id
        for secret in (problem.solution, problem.explanation):
            assert json.dumps(secret, ensure_ascii=False)[1:-1] not in text, problem.id
        assert problem.expected_output not in list(leaves(view)), problem.id
        assert problem.solution == reveal_view(issue)["solution"], problem.id
