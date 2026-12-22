"""Code Shuffle 출제·셔플·판정·스냅샷 테스트 (DB·HTTP·코드 실행 없음)."""
from __future__ import annotations

import dataclasses
import itertools
import json
from random import Random

import pytest

from app.python_block.bank import Block, ProblemBankError, load_bank, validate_problem
from app.python_block.grader import (
    MAX_ID_ATTEMPTS,
    MAX_SHUFFLE_ATTEMPTS,
    PUBLIC_ID_PATTERN,
    IssueError,
    SubmissionError,
    assembled_code,
    from_snapshot,
    issue_problem,
    judge,
    public_view,
    reveal_view,
    to_snapshot,
)
from backend.tests.python_block_fixtures import make_problem

BANK = load_bank()


class NoShuffle(Random):
    """셔플을 하지 않는 난수원: 원본 순서(=정답)가 계속 나와 대체 탐색을 강제한다."""

    def __init__(self):
        super().__init__(0)
        self.calls = 0

    def shuffle(self, x):  # noqa: D401
        self.calls += 1


def canon_of(issue, order):
    key_of = {b.public_id: b.key for b in issue.blocks}
    blocks = issue.problem.block_map()
    return tuple(blocks[key_of[i]].canon for i in order)


def ids_for(issue, keys):
    id_of = {b.key: b.public_id for b in issue.blocks}
    return [id_of[k] for k in keys]


def problem(pid):
    return BANK.get(pid)


def custom_problem(codes, answers, pid="pb-9500"):
    """검증을 거치지 않은 테스트용 Problem(대체 탐색 상한 등 극단 조건 주입용)."""
    keys = [f"k{i}" for i in range(len(codes))]
    blocks = tuple(Block(k, 0, c) for k, c in zip(keys, codes))
    return dataclasses.replace(
        validate_problem(make_problem(pid)), blocks=blocks,
        answers=tuple(tuple(keys[i] for i in order) for order in answers),
    )


# ------------------------------------------------------------------ 블록 ID
def test_issue_assigns_unique_random_public_ids_not_internal_keys():
    issue = issue_problem(problem("pb-0027"))
    ids = issue.public_ids()
    assert len(set(ids)) == len(ids) == 13
    assert all(PUBLIC_ID_PATTERN.fullmatch(i) for i in ids)
    assert not set(ids) & {b.key for b in issue.problem.blocks}


def test_duplicate_ids_from_generator_are_replaced():
    values = iter(["A" * 12, "A" * 12, "B" * 12, "B" * 12, "bad", "C" * 12, "D" * 12])
    issue = issue_problem(problem("pb-0002"), rng=Random(1), id_factory=lambda: next(values))
    assert issue.public_ids() == ("A" * 12, "B" * 12, "C" * 12)


def test_id_generation_is_bounded_and_fails_closed():
    calls = []

    def same():
        calls.append(1)
        return "Z" * 12

    with pytest.raises(IssueError) as caught:
        issue_problem(problem("pb-0002"), rng=Random(1), id_factory=same)
    assert caught.value.code == "ID_GENERATION"
    assert len(calls) == 1 + MAX_ID_ATTEMPTS


def test_sessions_get_independent_ids():
    first, second = issue_problem(problem("pb-0011")), issue_problem(problem("pb-0011"))
    assert not set(first.public_ids()) & set(second.public_ids())


# ------------------------------------------------------------------ 셔플
@pytest.mark.parametrize("pid", sorted(BANK.problems))
def test_issued_order_is_never_an_accepted_answer(pid):
    target = problem(pid)
    answers = target.canonical_answers()
    for seed in range(200):
        issue = issue_problem(target, rng=Random(seed))
        assert canon_of(issue, issue.public_ids()) not in answers
        assert sorted(b.key for b in issue.blocks) == sorted(b.key for b in target.blocks)


def test_all_accepted_answers_including_identical_swaps_are_avoided():
    # pb-0017은 허용 정답 6개, pb-0018은 정답 2개 + 동일 블록 교환
    for pid in ("pb-0017", "pb-0018", "pb-0021", "pb-0030"):
        target = problem(pid)
        for seed in range(500):
            issue = issue_problem(target, rng=Random(seed))
            assert not judge(issue, list(issue.public_ids())).correct


def test_fallback_runs_after_bounded_reshuffles_and_finds_non_answer():
    rng = NoShuffle()
    target = problem("pb-0004")  # 파일 블록 순서가 정답이므로 셔플이 없으면 계속 정답이 나온다
    issue = issue_problem(target, rng=rng)
    assert issue.shuffle_attempts == MAX_SHUFFLE_ATTEMPTS and issue.used_fallback
    assert canon_of(issue, issue.public_ids()) not in target.canonical_answers()
    groups = len({b.canon for b in target.blocks})
    assert rng.calls <= MAX_SHUFFLE_ATTEMPTS + 1 + groups


