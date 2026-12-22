"""문제은행 개발용 도구(실행 검증·유사도 검토) 테스트.

실행 검증 도구는 별도 프로세스에서 짧은 코드만 실행한다(DB·네트워크·비밀값 없음).
"""
from __future__ import annotations

import itertools
import json

import pytest

from app.python_block.bank import load_bank, validate_problem
from app.python_block.grader import problem_to_raw
from backend.scripts import review_python_block_similarity as similarity
from backend.scripts import verify_python_block_execution as execution
from backend.tests.python_block_fixtures import make_problem


def problem_of(lines, expected, answers=None, pid="pb-9001"):
    """lines: [(들여쓰기, 코드)]. 등록 정답은 기본으로 원래 순서 하나."""
    blocks = [{"key": "abcdefgh"[i], "indent": indent, "code": code} for i, (indent, code) in enumerate(lines)]
    return make_problem(pid, blocks=blocks, answers=answers or [[b["key"] for b in blocks]],
                        solution="\n".join("    " * b["indent"] + b["code"] for b in blocks), expected_output=expected)


def check(raw, budget=5.0):
    return execution.verify([raw], budget=budget, jobs=1)[0]


@pytest.mark.parametrize("code", [
    "import os\nprint(os.name)", "import subprocess\nprint(1)", "import socket\nprint(1)", "import importlib\nprint(1)",
    "from random import random\nprint(random())", "import time\nprint(time.time())",
    "print(open('x').read())", "print(input())", "print(eval('1'))", "exec('x = 1')\nprint(1)",
    "print(compile('1', 'x', 'eval'))", "print(__import__('os'))", "print(().__class__.__mro__)",
    "print(globals())", "print(getattr(1, '__cla' + 'ss__'))", "breakpoint()",
])
def test_unsafe_code_is_refused_before_running(code):
    raw = make_problem(solution=code)
    raw["blocks"] = [{"key": "a", "indent": 0, "code": code}]
    raw["answers"] = [["a"]]
    result = check(raw)
    assert result["status"] in ("unsafe", "failed") and result["problems"]


def test_endless_loop_and_deep_recursion_and_large_output_are_stopped():
    for lines in ([(0, "n = 0"), (0, "while True:"), (1, "n += 1")],
                  [(0, "def down(n):"), (1, "return down(n + 1)"), (0, "print(down(0))")],
                  [(0, "for n in range(9000):"), (1, "print('x' * 200)"), (0, "print(1)")]):
        result = check(problem_of(lines, "1"))
        assert result["problems"], lines


def test_wrong_expected_output_is_reported():
    result = check(problem_of([(0, "total = 1"), (0, "total += 2"), (0, "print(total)")], "4"))
    assert result["status"] == "failed" and any("출력" in text for text in result["problems"])


def test_missing_equivalent_answer_is_found_and_registered_one_is_accepted():
    lines = [(0, "width = 3"), (0, "height = 4"), (0, "print(width * height)")]
    missing = check(problem_of(lines, "12"))
    assert missing["status"] == "exhaustive" and missing["equivalent"] == [["b", "a", "c"]]
    complete = check(problem_of(lines, "12", answers=[["a", "b", "c"], ["b", "a", "c"]]))
    assert complete["equivalent"] == [] and complete["ambiguous"] == [] and complete["problems"] == []


def test_same_output_with_different_meaning_is_reported_as_ambiguous():
    """더하는 순서에 따라 중간 값이 다르지만 출력만 같은 배열은 정답으로 자동 등록하지 않는다."""
    lines = [(0, "total = 2"), (0, "if total > 1:"), (1, "total += 5"), (0, "total = total * 1"), (0, "print(total)")]
    result = check(problem_of(lines, "7"))
    assert result["equivalent"] or result["ambiguous"]


