"""Code Shuffle 문제 은행: 백엔드 전용 JSON 로딩, 정적 검증, 프로세스 캐시.

파일 구조: ``problems/{easy,normal,hard}/<주제>.json`` (파일 하나에 여러 문제)
최상위 형식: ``{"schema_version": 1, "problems": [ {...}, ... ]}``

검증 원칙
- 모든 오류를 모아 한 번에 보고한다(``ProblemBankError.errors``). 하나라도 있으면 은행 전체를 쓰지 않는다.
- 코드 문자열은 임의로 공백을 지우거나 바꾸지 않는다. 대신 탭·줄 끝 공백·CR 같은 모호한 입력은 거부한다.
- ``ast.parse`` 는 **문법만** 확인한다. 의미·출력값·빠진 복수 정답은 보장하지 않는다.
- 문제 코드는 실행하지 않는다.
- 잘못된 타입·값은 모두 ``ProblemBankError`` 로 보고한다(TypeError 등 내부 예외를 밖으로 내보내지 않는다).
- 모든 문자열은 PostgreSQL JSONB에 저장할 수 있어야 한다: NUL(U+0000)·짝 없는 서로게이트(U+D800~DFFF) 금지.
- JSON 파일은 중복 키와 비표준 숫자(NaN·Infinity)를 거부한다.
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
import re
import threading
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Iterable, Mapping

SCHEMA_VERSION = 1
PROBLEMS_DIR = Path(__file__).resolve().parent / "problems"

DIFFICULTIES = ("EASY", "NORMAL", "HARD")
DIFFICULTY_DIRS = {"EASY": "easy", "NORMAL": "normal", "HARD": "hard"}
BLOCK_RANGE = {"EASY": (3, 5), "NORMAL": (6, 9), "HARD": (10, 15)}
STATUSES = ("active", "retired")

# 학습 주제(문제 은행 확장 시 여기에 추가한다)
TOPICS = frozenset({
    "variables", "strings", "string-formatting", "lists", "tuples", "unpacking", "dicts", "sets",
    "conditionals", "loops", "functions", "scope", "comprehensions", "exceptions", "classes",
    "iterators", "generators", "recursion", "sorting", "closures", "decorators",
    "context-managers", "algorithms",
})

# 전체 문자열 일치(fullmatch)로만 검사한다. ``$`` 는 끝 줄바꿈을 허용하므로 쓰지 않는다.
ID_PATTERN = re.compile(r"pb-[0-9]{4}")
KEY_PATTERN = re.compile(r"[a-z][a-z0-9]{0,3}")
INDENT_UNIT = "    "

MAX_INDENT = 8
MAX_BLOCK_LINES = 6
MAX_BLOCK_CHARS = 240
MAX_ANSWERS = 8
MAX_TITLE = 80
MAX_DESCRIPTION = 600
MAX_EXPLANATION = 1500
MAX_EXPECTED_OUTPUT = 1000
MAX_PROBLEM_BYTES = 16_384
MAX_FILE_BYTES = 1_048_576
MAX_VERSION = 2_147_483_647  # PostgreSQL INTEGER 상한(python_block_runs.problem_version)
SIMILARITY_THRESHOLD = 0.8

REQUIRED_FIELDS = (
    "id", "version", "difficulty", "topic", "title", "description", "blocks", "answers",
    "solution", "expected_output", "explanation", "status",
)


class ProblemBankError(Exception):
    """문제 데이터 검증 실패. ``errors`` 에 위치(파일·문제 ID)와 이유를 모두 담는다."""

    def __init__(self, errors: Iterable[str]):
        self.errors = tuple(errors)
        super().__init__(f"문제 은행 검증 실패 {len(self.errors)}건")


@dataclass(frozen=True)
class Block:
    key: str
    indent: int
    code: str

    @property
    def canon(self) -> tuple[int, str]:
        """동일성 판정 기준: 명시된 들여쓰기 + 코드 문자열 그대로(공백을 지우지 않는다)."""
        return (self.indent, self.code)


@dataclass(frozen=True)
class Problem:
    id: str
    version: int
    difficulty: str
    topic: str
    title: str
    description: str
    blocks: tuple[Block, ...]
    answers: tuple[tuple[str, ...], ...]
    solution: str
    expected_output: str
    explanation: str
    status: str
    source: str
    content_hash: str

    @property
    def active(self) -> bool:
        return self.status == "active"

    def block_map(self) -> Mapping[str, Block]:
        return MappingProxyType({block.key: block for block in self.blocks})

    def canonical_answers(self) -> frozenset[tuple[tuple[int, str], ...]]:
        blocks = self.block_map()
        return frozenset(tuple(blocks[key].canon for key in answer) for answer in self.answers)


def assemble(blocks: Iterable[Block]) -> str:
    """블록을 순서대로 이어 붙인 코드. 블록 첫 줄은 indent 단계, 다음 줄은 그 기준 상대 들여쓰기."""
    lines: list[str] = []
    for block in blocks:
        prefix = INDENT_UNIT * block.indent
        lines.extend(prefix + line for line in block.code.split("\n"))
    return "\n".join(lines)


def distinct_arrangements(blocks: Iterable[Block]) -> int:
    """동일 블록을 같은 것으로 본 서로 다른 배열 수 n! / Π(m_i!). 순열을 생성하지 않는다."""
    counts = Counter(block.canon for block in blocks)
    total = math.factorial(sum(counts.values()))
    for count in counts.values():
        total //= math.factorial(count)
    return total


def content_hash(raw: Mapping[str, Any]) -> str:
    canonical = json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ validation
def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _fullmatch(pattern: re.Pattern[str], value: Any) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _member(value: Any, allowed: Iterable[str]) -> bool:
    """허용 문자열 집합 소속 여부. 해시 불가능한 값(list·dict)도 TypeError 없이 False."""
    return isinstance(value, str) and value in allowed


def _bad_text(value: str) -> str | None:
    """JSONB에 저장할 수 없는 문자를 찾는다(NUL, 짝 없는 서로게이트)."""
    if "\x00" in value:
        return "NUL(U+0000) 문자"
    if any("\ud800" <= char <= "\udfff" for char in value):
        return "잘못된 Unicode(짝 없는 서로게이트)"
    return None


def _scan_strings(errors: list[str], where: str, value: Any, path: str = "$") -> None:
    """문제 원본 안의 모든 문자열(키 포함)을 검사한다."""
    if isinstance(value, str):
        reason = _bad_text(value)
        if reason:
            errors.append(f"{where}: {path}에 {reason}를 쓸 수 없습니다")
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                errors.append(f"{where}: {path}의 키는 문자열이어야 합니다")
                continue
            _scan_strings(errors, where, key, f"{path}.<key>")
            _scan_strings(errors, where, item, f"{path}.{key[:20]}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _scan_strings(errors, where, item, f"{path}[{index}]")
    elif value is None or isinstance(value, (bool, int)):
        return
    elif isinstance(value, float):
        if not math.isfinite(value):
            errors.append(f"{where}: {path}에 NaN·Infinity를 쓸 수 없습니다")
    else:
        errors.append(f"{where}: {path}에 JSON으로 표현할 수 없는 값({type(value).__name__})이 있습니다")


def _text(errors: list[str], where: str, raw: Mapping[str, Any], name: str, limit: int,
          *, allow_newline: bool = True) -> str | None:
    value = raw.get(name)
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{where}: {name}는 비어 있지 않은 문자열이어야 합니다")
        return None
    if len(value) > limit:
        errors.append(f"{where}: {name} 길이 {len(value)} > {limit}")
    if "\r" in value or "\t" in value:
        errors.append(f"{where}: {name}에 CR/탭 문자를 쓸 수 없습니다")
    if not allow_newline and "\n" in value:
        errors.append(f"{where}: {name}는 한 줄이어야 합니다")
    return value


def _validate_block(errors: list[str], where: str, index: int, raw: Any) -> Block | None:
    at = f"{where}: blocks[{index}]"
    if not isinstance(raw, dict):
        errors.append(f"{at}: 객체여야 합니다")
        return None
    unknown = set(raw) - {"key", "indent", "code"}
    if unknown:
        errors.append(f"{at}: 알 수 없는 필드 {sorted(unknown)}")
    key, indent, code = raw.get("key"), raw.get("indent"), raw.get("code")
    ok = True
    if not _fullmatch(KEY_PATTERN, key):
        errors.append(f"{at}: key는 소문자로 시작하는 1~4자 영숫자여야 합니다")
        ok = False
    if not _is_int(indent) or not 0 <= indent <= MAX_INDENT:
        errors.append(f"{at}: indent는 0~{MAX_INDENT} 정수여야 합니다")
        ok = False
    if not isinstance(code, str) or not code.strip():
        errors.append(f"{at}: code는 비어 있지 않은 문자열이어야 합니다")
        return None
    if len(code) > MAX_BLOCK_CHARS:
        errors.append(f"{at}: code 길이 {len(code)} > {MAX_BLOCK_CHARS}")
        ok = False
    if "\t" in code or "\r" in code:
        errors.append(f"{at}: code에 탭/CR 문자를 쓸 수 없습니다(들여쓰기는 indent 필드로 지정)")
        ok = False
    lines = code.split("\n")
    if len(lines) > MAX_BLOCK_LINES:
        errors.append(f"{at}: 블록 줄 수 {len(lines)} > {MAX_BLOCK_LINES}")
        ok = False
    if lines[0] != lines[0].lstrip(" "):
        errors.append(f"{at}: 첫 줄 앞에 공백을 쓸 수 없습니다(indent 필드 사용)")
        ok = False
    for number, line in enumerate(lines, 1):
        if not line.strip():
            errors.append(f"{at}: {number}번째 줄이 비어 있습니다")
            ok = False
        elif line != line.rstrip():
            errors.append(f"{at}: {number}번째 줄 끝에 공백이 있습니다")
            ok = False
        elif number > 1 and (len(line) - len(line.lstrip(" "))) % len(INDENT_UNIT):
            errors.append(f"{at}: {number}번째 줄 상대 들여쓰기는 공백 4칸 단위여야 합니다")
            ok = False
    return Block(key, indent, code) if ok else None


def validate_problem(raw: Any, *, source: str = "<memory>", expected_difficulty: str | None = None) -> Problem:
    """문제 1개를 검증해 불변 ``Problem`` 으로 만든다. 실패 시 모든 이유를 담아 ``ProblemBankError``.

    예상하지 못한 타입 조합으로 내부 예외가 나더라도 ``ProblemBankError`` 로 바꿔 보고한다.
    """
    try:
        return _validate_problem(raw, source=source, expected_difficulty=expected_difficulty)
    except ProblemBankError:
        raise
    except (TypeError, ValueError, KeyError, AttributeError, IndexError, OverflowError, RecursionError) as exc:
        raise ProblemBankError([f"{source}: 문제 데이터 형식 오류({type(exc).__name__})"]) from exc


def _validate_problem(raw: Any, *, source: str, expected_difficulty: str | None) -> Problem:
    errors: list[str] = []
    if not isinstance(raw, dict):
        raise ProblemBankError([f"{source}: 문제는 객체여야 합니다"])
    pid = raw.get("id")
    where = f"{source}: {pid if _fullmatch(ID_PATTERN, pid) else '<id 형식 오류>'}"

    # JSONB 저장 가능성(NUL·서로게이트·비문자열 키·NaN)은 다른 검사보다 먼저 확인한다
    _scan_strings(errors, where, raw)
    if errors:
        raise ProblemBankError(errors)

    missing = [name for name in REQUIRED_FIELDS if name not in raw]
    if missing:
        errors.append(f"{where}: 필수 필드 누락 {missing}")
    unknown = set(raw) - set(REQUIRED_FIELDS)
    if unknown:
        errors.append(f"{where}: 알 수 없는 필드 {sorted(unknown)}")
    if missing:
        raise ProblemBankError(errors)

    if not _fullmatch(ID_PATTERN, pid):
        errors.append(f"{where}: id는 'pb-0000' 형식이어야 합니다")
    version = raw["version"]
    if not _is_int(version) or not 1 <= version <= MAX_VERSION:
        errors.append(f"{where}: version은 1 이상의 정수여야 합니다(최대 {MAX_VERSION})")
    difficulty = raw["difficulty"]
    if not _member(difficulty, DIFFICULTIES):
        errors.append(f"{where}: difficulty는 {DIFFICULTIES} 중 하나여야 합니다")
    elif expected_difficulty is not None and difficulty != expected_difficulty:
        errors.append(f"{where}: difficulty {difficulty}가 폴더 난이도 {expected_difficulty}와 다릅니다")
    topic = raw["topic"]
    if not _member(topic, TOPICS):
        errors.append(f"{where}: 허용되지 않은 topic {str(topic)[:40]!r}")
    status = raw["status"]
    if not _member(status, STATUSES):
        errors.append(f"{where}: status는 {STATUSES} 중 하나여야 합니다")

    title = _text(errors, where, raw, "title", MAX_TITLE, allow_newline=False)
    description = _text(errors, where, raw, "description", MAX_DESCRIPTION)
    explanation = _text(errors, where, raw, "explanation", MAX_EXPLANATION)
    expected_output = raw["expected_output"]
    if not isinstance(expected_output, str) or len(expected_output) > MAX_EXPECTED_OUTPUT:
        errors.append(f"{where}: expected_output은 {MAX_EXPECTED_OUTPUT}자 이하 문자열이어야 합니다")
    solution = raw["solution"]
    if not isinstance(solution, str) or not solution.strip():
        errors.append(f"{where}: solution은 비어 있지 않은 문자열이어야 합니다")
        solution = None

    size = len(json.dumps(raw, ensure_ascii=False).encode("utf-8"))
    if size > MAX_PROBLEM_BYTES:
        errors.append(f"{where}: 문제 데이터 {size}바이트 > {MAX_PROBLEM_BYTES}")

    # 블록
    raw_blocks = raw["blocks"]
    blocks: list[Block] = []
    blocks_ok = isinstance(raw_blocks, list)
    if not blocks_ok:
        errors.append(f"{where}: blocks는 배열이어야 합니다")
    else:
        for index, item in enumerate(raw_blocks):
            block = _validate_block(errors, where, index, item)
            if block is None:
                blocks_ok = False
            else:
                blocks.append(block)
        keys = [b.get("key") for b in raw_blocks if isinstance(b, dict)]
        duplicated = sorted({str(k) for k, n in Counter(map(str, keys)).items() if n > 1})
        if duplicated:
            errors.append(f"{where}: 블록 key 중복 {duplicated}")
            blocks_ok = False
        if _member(difficulty, BLOCK_RANGE):
            low, high = BLOCK_RANGE[difficulty]
            if not low <= len(raw_blocks) <= high:
                errors.append(f"{where}: {difficulty} 블록 수는 {low}~{high}개여야 합니다(현재 {len(raw_blocks)})")

    # 허용 정답 순서
    raw_answers = raw["answers"]
    answers: list[tuple[str, ...]] = []
    if not isinstance(raw_answers, list) or not raw_answers:
        errors.append(f"{where}: answers는 비어 있지 않은 배열이어야 합니다")
    elif len(raw_answers) > MAX_ANSWERS:
        errors.append(f"{where}: 허용 정답 {len(raw_answers)}개 > {MAX_ANSWERS}")
    elif blocks_ok:
        key_set = {block.key for block in blocks}
        for index, answer in enumerate(raw_answers):
            if (not isinstance(answer, list) or not all(isinstance(k, str) for k in answer)
                    or len(answer) != len(blocks) or set(answer) != key_set):
                errors.append(f"{where}: answers[{index}]는 모든 블록 key를 정확히 한 번씩 쓰는 순열이어야 합니다")
            else:
                answers.append(tuple(answer))

    problem: Problem | None = None
    if blocks_ok and answers and len(answers) == len(raw_answers):
        by_key = {block.key: block for block in blocks}
        canon_seen: dict[tuple, int] = {}
        for index, answer in enumerate(answers):
            canon = tuple(by_key[key].canon for key in answer)
            if canon in canon_seen:
                errors.append(f"{where}: answers[{index}]가 answers[{canon_seen[canon]}]와 같은 배열입니다"
                              "(동일 블록 교환은 자동 인정되므로 중복 등록하지 않습니다)")
            else:
                canon_seen[canon] = index
            code = assemble(by_key[key] for key in answer)
            try:
                ast.parse(code, filename=f"{pid}:answers[{index}]", mode="exec")
            except SyntaxError as exc:
                errors.append(f"{where}: answers[{index}] 조립 코드 문법 오류(line {exc.lineno}): {exc.msg}")
        if solution is not None and solution != assemble(by_key[key] for key in answers[0]):
            errors.append(f"{where}: solution이 answers[0] 순서로 조립한 코드와 다릅니다")
        if len({block.canon for block in blocks}) < 2:
            errors.append(f"{where}: 모든 블록이 같아 섞을 수 없습니다")
        elif distinct_arrangements(blocks) <= len(canon_seen):
            errors.append(f"{where}: 정답이 아닌 배열이 없어 출제할 수 없습니다")
        if not errors:
            problem = Problem(
                id=pid, version=version, difficulty=difficulty, topic=topic, title=title,
                description=description, blocks=tuple(blocks), answers=tuple(answers), solution=solution,
                expected_output=expected_output, explanation=explanation, status=status, source=source,
                content_hash=content_hash(raw),
            )
    if errors or problem is None:
        raise ProblemBankError(errors or [f"{where}: 문제를 구성하지 못했습니다"])
    return problem


# ------------------------------------------------------------------ JSON 파싱
class _DuplicateKey(ValueError):
    pass


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKey(key)
        result[key] = value
    return result


def _reject_constant(name: str) -> Any:
    raise ValueError(f"비표준 숫자 {name}")


def parse_bank_json(text: str) -> Any:
    """문제 은행 JSON 파싱: 중복 키·NaN·Infinity를 거부한다(표준 JSON만)."""
    return json.loads(text, object_pairs_hook=_reject_duplicate_keys, parse_constant=_reject_constant)


# ------------------------------------------------------------------ similarity
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)?|\S")


def _shingles(code: str, size: int = 3) -> frozenset[tuple[str, ...]]:
    tokens = ["0" if token[0].isdigit() else token for token in _TOKEN.findall(code)]
    if len(tokens) < size:
        return frozenset({tuple(tokens)})
    return frozenset(tuple(tokens[i:i + size]) for i in range(len(tokens) - size + 1))


def similar_pairs(problems: Iterable[Problem], threshold: float = SIMILARITY_THRESHOLD) -> list[tuple[str, str, float]]:
    """숫자만 다른 코드 등 토큰 3-gram Jaccard 유사도가 threshold 이상인 문제 쌍(작성 도구용, O(N²))."""
    items = [(problem.id, _shingles(problem.solution)) for problem in problems]
    pairs = []
    for i, (left_id, left) in enumerate(items):
        for right_id, right in items[i + 1:]:
            union = len(left | right)
            score = len(left & right) / union if union else 1.0
            if score >= threshold:
                pairs.append((left_id, right_id, round(score, 3)))
    return pairs


# ------------------------------------------------------------------ bank
@dataclass(frozen=True)
class ProblemBank:
    problems: Mapping[str, Problem]
    files: tuple[str, ...]

    def get(self, problem_id: str) -> Problem | None:
        return self.problems.get(problem_id)

    def active(self, difficulty: str) -> tuple[Problem, ...]:
        """출제 후보(retired 제외). 문제 ID 순으로 정렬한다."""
        return tuple(p for p in sorted(self.problems.values(), key=lambda p: p.id)
                     if p.active and p.difficulty == difficulty)

    def counts(self) -> dict[str, int]:
        return {difficulty: len(self.active(difficulty)) for difficulty in DIFFICULTIES}


def _read_file(path: Path, root: Path, errors: list[str]) -> list[Any]:
    name = path.relative_to(root).as_posix()
    try:
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            errors.append(f"{name}: 파일 크기 {size} > {MAX_FILE_BYTES}")
            return []
        data = parse_bank_json(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError:
        errors.append(f"{name}: UTF-8 파일이 아닙니다")
        return []
    except json.JSONDecodeError as exc:
        errors.append(f"{name}: JSON 파싱 오류 line {exc.lineno} col {exc.colno}: {exc.msg}")
        return []
    except _DuplicateKey as exc:
        errors.append(f"{name}: JSON 중복 키 {str(exc)[:40]!r}")
        return []
    except (ValueError, RecursionError) as exc:
        errors.append(f"{name}: JSON 형식 오류({str(exc)[:60] or type(exc).__name__})")
        return []
    if not isinstance(data, dict) or set(data) != {"schema_version", "problems"}:
        errors.append(f"{name}: 최상위는 schema_version·problems 두 필드만 가진 객체여야 합니다")
        return []
    if not _is_int(data["schema_version"]) or data["schema_version"] != SCHEMA_VERSION:
        errors.append(f"{name}: 지원하지 않는 schema_version {repr(data['schema_version'])[:20]}"
                      f"(정수 {SCHEMA_VERSION}만 허용)")
        return []
    if not isinstance(data["problems"], list) or not data["problems"]:
        errors.append(f"{name}: problems는 비어 있지 않은 배열이어야 합니다")
        return []
    return data["problems"]


def load_bank(root: Path | str = PROBLEMS_DIR) -> ProblemBank:
    """``root/{easy,normal,hard}/*.json`` 을 모두 검증해 불변 은행을 만든다. 오류가 하나라도 있으면 예외."""
    root = Path(root)
    errors: list[str] = []
    problems: dict[str, Problem] = {}
    solutions: dict[str, str] = {}
    files: list[str] = []
    if not root.is_dir():
        raise ProblemBankError([f"{root}: 문제 폴더가 없습니다"])
    unexpected = sorted(p.name for p in root.iterdir() if p.is_dir() and p.name not in DIFFICULTY_DIRS.values())
    if unexpected:
        errors.append(f"알 수 없는 난이도 폴더 {unexpected}")
    for difficulty, folder in DIFFICULTY_DIRS.items():
        for path in sorted((root / folder).glob("*.json")):
            name = path.relative_to(root).as_posix()
            files.append(name)
            for raw in _read_file(path, root, errors):
                try:
                    problem = validate_problem(raw, source=name, expected_difficulty=difficulty)
                except ProblemBankError as exc:
                    errors.extend(exc.errors)
                    continue
                if problem.id in problems:
                    errors.append(f"{name}: 문제 ID {problem.id} 중복(처음 정의: {problems[problem.id].source})")
                    continue
                if problem.solution in solutions:
                    errors.append(f"{name}: {problem.id} 정답 코드가 {solutions[problem.solution]}와 같습니다")
                    continue
                problems[problem.id] = problem
                solutions[problem.solution] = problem.id
    if not files:
        errors.append(f"{root}: 문제 파일이 없습니다")
    if errors:
        raise ProblemBankError(errors)
    return ProblemBank(problems=MappingProxyType(dict(sorted(problems.items()))), files=tuple(files))


_CACHE: ProblemBank | None = None
_CACHE_LOCK = threading.Lock()


def get_bank() -> ProblemBank:
    """기본 문제 폴더를 프로세스당 한 번 검증·로딩한다. 검증 실패는 캐시하지 않고 매번 예외로 알린다."""
    global _CACHE
    if _CACHE is None:
        with _CACHE_LOCK:
            if _CACHE is None:
                _CACHE = load_bank(PROBLEMS_DIR)
    return _CACHE


def clear_cache() -> None:
    global _CACHE
    with _CACHE_LOCK:
        _CACHE = None