def test_fallback_scans_at_most_answer_count_plus_one_permutations():
    # 사전순 처음 8개 배열을 모두 정답으로 둔 최악의 경우 → 9번째 배열을 결정적으로 찾는다
    codes = ["print(0)", "print(1)", "print(2)", "print(3)"]
    lexical = list(itertools.permutations(range(4)))
    target = custom_problem(codes, lexical[:8])
    issue = issue_problem(target, rng=NoShuffle())
    assert issue.used_fallback
    assert canon_of(issue, issue.public_ids()) == tuple((0, codes[i]) for i in lexical[8])


def test_only_remaining_non_answer_is_always_found():
    # 3블록 6배열 중 원본 순서를 포함한 5개가 정답 → 남은 1개(마지막 배열)만 출제 가능
    codes = ["a = 1", "b = 2", "c = 3"]
    perms = list(itertools.permutations(range(3)))
    target = custom_problem(codes, perms[:5])
    expected = tuple((0, codes[i]) for i in perms[5])
    for seed in range(100):
        issue = issue_problem(target, rng=Random(seed))
        assert canon_of(issue, issue.public_ids()) == expected
    forced = issue_problem(target, rng=NoShuffle())  # 셔플 없이 대체 탐색만으로도 같은 배열을 찾는다
    assert forced.used_fallback
    assert canon_of(forced, forced.public_ids()) == expected


def test_unservable_and_retired_problems_are_never_issued():
    same = custom_problem(["print(1)"] * 3, [(0, 1, 2)])
    with pytest.raises(IssueError) as caught:
        issue_problem(same)
    assert caught.value.code == "UNSERVABLE"
    full = custom_problem(["print(1)", "print(1)", "print(2)"], [(0, 1, 2), (0, 2, 1), (2, 0, 1)])
    with pytest.raises(IssueError) as caught:
        issue_problem(full, rng=NoShuffle())
    assert caught.value.code == "UNSERVABLE"
    retired = dataclasses.replace(problem("pb-0001"), status="retired")
    with pytest.raises(IssueError) as caught:
        issue_problem(retired)
    assert caught.value.code == "RETIRED"


def test_issue_does_not_mutate_problem_and_sessions_are_independent():
    target = problem("pb-0016")
    before = (target.blocks, target.answers, target.content_hash)
    first = issue_problem(target, rng=Random(1))
    second = issue_problem(target, rng=Random(2))
    assert (target.blocks, target.answers, target.content_hash) == before
    assert first.problem is target and second.problem is target
    snap = to_snapshot(first)
    snap["issued"].reverse()
    snap["problem"]["answers"].clear()
    assert to_snapshot(first) != snap
    assert len(first.problem.answers) == 4
    with pytest.raises(dataclasses.FrozenInstanceError):
        first.blocks = ()  # type: ignore[misc]


# ------------------------------------------------------------------ 판정
@pytest.mark.parametrize("pid", sorted(BANK.problems))
def test_every_registered_answer_is_correct(pid):
    issue = issue_problem(problem(pid))
    for answer in issue.problem.answers:
        assert judge(issue, ids_for(issue, answer)).correct


def test_identical_blocks_can_be_swapped():
    issue = issue_problem(problem("pb-0006"))
    assert judge(issue, ids_for(issue, ["a", "b", "c"])).correct
    assert judge(issue, ids_for(issue, ["c", "b", "a"])).correct
    issue = issue_problem(problem("pb-0026"))  # 두 클래스의 def speak(self): 교환
    assert judge(issue, ids_for(issue, ["a", "b", "c", "g", "e", "f", "d", "h", "i", "j"])).correct


def test_multiple_answers():
    issue = issue_problem(problem("pb-0001"))
    assert judge(issue, ids_for(issue, ["a", "b", "c", "d"])).correct
    assert judge(issue, ids_for(issue, ["b", "a", "c", "d"])).correct
    assert not judge(issue, ids_for(issue, ["a", "c", "b", "d"])).correct


def test_wrong_answer_is_a_normal_result_not_an_error():
    issue = issue_problem(problem("pb-0004"))
    assert judge(issue, ids_for(issue, ["b", "c", "a", "d"])).correct is False
    # 같은 코드라도 들여쓰기가 다르면 다른 블록이다
    issue = issue_problem(problem("pb-0016"))
    assert not judge(issue, ids_for(issue, ["a", "b", "c", "d", "e", "f", "h", "g", "i"])).correct