def test_output_of_abandoned_generator_is_counted_and_does_not_break_results():
    """끝까지 돌지 않은 제너레이터는 종료할 때 finally를 실행한다. 그 출력도 실제 실행 결과다."""
    lines = [(0, "def read():"), (1, "try:"), (2, "yield 1"), (1, "finally: print('닫기')"),
             (0, "source = read()"), (0, "print(next(source))")]
    raws = [problem_of(lines, "1", pid="pb-9001"), problem_of(lines, "1\n닫기", pid="pb-9002")]
    first, second = execution.verify(raws, budget=5, jobs=1)
    assert first["status"] == "failed" and "출력 불일치" in first["problems"][0]
    assert second["status"] == "exhaustive" and second["problems"] == []


def test_budget_zero_runs_answers_only_and_says_so():
    lines = [(0, "width = 3"), (0, "height = 4"), (0, "print(width * height)")]
    assert check(problem_of(lines, "12"), budget=0)["status"] == "answers-only"


def test_representative_problems_run_to_their_expected_output():
    """난이도별 대표 문제를 실제로 실행한다. 1,000문제 전체 실행은 도구로 따로 한다."""
    bank = load_bank()
    chosen = [bank.get(f"pb-{n:04d}") for n in (1, 15, 27, 100, 300, 500, 700, 800, 900, 1000)]
    results = execution.verify([problem_to_raw(p) for p in chosen], budget=0, jobs=2)
    assert [r["id"] for r in results] == [p.id for p in chosen]
    assert all(r["problems"] == [] for r in results)


def test_similarity_review_finds_renamed_and_reworded_copies():
    left = validate_problem(make_problem("pb-9001", description="세 수를 더한 합계를 구해 화면에 출력하세요."))
    renamed = validate_problem(make_problem(
        "pb-9002", description="세 수를 더한 합계를 구해 화면에 출력하세요!",
        blocks=[{"key": "a", "indent": 0, "code": "score = 7"}, {"key": "b", "indent": 0, "code": "score += 1"},
                {"key": "c", "indent": 0, "code": "print(score)"}],
        solution="score = 7\nscore += 1\nprint(score)", expected_output="8"))
    found = similarity.review([left, renamed])
    assert found["structure"] == [("pb-9001", "pb-9002")]
    assert [pair[:2] for pair in found["description"]] == [("pb-9001", "pb-9002")]


def test_full_bank_passes_similarity_review():
    found = similarity.review([p for p in load_bank().problems.values() if p.active])
    assert found == {"structure": [], "normalized": [], "description": [], "explanation": []}


# ------------------------------------------------------------------ 가지치기 규칙과 규칙 감사
def search_of(lines, meaning=True):
    raw = problem_of(lines, "1")
    return execution.Search(raw, 5, meaning=meaning)


def compiles(code):
    try:
        compile(code, "x", "exec")
        return True
    except SyntaxError:
        return False


RETURN_LINES = [(0, "def half(n):"), (1, "if n == 0:"), (2, "return None"), (1, "return 8 / n"),
                (0, "print(half(8))")]


def test_syntax_rule_only_cuts_arrangements_python_rejects():
    """문법 이유로 자른 배열은 파이썬도 거부해야 한다. EASY 전체와 구문이 다양한 예의 모든 순열을 확인한다."""
    samples = [[(b.indent, b.code) for b in p.blocks] for p in load_bank().problems.values() if p.difficulty == "EASY"]
    samples += [RETURN_LINES,
                [(0, "try:"), (1, "print(1)"), (0, "except ValueError:"), (1, "print(2)"), (0, "else:"), (1, "print(3)")],
                [(0, "for n in [1]:"), (1, "if n:"), (2, "print(n)"), (0, "if 1:"), (1, "print(3)")],
                [(0, "@property"), (0, "def f(n):"), (1, "while n:"), (2, "break"), (1, "else:"), (2, "print(n)")]]
    cut = 0
    for lines in samples:
        search = search_of(lines, meaning=False)
        for order in set(itertools.permutations(search.kind)):
            state = search.replay(order)
            if state is None or not search.finished(state):
                cut += 1
                assert not compiles(search.text(order)), search.text(order)
    assert cut > 1000


def test_unreachable_arrangement_is_a_meaning_cut_not_a_syntax_cut():
    order = (0, 3, 1, 2, 4)  # return 뒤에 if가 온다. 파이썬은 실행하고 출력도 같다
    strict, loose = search_of(RETURN_LINES), search_of(RETURN_LINES, meaning=False)
    assert compiles(strict.text(order)) and execution.run_code(strict.text(order))[1] == "1.0\n"
    assert strict.replay(order) is None and dict(strict.cuts) == {"unreachable": 1}
    assert loose.replay(order) is not None and not loose.cuts


