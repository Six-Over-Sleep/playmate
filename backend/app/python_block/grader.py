"""Code Shuffle 출제·셔플·판정 (순수 함수, DB·HTTP·코드 실행 없음).

출제
- 블록마다 세션 전용 무작위 공개 ID(12자, ``secrets.token_urlsafe(9)``)를 발급한다. 내부 key는 공개하지 않는다.
- 서버에서 섞고, 결과가 허용 정답(동일 블록 교환 포함)과 같으면 다시 섞는다(최대 ``MAX_SHUFFLE_ATTEMPTS`` 회).
- 그래도 실패하면 대체 탐색: 서로 다른 블록 내용에 무작위 순위를 매긴 뒤 중복 순열을 사전순으로
  최대 ``len(허용 정답) + 1`` 개만 차례로 본다. 정답이 아닌 배열 수가 정답 수보다 많다는 사실(은행 검증)이
  보장되므로 이 범위 안에서 반드시 찾는다. n! 순열을 만들거나 저장하지 않는다.
- 섞을 수 없는 문제·retired 문제는 출제하지 않는다(``IssueError``).

판정
- 형식 오류(``INVALID_FORMAT``)와 발급 ID 불일치(``SUBMISSION_MISMATCH``: 길이·중복·누락·위조·다른 세션 ID)는
  정상 오답과 구분해 ``SubmissionError`` 로 알린다. 호출자는 이 경우 제출 횟수를 소모하지 않는다.
- 정답 여부: 제출 순서를 (indent, code) 그대로의 배열로 바꿔 허용 정답 집합에 있는지 본다. O(n).
"""
from __future__ import annotations

import re
import secrets
from collections import defaultdict
from dataclasses import dataclass
from random import Random
from typing import Any, Callable, Iterable, Sequence

from .bank import (
    ID_PATTERN,
    MAX_ANSWERS,
    MAX_VERSION,
    Block,
    Problem,
    ProblemBankError,
    assemble,
    content_hash,
    distinct_arrangements,
)

# fullmatch로만 검사한다(``$`` 는 끝 줄바꿈을 허용하므로 쓰지 않는다)
PUBLIC_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{12}")
MAX_SUBMISSION_BLOCKS = 15
MAX_SHUFFLE_ATTEMPTS = 20
MAX_ID_ATTEMPTS = 64
SNAPSHOT_VERSION = 1

Canon = tuple[int, str]