@pytest.mark.parametrize(
    ("make", "code", "reason"),
    [
        (lambda ids: ids[:-1], "SUBMISSION_MISMATCH", "LENGTH_MISMATCH"),
        (lambda ids: ids + [ids[0]], "SUBMISSION_MISMATCH", "LENGTH_MISMATCH"),
        (lambda ids: ids[:-1] + [ids[0]], "SUBMISSION_MISMATCH", "DUPLICATE_ID"),
        (lambda ids: ids[:-1] + ["Q" * 12], "SUBMISSION_MISMATCH", "UNKNOWN_ID"),
        (lambda ids: ids[:-1] + ["a"], "INVALID_FORMAT", "BAD_ID_FORMAT"),
        (lambda ids: ids[:-1] + [None], "INVALID_FORMAT", "BAD_ID_FORMAT"),
        (lambda ids: ids[:-1] + ["<script>xxxx"], "INVALID_FORMAT", "BAD_ID_FORMAT"),
        (lambda ids: [], "INVALID_FORMAT", "BAD_LENGTH"),
        (lambda ids: ["A" * 12] * 16, "INVALID_FORMAT", "BAD_LENGTH"),
        (lambda ids: ",".join(ids), "INVALID_FORMAT", "NOT_A_LIST"),
        (lambda ids: {i: 1 for i in ids}, "INVALID_FORMAT", "NOT_A_LIST"),
        (lambda ids: None, "INVALID_FORMAT", "NOT_A_LIST"),
    ],
)
def test_malformed_or_forged_submissions_are_rejected(make, code, reason):
    issue = issue_problem(problem("pb-0003"))
    with pytest.raises(SubmissionError) as caught:
        judge(issue, make(list(issue.public_ids())))
    assert (caught.value.code, caught.value.reason) == (code, reason)


def test_block_ids_from_another_session_are_rejected():
    mine, other = issue_problem(problem("pb-0003")), issue_problem(problem("pb-0003"))
    with pytest.raises(SubmissionError) as caught:
        judge(mine, ids_for(other, ["a", "b", "c", "d"]))
    assert caught.value.reason == "UNKNOWN_ID"


def test_internal_keys_are_not_accepted_as_ids():
    issue = issue_problem(problem("pb-0003"))
    with pytest.raises(SubmissionError):
        judge(issue, ["a", "b", "c", "d"])


def test_assembled_code_of_validated_submission():
    issue = issue_problem(problem("pb-0004"))
    assert assembled_code(issue, ids_for(issue, issue.problem.answers[0])) == issue.problem.solution


# ------------------------------------------------------------------ 정답 비노출
FORBIDDEN_KEYS = {"key", "answers", "answer_order", "solution", "expected_output", "explanation", "issued",
                  "content_hash", "status", "source", "version"}


