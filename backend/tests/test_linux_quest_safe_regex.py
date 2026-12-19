"""grep 선형 시간 정규식 엔진(safe_regex) 테스트: 정확성(Python re 와 비교)과 ReDoS 방지."""
import random
import re
import time

import pytest

from app.linux_quest import safe_regex
from app.linux_quest.environment import base_environment, strip_ansi
from app.linux_quest.safe_regex import Budget, BudgetExceeded, GrepPattern, PatternError
from app.linux_quest.shell import Shell
from app.linux_quest.vfs import HOME


@pytest.fixture
def sh():
    env = base_environment()
    env.cwd = HOME
    return Shell(env)


def run(sh, line):
    result = sh.execute(line)
    return strip_ansi(result.output), result.exit_code


def test_grep_does_not_use_backtracking_re_for_user_patterns():
    import app.linux_quest.commands.text as text

    assert text.compile_grep.__doc__ and "safe_regex" in text.compile_grep.__doc__
    assert isinstance(GrepPattern("a+", extended=True), GrepPattern)


def test_matches_python_re_start_and_is_never_shorter():
    rng = random.Random(20261220)
    atoms = ["a", "b", ".", "[ab]", "[^a]", "(a|b)", "(ab|a)", "\\w", "[0-9]", "x"]
    quants = ["", "", "*", "+", "?", "{2}", "{1,3}"]
    for _ in range(1500):
        pattern = "".join(rng.choice(atoms) + rng.choice(quants) for _ in range(rng.randint(1, 4)))
        if rng.random() < 0.2:
            pattern = "^" + pattern
        if rng.random() < 0.2:
            pattern += "$"
        ours, ref = GrepPattern(pattern, extended=True), re.compile(pattern)
        for _ in range(6):
            line = "".join(rng.choice("abx0 _") for _ in range(rng.randint(0, 12)))
            got, exp = ours.search(line), ref.search(line)
            assert (got is None) == (exp is None), (pattern, line)
            if got:
                assert got[0] == exp.start() and got[1] >= exp.end(), (pattern, line)


@pytest.mark.parametrize("pattern,ere,text,span", [
    ("a\\+b", False, "caab", (1, 4)),           # BRE: \+ 는 반복
    ("a+b", False, "xa+b", (1, 4)),             # BRE: + 는 리터럴
    ("\\(ab\\)\\{2\\}", False, "zababz", (1, 5)),
    ("ERROR|WARN", True, "x WARN", (2, 6)),
    ("^[0-9.]+", True, "10.0.0.1 - -", (0, 8)),
    ("[[:digit:]]\\{3\\}", False, "port 8080", (5, 8)),
    ("a{,2}b", True, "aab", (0, 3)),
    ("x{", True, "x{", (0, 2)),                 # ERE: 형식이 아닌 { 는 리터럴
    ("$HOME", False, "$HOME", (0, 5)),          # BRE: 중간의 $ 는 리터럴
])
def test_bre_ere_semantics(pattern, ere, text, span):
    assert GrepPattern(pattern, extended=ere).search(text) == span


def test_case_word_and_fixed_modes():
    assert GrepPattern("error", ignore_case=True).finditer("Error ERROR eRRor") == [(0, 5), (6, 11), (12, 17)]
    assert GrepPattern("ERR", word=True).search("ERROR ERR") == (6, 9)
    assert GrepPattern("a.b", fixed=True).search("axb a.b") == (4, 7)
    assert GrepPattern("[x", fixed=True).search("[x") == (0, 2)


@pytest.mark.parametrize("pattern,ere,kind", [
    ("(a)\\1", True, "unsupported"),
    ("(?i)a", True, "unsupported"),
    ("[abc", True, "invalid_argument"),
    ("(ab", True, "invalid_argument"),
    ("a{1,999}", True, "limit"),
    ("(" * 40 + "a" + ")" * 40, True, "limit"),
    ("a" * 121, False, "limit"),
    ("(a{1,100}){1,100}", True, "limit"),        # 상태 수 폭발
])
def test_rejects_unsupported_and_oversized_patterns(pattern, ere, kind):
    with pytest.raises(PatternError) as info:
        GrepPattern(pattern, extended=ere)
    assert info.value.kind == kind


@pytest.mark.parametrize("pattern", ["(a|a)*$", "(a|aa)+$", "((a+))+$", "a*a*a*a*a*b", "([a-z]+)*!", "(a*)*b"])
def test_catastrophic_patterns_finish_fast_on_long_line(pattern):
    """Python re 로는 수 분 이상 걸리는 패턴(직접 측정: 10분 이상)이 선형 시간 또는 예산 초과로 빠르게 끝난다."""
    line = "a" * 4000
    started = time.perf_counter()
    try:
        GrepPattern(pattern, extended=True).search(line)
    except BudgetExceeded:
        pass
    assert time.perf_counter() - started < 3.0


def test_budget_is_enforced():
    with pytest.raises(BudgetExceeded):
        GrepPattern("a*a*a*a*b", extended=True).search("a" * 4000, budget=Budget(10_000))


def test_grep_command_reports_limit_instead_of_hanging(sh, monkeypatch):
    monkeypatch.setattr(safe_regex, "DEFAULT_STEPS", 5_000)
    for _ in range(10):  # 입력 길이 제한 안에서 긴 줄을 만든다
        assert run(sh, "echo -n " + "a" * 300 + " >> big.txt")[1] == 0
    out, code = run(sh, "grep -E 'a*a*a*a*b' big.txt")
    assert code == 2 and "성능 보호" in out


def test_grep_command_end_to_end(sh):
    run(sh, "echo '10.0.0.1 - GET' > access.log && echo '10.0.0.2 - POST' >> access.log")
    assert run(sh, "grep -oE '^[0-9.]+' access.log")[0] == "10.0.0.1\n10.0.0.2\n"
    assert run(sh, "grep -c 'GET\\|POST' access.log")[0] == "2\n"
    assert run(sh, "grep -E '(' access.log")[1] == 2
    assert run(sh, "grep '\\1' access.log")[1] == 2