class IssueError(Exception):
    """정상 출제가 불가능한 문제(retired, 섞기 불가, ID 생성 실패)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class SubmissionError(Exception):
    """정상 오답이 아닌 잘못된 제출. code: INVALID_FORMAT | SUBMISSION_MISMATCH"""

    def __init__(self, code: str, reason: str):
        super().__init__(f"{code}:{reason}")
        self.code = code
        self.reason = reason


@dataclass(frozen=True)
class IssuedBlock:
    public_id: str
    key: str


@dataclass(frozen=True)
class Issue:
    """한 세션에 발급된 출제 결과(불변). ``blocks`` 는 화면에 보여 줄 섞인 순서."""

    problem: Problem
    blocks: tuple[IssuedBlock, ...]
    shuffle_attempts: int
    used_fallback: bool

    def public_ids(self) -> tuple[str, ...]:
        return tuple(block.public_id for block in self.blocks)


@dataclass(frozen=True)
class Judgement:
    correct: bool


# ------------------------------------------------------------------ helpers
def _canon_sequence(blocks: Iterable[Block]) -> tuple[Canon, ...]:
    return tuple(block.canon for block in blocks)


def _next_permutation(seq: list[int]) -> bool:
    """사전순 다음 순열로 제자리 변경. 마지막 순열이면 False (중복 원소 허용)."""
    i = len(seq) - 2
    while i >= 0 and seq[i] >= seq[i + 1]:
        i -= 1
    if i < 0:
        return False
    j = len(seq) - 1
    while seq[j] <= seq[i]:
        j -= 1
    seq[i], seq[j] = seq[j], seq[i]
    seq[i + 1:] = reversed(seq[i + 1:])
    return True


def _fallback_order(blocks: Sequence[Block], answers: frozenset[tuple[Canon, ...]], rng: Random) -> list[Block]:
    values = sorted({block.canon for block in blocks})
    rng.shuffle(values)  # 원본 블록 순서가 사전순 시작점이 되지 않도록 내용별 순위를 무작위로 정한다
    rank = {value: index for index, value in enumerate(values)}
    seq = sorted(rank[block.canon] for block in blocks)
    for _ in range(len(answers) + 1):
        canon = tuple(values[r] for r in seq)
        if canon not in answers:
            groups: dict[Canon, list[Block]] = defaultdict(list)
            for block in blocks:
                groups[block.canon].append(block)
            for group in groups.values():
                rng.shuffle(group)
            return [groups[value].pop() for value in canon]
        if not _next_permutation(seq):
            break
    raise IssueError("UNSERVABLE", "정답이 아닌 배열을 찾지 못했습니다")


def _default_id() -> str:
    return secrets.token_urlsafe(9)


# ------------------------------------------------------------------ issue
def issue_problem(problem: Problem, *, rng: Random | None = None,
                  id_factory: Callable[[], str] | None = None) -> Issue:
    """문제 1개를 세션용으로 출제한다. 원본 ``problem`` 은 변경하지 않는다."""
    if not problem.active:
        raise IssueError("RETIRED", f"{problem.id}는 출제 대상이 아닙니다")
    answers = problem.canonical_answers()
    if len({block.canon for block in problem.blocks}) < 2 or distinct_arrangements(problem.blocks) <= len(answers):
        raise IssueError("UNSERVABLE", f"{problem.id}는 섞을 수 없습니다")
    rng = rng or secrets.SystemRandom()
    make_id = id_factory or _default_id

    order = list(problem.blocks)
    attempts = 0
    found = False
    while attempts < MAX_SHUFFLE_ATTEMPTS:
        attempts += 1
        rng.shuffle(order)
        if _canon_sequence(order) not in answers:
            found = True
            break
    if not found:
        order = _fallback_order(problem.blocks, answers, rng)

    issued: list[IssuedBlock] = []
    used: set[str] = set()
    for block in order:
        for _ in range(MAX_ID_ATTEMPTS):
            candidate = make_id()
            if isinstance(candidate, str) and PUBLIC_ID_PATTERN.fullmatch(candidate) and candidate not in used:
                break
        else:
            raise IssueError("ID_GENERATION", "고유한 블록 ID를 만들지 못했습니다")
        used.add(candidate)
        issued.append(IssuedBlock(candidate, block.key))
    return Issue(problem=problem, blocks=tuple(issued), shuffle_attempts=attempts, used_fallback=not found)


# ------------------------------------------------------------------ views
def public_view(issue: Issue) -> dict[str, Any]:
    """진행 중 화면용 공개 데이터. 정답·해설·정답 코드·예상 출력·내부 key·허용 정답·ID 매핑을 넣지 않는다."""
    problem = issue.problem
    blocks = problem.block_map()
    return {
        "problem_id": problem.id,
        "difficulty": problem.difficulty,
        "topic": problem.topic,
        "title": problem.title,
        "description": problem.description,
        "blocks": [
            {"id": item.public_id, "indent": blocks[item.key].indent, "code": blocks[item.key].code}
            for item in issue.blocks
        ],
    }


def reveal_view(issue: Issue) -> dict[str, Any]:
    """종료된 세션의 결과 화면용 데이터(정답 공개). 진행 중 응답에 쓰지 않는다."""
    problem = issue.problem
    id_of = {item.key: item.public_id for item in issue.blocks}
    return {
        "solution": problem.solution,
        "expected_output": problem.expected_output,
        "explanation": problem.explanation,
        "answer_order": [id_of[key] for key in problem.answers[0]],
        "accepted_answer_count": len(problem.answers),
    }


# ------------------------------------------------------------------ judge
def validate_submission(issue: Issue, submitted: Any) -> tuple[str, ...]:
    """제출 형식과 발급 ID 집합을 검사한다. 통과하면 제출 순서를 튜플로 돌려준다."""
    if not isinstance(submitted, (list, tuple)):
        raise SubmissionError("INVALID_FORMAT", "NOT_A_LIST")
    if not 1 <= len(submitted) <= MAX_SUBMISSION_BLOCKS:
        raise SubmissionError("INVALID_FORMAT", "BAD_LENGTH")
    if not all(isinstance(item, str) and PUBLIC_ID_PATTERN.fullmatch(item) for item in submitted):
        raise SubmissionError("INVALID_FORMAT", "BAD_ID_FORMAT")
    issued = set(issue.public_ids())
    if len(submitted) != len(issued):
        raise SubmissionError("SUBMISSION_MISMATCH", "LENGTH_MISMATCH")
    if len(set(submitted)) != len(submitted):
        raise SubmissionError("SUBMISSION_MISMATCH", "DUPLICATE_ID")
    if set(submitted) != issued:
        raise SubmissionError("SUBMISSION_MISMATCH", "UNKNOWN_ID")
    return tuple(submitted)


def judge(issue: Issue, submitted: Any) -> Judgement:
    order = validate_submission(issue, submitted)
    key_of = {item.public_id: item.key for item in issue.blocks}
    blocks = issue.problem.block_map()
    canon = tuple(blocks[key_of[public_id]].canon for public_id in order)
    return Judgement(correct=canon in issue.problem.canonical_answers())


def assembled_code(issue: Issue, submitted: Sequence[str]) -> str:
    """결과 화면에서 사용자의 배열을 코드로 보여 줄 때 사용(검증된 제출만)."""
    order = validate_submission(issue, submitted)
    key_of = {item.public_id: item.key for item in issue.blocks}
    blocks = issue.problem.block_map()
    return assemble(blocks[key_of[public_id]] for public_id in order)


# ------------------------------------------------------------------ snapshot (다음 DB 단계 계약)
def problem_to_raw(problem: Problem) -> dict[str, Any]:
    return {
        "id": problem.id,
        "version": problem.version,
        "difficulty": problem.difficulty,
        "topic": problem.topic,
        "title": problem.title,
        "description": problem.description,
        "blocks": [{"key": b.key, "indent": b.indent, "code": b.code} for b in problem.blocks],
        "answers": [list(answer) for answer in problem.answers],
        "solution": problem.solution,
        "expected_output": problem.expected_output,
        "explanation": problem.explanation,
        "status": problem.status,
    }


def to_snapshot(issue: Issue) -> dict[str, Any]:
    """세션 불변 스냅샷(JSON 직렬화 가능, 서버 전용). 매번 새 객체를 만든다."""
    return {
        "snapshot_version": SNAPSHOT_VERSION,
        "content_hash": issue.problem.content_hash,
        "problem": problem_to_raw(issue.problem),
        "issued": [{"id": item.public_id, "key": item.key} for item in issue.blocks],
    }


def from_snapshot(snapshot: Any) -> Issue:
    """저장된 스냅샷으로 세션을 복원한다. 현재 문제 파일과 무관하게 스냅샷만으로 판정한다.

    문제 원본의 내용 해시와 발급 ID 구조를 확인해 손상·변조된 스냅샷은 거부한다(``ProblemBankError``).
    현재 주제 목록 같은 작성 규칙은 다시 적용하지 않는다(과거 세션 보호).
    """
    try:
        version = snapshot["snapshot_version"]
        if not isinstance(version, int) or isinstance(version, bool) or version != SNAPSHOT_VERSION:
            raise ValueError("snapshot_version")
        raw = snapshot["problem"]
        if not isinstance(raw, dict) or not isinstance(snapshot["content_hash"], str):
            raise ValueError("problem")
        pv = raw["version"]
        if (not isinstance(raw["id"], str) or not ID_PATTERN.fullmatch(raw["id"])
                or not isinstance(pv, int) or isinstance(pv, bool) or not 1 <= pv <= MAX_VERSION):
            raise ValueError("problem id/version")
        if content_hash(raw) != snapshot["content_hash"]:
            raise ValueError("content_hash")
        blocks = tuple(Block(b["key"], b["indent"], b["code"]) for b in raw["blocks"])
        answers = tuple(tuple(answer) for answer in raw["answers"])
        keys = {b.key for b in blocks}
        if len(keys) != len(blocks) or not answers or len(answers) > MAX_ANSWERS:
            raise ValueError("blocks/answers")
        if any(len(a) != len(blocks) or set(a) != keys for a in answers):
            raise ValueError("answers")
        problem = Problem(
            id=raw["id"], version=raw["version"], difficulty=raw["difficulty"], topic=raw["topic"],
            title=raw["title"], description=raw["description"], blocks=blocks, answers=answers,
            solution=raw["solution"], expected_output=raw["expected_output"], explanation=raw["explanation"],
            status=raw["status"], source="<snapshot>", content_hash=snapshot["content_hash"],
        )
        issued = tuple(IssuedBlock(item["id"], item["key"]) for item in snapshot["issued"])
        ids = [item.public_id for item in issued]
        if (sorted(item.key for item in issued) != sorted(keys) or len(set(ids)) != len(ids)
                or not all(isinstance(i, str) and PUBLIC_ID_PATTERN.fullmatch(i) for i in ids)):
            raise ValueError("issued")
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, RecursionError) as exc:
        raise ProblemBankError([f"스냅샷이 손상되었습니다: {exc}"]) from exc
    return Issue(problem=problem, blocks=issued, shuffle_attempts=0, used_fallback=False)