def test_double_indent_and_undefined_name_are_meaning_cuts():
    deep = [(0, "for n in [1]:"), (2, "print(n)")]
    unknown = [(0, "def f():"), (1, "print(word)"), (1, "word = 1"), (0, "f()")]
    for lines, reason in ((deep, "indent"), (unknown, "name")):
        strict, order = search_of(lines), tuple(range(len(lines)))
        assert compiles(strict.text(order)) and strict.replay(order) is None
        assert dict(strict.cuts) == {reason: 1}
        assert search_of(lines, meaning=False).replay(order) is not None


def test_audit_reports_meaning_exclusions_until_they_are_reviewed(monkeypatch, tmp_path, capsys):
    raw = problem_of(RETURN_LINES, "1.0")
    result = execution.verify([raw], budget=5, jobs=1, audit=5)[0]
    assert result["status"] == "exhaustive" and result["audit"] == "full"
    assert result["excluded"] and {row["why"] for row in result["excluded"]} == {"unreachable"}
    assert ["a", "d", "b", "c", "e"] in [row["order"] for row in result["excluded"]]
    assert result["equivalent"] == [] and execution.unreviewed(result) == result["excluded"]

    (tmp_path / "easy").mkdir()
    (tmp_path / "easy" / "one.json").write_text(json.dumps({"schema_version": 1, "problems": [raw]}), encoding="utf-8")
    command = ["--root", str(tmp_path), "--repeat", "1", "--jobs", "1", "--budget", "5"]
    assert execution.main(command) == 1
    shown = capsys.readouterr().out
    assert "EXCLUDED pb-9001: a d b c e" in shown and "모든 순열을 검증한 것이 아니다" in shown

    reviewed = {" ".join(row["order"]): "0일 때의 처리가 실행되지 않음" for row in result["excluded"]}
    monkeypatch.setitem(execution.REVIEWED, "pb-9001", reviewed)
    assert execution.unreviewed(result) == [] and execution.main(command) == 0


def test_prefix_run_ignores_output_of_generator_cleanup():
    """앞부분만 실행하면 멈춘 제너레이터가 먼저 정리된다. 그 출력 때문에 올바른 배열을 버리면 안 된다."""
    lines = [(0, "def read():"), (1, "try:"), (2, "yield 1"), (1, "finally: print('닫기')"),
             (0, "source = read()"), (0, "print(next(source))"), (0, "last = 2"), (0, "print(last)")]
    result = check(problem_of(lines, "1\n2\n닫기"))
    assert result["status"] == "exhaustive" and result["problems"] == []
    assert ["a", "b", "c", "d", "g", "e", "f", "h"] in result["equivalent"]
    assert ["a", "b", "c", "d", "e", "f", "g", "h"] not in result["equivalent"]
    search = execution.Search(problem_of(lines, "1\n2\n닫기"), 5)
    assert search.prefix_ok(tuple(range(6)))


def test_reviewed_exclusions_point_to_real_unregistered_arrangements():
    bank = load_bank()
    for pid, orders in execution.REVIEWED.items():
        problem = bank.get(pid)
        for text, reason in orders.items():
            keys = tuple(text.split())
            assert sorted(keys) == sorted(b.key for b in problem.blocks), pid
            assert keys not in {tuple(a) for a in problem.answers} and reason.strip()
            # 실제로 출력이 같은 배열이어야 하고, pb-0022 말고는 모두 도달할 수 없는 블록이 있다
            code = {b.key: "\n".join("    " * b.indent + line for line in b.code.split("\n")) for b in problem.blocks}
            error, out, counts, _ = execution.run_code("\n".join(code[key] for key in keys))
            assert error is None and out.rstrip("\n") == problem.expected_output, (pid, text)
            assert (min(counts[n + 1] for n in range(problem.solution.count("\n") + 1)) == 0) == (pid != "pb-0022"), (pid, text)