def walk_keys(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from walk_keys(v)
    elif isinstance(value, list):
        for item in value:
            yield from walk_keys(item)


@pytest.mark.parametrize("pid", sorted(BANK.problems))
def test_public_view_contains_no_answer_data(pid):
    issue = issue_problem(problem(pid))
    view = public_view(issue)
    assert set(view) == {"problem_id", "difficulty", "topic", "title", "description", "blocks"}
    assert all(set(block) == {"id", "indent", "code"} for block in view["blocks"])
    assert not FORBIDDEN_KEYS & set(walk_keys(view))
    text = json.dumps(view, ensure_ascii=False)
    assert issue.problem.explanation not in text
    assert json.dumps(issue.problem.solution, ensure_ascii=False) not in text
    assert [b["id"] for b in view["blocks"]] == list(issue.public_ids())
    assert canon_of(issue, [b["id"] for b in view["blocks"]]) not in issue.problem.canonical_answers()


def test_public_view_returns_fresh_objects():
    issue = issue_problem(problem("pb-0002"))
    view = public_view(issue)
    view["blocks"][0]["code"] = "hacked"
    assert public_view(issue)["blocks"][0]["code"] != "hacked"


def test_reveal_view_is_separate_and_points_to_a_correct_order():
    issue = issue_problem(problem("pb-0021"))
    revealed = reveal_view(issue)
    assert set(revealed) == {"solution", "expected_output", "explanation", "answer_order", "accepted_answer_count"}
    assert judge(issue, revealed["answer_order"]).correct
    assert revealed["accepted_answer_count"] == 6


# ------------------------------------------------------------------ 스냅샷(다음 DB 단계 계약)
@pytest.mark.parametrize("pid", sorted(BANK.problems))
def test_snapshot_round_trip_keeps_judgement(pid):
    issue = issue_problem(problem(pid))
    snapshot = json.loads(json.dumps(to_snapshot(issue), ensure_ascii=False))
    restored = from_snapshot(snapshot)
    assert restored.public_ids() == issue.public_ids()
    assert restored.problem.content_hash == issue.problem.content_hash
    assert judge(restored, ids_for(restored, restored.problem.answers[0])).correct
    assert public_view(restored) == public_view(issue)


def test_snapshot_judging_ignores_later_bank_changes():
    issue = issue_problem(validate_problem(make_problem("pb-9001")))
    snapshot = to_snapshot(issue)
    # 배포로 같은 ID 문제의 내용이 바뀌어도 스냅샷 판정은 그대로다
    changed = validate_problem(make_problem("pb-9001", version=2, answers=[["a", "b", "c"]],
                                            explanation="바뀐 해설"))
    assert changed.content_hash != issue.problem.content_hash
    restored = from_snapshot(snapshot)
    assert restored.problem.explanation == "테스트용 해설입니다."
    assert judge(restored, ids_for(restored, ["a", "b", "c"])).correct


@pytest.mark.parametrize(
    "tamper",
    [
        lambda s: s["problem"]["answers"].append(["c", "b", "a"]),
        lambda s: s["problem"]["blocks"][0].update(code="value = 0"),
        lambda s: s.update(content_hash="0" * 64),
        lambda s: s["issued"].pop(),
        lambda s: s["issued"][0].update(id=s["issued"][1]["id"]),
        lambda s: s["issued"][0].update(id="short"),
        lambda s: s.update(snapshot_version=99),
        lambda s: s.pop("problem"),
    ],
)
def test_corrupted_snapshot_is_rejected(tamper):
    snapshot = to_snapshot(issue_problem(validate_problem(make_problem("pb-9001"))))
    tamper(snapshot)
    with pytest.raises(ProblemBankError):
        from_snapshot(snapshot)


# ------------------------------------------------------------------ v2 검수 지적 회귀
@pytest.mark.parametrize("suffix", ["\n", "\r", " ", "\x00"])
def test_submission_id_with_trailing_character_is_bad_format(suffix):
    issue = issue_problem(validate_problem(make_problem()), rng=Random(1))
    ids = list(issue.public_ids())
    with pytest.raises(SubmissionError) as caught:
        judge(issue, [ids[0] + suffix] + ids[1:])
    assert (caught.value.code, caught.value.reason) == ("INVALID_FORMAT", "BAD_ID_FORMAT")


def test_id_factory_ids_with_trailing_newline_are_never_issued():
    counter = itertools.count()
    with pytest.raises(IssueError) as caught:
        issue_problem(validate_problem(make_problem()), rng=Random(1),
                      id_factory=lambda: f"abcdefghij{next(counter):02d}\n")
    assert caught.value.code == "ID_GENERATION"


@pytest.mark.parametrize(
    "tamper",
    [
        lambda s: s["issued"][0].update(id=s["issued"][0]["id"] + "\n"),
        lambda s: s.update(snapshot_version=True),
        lambda s: s.update(snapshot_version=1.0),
        lambda s: s.update(problem=[]),
        lambda s: s.update(content_hash=None),
        lambda s: s.update(issued=None),
        lambda s: s.update(issued=[1, 2, 3]),
    ],
    ids=["issued-id-newline", "version-bool", "version-float", "problem-list", "hash-none", "issued-none",
         "issued-scalars"],
)
def test_snapshot_strict_types_are_rejected(tamper):
    snapshot = to_snapshot(issue_problem(validate_problem(make_problem("pb-9001"))))
    tamper(snapshot)
    with pytest.raises(ProblemBankError):
        from_snapshot(snapshot)


@pytest.mark.parametrize("field, value", [
    ("id", "pb-9001\n"), ("version", 2_147_483_648), ("version", True), ("version", 0),
])
def test_snapshot_problem_identity_is_checked_even_with_matching_hash(field, value):
    """해시를 다시 계산해 맞춰도 DB 컬럼으로 저장할 수 없는 문제 식별값은 복원하지 않는다."""
    from app.python_block.bank import content_hash

    snapshot = to_snapshot(issue_problem(validate_problem(make_problem("pb-9001"))))
    snapshot["problem"][field] = value
    snapshot["content_hash"] = content_hash(snapshot["problem"])
    with pytest.raises(ProblemBankError):
        from_snapshot(snapshot)
