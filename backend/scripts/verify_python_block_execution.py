"""Code Shuffle 문제 은행 실행 검증 (개발 전용. 제품 서비스에서 쓰지 않는다. DB·네트워크 불필요).

validate_python_block_problems.py(정적 검증)가 확인하지 못하는 두 가지를 확인한다.
1. 등록된 모든 정답 배열을 실제로 실행한 출력이 expected_output과 같은가(새 프로세스에서 반복해 결정성도 확인)
2. 등록하지 않았는데 같은 출력을 내는 다른 배열이 있는가

안전 장치 (직접 작성하고 검토한 문제 코드만 대상으로 한다. 신뢰할 수 없는 코드를 위한 샌드박스가 아니다)
- 실행 전 AST 검사: 허용한 모듈·내장 함수·특수 속성만 통과한다. 하나라도 어기면 실행하지 않는다.
- 별도 프로세스: ``python -I -S -B``, 빈 작업 폴더, 비밀값이 없는 최소 환경변수
- 제한된 ``__builtins__``: open·input·eval·exec·compile 등이 없다.
- 감사 훅: 문제 코드가 도는 동안 파일·소켓·프로세스·새 모듈 로드 등 허용하지 않은 이벤트를 모두 거부한다.
- 실행 줄 수·출력 크기·재귀 깊이 제한, 부모 프로세스의 시간 제한

대체 배열 탐색
- 배열을 앞에서부터 만들며 놓을 수 없는 자리를 잘라 낸다. 자르는 이유는 두 가지이며 서로 다른 뜻이다.
  문법(CUT_SYNTAX): 파이썬이 실행을 거부한다(들여쓰기, else·except 짝, 닫히지 않은 try, 데코레이터 다음 줄).
  의미(MEANING): 파이썬은 받아들이지만 정답으로 보지 않는다. 도달할 수 없는 줄, 한 번에 두 단계 들여쓴 줄,
  함수 안에서 앞에 정의가 없는 이름을 쓰는 줄이다. 출력은 예상과 같을 수 있다.
- 최상위 문장이 끝날 때마다 앞부분을 실행해 오류가 나거나 출력이 어긋나면 버린다.
- 시간 안에 끝나면 ``exhaustive``. 두 규칙으로 잘라 낸 배열을 뺀 나머지를 모두 확인했다는 뜻이며,
  모든 순열의 의미를 검증했다는 뜻이 아니다. 시간을 넘으면 ``limited``: 등록 정답에서 이어진 구간 하나를 옮기는 변화를
  새 정답이 나오지 않을 때까지 반복한다(그마저 시간을 넘으면 ``limited-partial``).
- 같은 출력을 낸 배열은 줄별 실행 횟수, 속한 머리글, 마지막 전역 변수까지 정답과 같으면 ``equivalent``(정답 등록 대상),
  출력만 같으면 ``ambiguous``(입력값이나 문제를 고쳐야 하는 대상)로 구분한다.

규칙 감사(``--audit``)
- 의미 규칙을 끄고 문법 규칙만으로 다시 찾는다. 의미 규칙이 잘라 냈는데 출력이 같은 배열을 ``excluded``로 이유와 함께 남긴다.
  시간 안에 끝나면 ``full``, 넘으면 등록 정답에서 이어진 구간 하나를 한 번 옮긴 배열만 본 ``moves``이다.
- 사람이 검토해 REVIEWED에 이유를 적은 배열만 통과한다. 새로 나온 배열은 실패(EXCLUDED)로 알린다.

사용: 프로젝트 루트에서
  python -m backend.scripts.verify_python_block_execution [--root 폴더] [--ids pb-0031 ...] [--budget 초] [--json 파일]
  --audit 초를 주면 규칙 감사도 한다(기본 5초, 0이면 하지 않는다).
종료 코드: 0 통과, 1 문제 있음
"""
from __future__ import annotations

import argparse
import ast
import builtins
import collections
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import tokenize
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

UNIT = "    "
FILENAME = "<problem>"
MAX_OUTPUT = 4000
MAX_STEPS = 60_000
RECURSION_LIMIT = 400
MAX_CANDIDATES = 40
NEIGHBOUR_SECONDS = 60
WATCHDOG_SECONDS = 120  # 탐색 시간과 별개로 한 문제가 멈췄다고 보는 추가 시간

ALLOWED_MODULES = frozenset({
    "math", "functools", "itertools", "collections", "contextlib", "operator", "string", "re", "abc", "bisect",
    "heapq", "dataclasses", "enum", "statistics", "fractions", "decimal", "copy", "json",
})
ALLOWED_BUILTINS = frozenset({
    "abs", "all", "any", "bin", "bool", "bytes", "callable", "chr", "classmethod", "complex", "dict", "divmod",
    "enumerate", "filter", "float", "format", "frozenset", "getattr", "hasattr", "hex", "int", "isinstance",
    "issubclass", "iter", "len", "list", "map", "max", "min", "next", "object", "oct", "ord", "pow", "print",
    "property", "range", "repr", "reversed", "round", "set", "setattr", "slice", "sorted", "staticmethod", "str",
    "sum", "super", "tuple", "type", "zip", "NotImplemented", "__build_class__",
    "ArithmeticError", "AssertionError", "AttributeError", "Exception", "IndexError", "KeyError", "LookupError",
    "NameError", "NotImplementedError", "OverflowError", "RecursionError", "RuntimeError", "StopIteration",
    "TypeError", "ValueError", "ZeroDivisionError",
})
# 특수 메서드를 정의하는 것은 자유롭지만, 속성으로 꺼내 쓰는 것은 아래만 허용한다
ALLOWED_DUNDER_ATTRIBUTES = frozenset({
    "__init__", "__name__", "__class__", "__doc__", "__wrapped__", "__next__", "__iter__", "__enter__", "__exit__",
    "__str__", "__repr__", "__eq__", "__len__", "__setitem__", "__getitem__", "__contains__", "__missing__",
})
ENDLESS = frozenset({"count", "cycle", "repeat"})  # 끝없는 반복자는 줄 수 제한으로 멈출 수 없다

# 출력은 같지만 문제에서 요구한 처리와 달라 정답이 아니라고 사람이 검토한 배열. 문제 ID → {배열: 이유}
REVIEWED: dict[str, dict[str, str]] = {
    "pb-0022": {
        "a b c d e f g j h i":
            "남은 값을 rest에 받아 출력한 뒤 다시 소비하라는 순서와 다름(rest가 빈 리스트가 됨)",
    },
    "pb-0071": {
        "a b c f d e g h":
            "return None이 return a / b 뒤에 있어 실행되지 않음. None을 돌려주는 처리가 except에 없음",
    },
    "pb-0090": {
        "a b c e f g d h i j k l m":
            "return self가 __exit__으로 가서 예외 종류를 확인하는 return이 실행되지 않음. 모든 예외를 막게 됨",
        "a b c e f g h d i j k l m":
            "return self가 __exit__의 return 뒤에 있어 실행되지 않음. __enter__가 자신을 돌려주지 않음",
        "a e f g d h b c i j k l m":
            "return self가 __exit__으로 가서 예외 종류를 확인하는 return이 실행되지 않음. 모든 예외를 막게 됨",
        "a e f g h d b c i j k l m":
            "return self가 __exit__의 return 뒤에 있어 실행되지 않음. __enter__가 자신을 돌려주지 않음",
    },
    "pb-0097": {
        "a d e f g h i b c j k":
            "n이 1 이하인지 확인하는 두 블록이 return now 뒤에 있어 실행되지 않음",
    },
    "pb-0919": {
        "a b c e f g h i d j k":
            "return func가 run 안에 있어 실행되지 않음. 데코레이터가 함수를 돌려주지 않아 add와 greet가 None이 됨",
        "a b c e g h i d j f k":
            "return func가 run 안에 있어 실행되지 않음. 데코레이터가 함수를 돌려주지 않아 add와 greet가 None이 됨",
        "g h i d j a b c e f k":
            "return func가 run 안에 있어 실행되지 않음. 데코레이터가 함수를 돌려주지 않아 add와 greet가 None이 됨",
    },
    "pb-0945": {
        "a b c d e f h i j k m l g n":
            "raise가 바깥 except로 가서 실행되지 않음. 예외를 다시 일으키지 않고 첫 구역에서 막음",
    },
}


# ------------------------------------------------------------------ 정적 안전 검사
def _bound_names(tree: ast.AST) -> set[str]:
    bound: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            bound.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            bound.update(alias.asname or alias.name for alias in node.names)
    return bound


def unsafe_reasons(code: str) -> list[str]:
    """실행하기 전에 허용하지 않은 구문을 찾는다. 빈 목록일 때만 실행한다."""
    reasons: list[str] = []
    tree = ast.parse(code)
    bound = _bound_names(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            reasons += [f"모듈 {a.name}" for a in node.names if a.name not in ALLOWED_MODULES]
        elif isinstance(node, ast.ImportFrom):
            if node.level or node.module not in ALLOWED_MODULES:
                reasons.append(f"모듈 {node.module}")
            reasons += [f"{node.module}.{a.name}" for a in node.names
                        if a.name.startswith("_") or a.name == "*" or a.name in ENDLESS]
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr not in ALLOWED_DUNDER_ATTRIBUTES:
                reasons.append(f"속성 {node.attr}")
            if isinstance(node.value, ast.Name) and node.value.id == "itertools" and node.attr in ENDLESS:
                reasons.append(f"itertools.{node.attr}")
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id not in bound and node.id not in ALLOWED_BUILTINS:
                reasons.append(f"이름 {node.id}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and "__" in node.value:
            reasons.append("밑줄 두 개가 든 문자열")
        elif isinstance(node, (ast.AsyncFunctionDef, ast.AsyncFor, ast.AsyncWith, ast.Await)):
            reasons.append("비동기 구문")
    return sorted(set(reasons))


# ------------------------------------------------------------------ 실행기 (작업 프로세스 안에서만 사용)
class _Stop(BaseException):
    """제한 초과나 허용하지 않은 동작. 문제 코드의 ``except Exception`` 에 잡히지 않는다."""


_guard = {"on": False}
_SAFE_EVENTS = frozenset({
    "exec", "compile", "object.__getattr__", "object.__setattr__", "object.__delattr__", "code.__new__",
    "function.__new__", "sys._getframe", "sys._getframemodulename", "sys.settrace", "sys.unraisablehook",
})


def _audit(event, _args):
    if _guard["on"] and event not in _SAFE_EVENTS:
        raise _Stop(f"차단: {event}")


def _limited_import(name, _globals=None, _locals=None, _fromlist=(), level=0):
    if level or name not in ALLOWED_MODULES:
        raise _Stop(f"차단: import {name}")
    return sys.modules[name]


class _Discard(io.TextIOBase):
    """실행이 끝난 뒤 늦게 정리된 객체의 출력이 결과 통로에 섞이지 않게 버린다."""
    def write(self, text):
        return len(text)


class _Output(io.StringIO):
    def write(self, text):
        if self.tell() + len(text) > MAX_OUTPUT:
            raise _Stop("출력 초과")
        return super().write(text)


def _safe_builtins():
    table = {name: getattr(builtins, name) for name in ALLOWED_BUILTINS}
    table["__import__"] = _limited_import
    return table


def _simple(value, depth=0):
    """마지막 전역 변수를 비교할 수 있는 글자로 바꾼다. 주소가 나오는 객체는 종류만 남긴다."""
    if isinstance(value, (int, float, str, type(None), complex, range, bytes)):
        return repr(value)
    if depth < 4 and isinstance(value, (list, tuple, collections.deque)):
        return type(value).__name__ + repr([_simple(v, depth + 1) for v in value])
    if depth < 4 and isinstance(value, (set, frozenset)):
        return type(value).__name__ + repr(sorted(_simple(v, depth + 1) for v in value))
    if depth < 4 and isinstance(value, dict):
        return type(value).__name__ + repr([(_simple(k, depth + 1), _simple(v, depth + 1)) for k, v in value.items()])
    return f"<{type(value).__name__}>"


def run_code(code: str, max_steps: int = MAX_STEPS, cleanup: bool = True):
    """(오류 또는 None, 출력, 줄별 실행 횟수, 마지막 전역 변수)를 돌려준다.

    출력에는 프로그램이 끝나며 객체가 정리될 때 나오는 글(예: 멈춰 있던 제너레이터의 finally)도 포함한다.
    cleanup이 False면 그 글을 뺀다. 뒤에 줄이 더 이어질 앞부분을 실행할 때는 아직 정리할 때가 아니기 때문이다.
    """
    try:
        compiled = compile(code, FILENAME, "exec")
    except (SyntaxError, ValueError):
        return "SyntaxError", "", Counter(), {}
    counts: Counter = Counter()
    steps = 0

    def local(frame, event, _arg):
        nonlocal steps
        if event == "line":
            steps += 1
            if steps > max_steps:
                raise _Stop("실행 줄 수 초과")
            counts[frame.f_lineno] += 1
        return local

    def tracer(frame, _event, _arg):
        return local if frame.f_code.co_filename == FILENAME else None

    out = _Output()
    space = {"__builtins__": _safe_builtins(), "__name__": "__main__"}
    before, sys.stdout = sys.stdout, out
    error, state, printed = None, {}, None
    _guard["on"] = True
    try:
        sys.settrace(tracer)
        exec(compiled, space)  # noqa: S102 - unsafe_reasons를 통과한 코드의 블록만 실행한다
        state = {k: _simple(v) for k, v in space.items() if not k.startswith("__")}
    except _Stop as exc:
        error = str(exc)
    except Exception as exc:  # noqa: BLE001 - 오류 종류만 기록한다
        error = type(exc).__name__
    finally:
        printed = out.getvalue()
        for name in [name for name in space if name != "__builtins__"]:
            space.pop(name, None)  # 정리 코드도 같은 제한과 출력 안에서 돌게 한다
        sys.settrace(None)
        _guard["on"] = False
        sys.stdout = before
    return error, out.getvalue() if cleanup else printed, counts, state


# ------------------------------------------------------------------ 블록 분석
CLAUSES = {
    "elif": ("if", "elif"), "else": ("if", "elif", "for", "while", "except"),
    "except": ("try", "except"), "finally": ("try", "except", "else-try"),
}
_SKIP = {tokenize.NL, tokenize.COMMENT, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER}


class Piece:
    """탐색에 필요한 블록 하나의 정적 정보."""

    def __init__(self, indent: int, code: str):
        self.indent, self.code = indent, code
        rows = code.split("\n")
        self.lines = len(rows)
        self.text = "\n".join(UNIT * indent + row for row in rows)
        # 논리적 줄마다 (상대 단계, 첫 단어). 괄호로 이어진 줄은 한 문장으로 본다.
        self.levels: list[tuple[int, str]] = []
        start, last = True, ""
        for token in tokenize.generate_tokens(io.StringIO(code + "\n").readline):
            if token.type == tokenize.NEWLINE:
                start = True
            elif token.type not in _SKIP:
                if start:
                    self.levels.append((token.start[1] // 4, token.string))
                    start = False
                last = token.string
        first, self.last_word = self.levels[0][1], self.levels[-1][1]
        self.opens = last == ":"
        self.clause = first if first in CLAUSES else None
        self.first_word = first
        self.decorator = self.last_word == "@"
        self.ends = self.last_word in ("return", "raise", "break", "continue")
        self.last_indent = indent + self.levels[-1][0]
        self._names()

    def _tree(self):
        text = self.code
        if self.opens:
            text += "\n" + UNIT * (self.levels[-1][0] + 1) + "pass"
        elif self.decorator:
            text += "\ndef _():\n    pass"
        if self.clause:
            text = ("if 1:\n    pass\n" if self.clause in ("else", "elif") else "try:\n    pass\n") + text
        try:
            return ast.parse(text)
        except SyntaxError:  # 짝이 되는 except·finally가 다른 블록에 있는 try
            return ast.parse(text + "\n" + UNIT * self.levels[-1][0] + "finally:\n" + UNIT * (self.levels[-1][0] + 1) + "pass")

    def _names(self):
        tree = self._tree()
        loads, self.stores, self.params, self.declared, first_reads = set(), set(), set(), set(), set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                (loads if isinstance(node.ctx, ast.Load) else self.stores).add(node.id)
            elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                self.stores.add(node.name)
            elif isinstance(node, ast.arg):
                self.params.add(node.arg)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                self.stores.add(node.name)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                self.stores.update((a.asname or a.name).split(".")[0] for a in node.names)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                self.declared.update(node.names)
            if self.lines == 1 and isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
                first_reads.add(node.target.id)  # x += 1 은 x를 먼저 읽는다
            elif self.lines == 1 and isinstance(node, ast.Assign):
                stack, reads = [node.value], set()
                while stack:
                    item = stack.pop()
                    if isinstance(item, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                        continue
                    if isinstance(item, ast.Name):
                        reads.add(item.id)
                    stack.extend(ast.iter_child_nodes(item))
                first_reads |= reads & {n.id for t in node.targets for n in ast.walk(t) if isinstance(n, ast.Name)}
        self.needs = ((loads - self.stores - self.params) | first_reads) - set(dir(builtins))
        self.def_level = next((level for level, word in self.levels if word == "def"), None)
        self.class_level = next((level for level, word in self.levels if word == "class"), None)


# 배열을 잘라 낸 이유. CUT_SYNTAX는 파이썬이 거부하는 배열, MEANING은 실행되지만 정답으로 보지 않는 배열이다.
CUT_SYNTAX = "syntax"
MEANING = {
    "unreachable": "return·raise·break·continue 뒤에 도달할 수 없는 블록이 있음",
    "indent": "머리글보다 두 단계 이상 깊게 들여쓴 블록이 바로 이어짐",
    "name": "함수 안에서 앞에 정의가 없는 이름을 씀",
}

# 탐색 상태: (마지막 단계, 머리글인가, return 등으로 끝났나, 단계별 문장 종류, 함수·클래스 범위, 데코레이터인가)
START = (None, False, False, (), (), False)


class Search:
    def __init__(self, problem, budget: float, meaning: bool = True):
        self.meaning = meaning  # False면 문법 규칙만 쓴다(규칙 감사)
        self.cuts: Counter = Counter()  # 이유별로 가지를 자른 횟수(배열 수가 아니다)
        self.expected = problem["expected_output"].rstrip("\n")
        distinct: dict[tuple[int, str], int] = {}
        self.kind = [distinct.setdefault((b["indent"], b["code"]), len(distinct)) for b in problem["blocks"]]
        self.pieces = [Piece(indent, code) for indent, code in distinct]
        self.size = len(self.kind)
        self.left = [self.kind.count(k) for k in range(len(self.pieces))]
        self.deadline = time.monotonic() + budget
        self.max_steps = MAX_STEPS
        self.runs = 0
        self.complete = True
        self.found: list[tuple[int, ...]] = []
        # 최상위 반복문·조건문 안의 대입은 전역 변수가 된다
        nested = any(p.indent == 0 and p.opens and p.last_word not in ("def", "class") for p in self.pieces)
        self.globals = {n for p in self.pieces if p.indent == 0 or nested for n in p.stores} \
            | {n for p in self.pieces for n in p.declared}
        self.inner = {n for p in self.pieces if p.indent >= 1 for n in p.stores}

    def text(self, order):
        return "\n".join(self.pieces[k].text for k in order)

    def signature(self, order, counts):
        """줄별 실행 횟수와 각 블록이 속한 머리글 경로. 메서드가 다른 클래스로 옮겨진 배열을 구분한다."""
        lines: Counter = Counter()
        line = 0
        parents: list[tuple[int, int]] = []
        for k in order:
            piece = self.pieces[k]
            chain = [parent for parent in parents if parent[0] == piece.indent] if piece.clause else []
            parents = [parent for parent in parents if parent[0] < piece.indent]
            lines[(k, tuple(kind for _, kind in parents), tuple(kind for _, kind in chain[-1:]))] += 1
            if piece.opens:
                parents.append((piece.indent, k))
            for offset in range(self.pieces[k].lines):
                line += 1
                if counts.get(line):
                    lines[(k, offset)] += counts[line]
        return lines

    def cut(self, reason):
        """이 자리를 잘라 낸다. 의미 규칙을 끈 감사에서는 문법 이유만 자른다."""
        if reason != CUT_SYNTAX and not self.meaning:
            return False
        self.cuts[reason] += 1
        return True

    def step(self, state, k):
        """state 뒤에 블록 k를 놓은 새 상태. 문법 규칙이나 의미 규칙에 걸리면 None."""
        last, opened, ended, kinds, scopes, decorated = state
        piece = self.pieces[k]
        at = piece.indent
        if last is None:
            bad = at > 0
        elif opened:
            bad = at <= last
        else:  # 닫힌 단계로만 돌아갈 수 있다. 건너뛴 단계(None)로 돌아가면 들여쓰기 오류다
            bad = at > last or kinds[at] is None
        if decorated and (at != last or piece.first_word not in ("def", "class", "@")):
            bad = True
        if any(kind == "try" for kind in kinds[at + 1:]):
            bad = True  # except·finally 없이 try를 닫을 수 없다
        current = kinds[at] if at < len(kinds) and not opened else None
        if piece.clause:
            bad = bad or current not in CLAUSES[piece.clause]
        elif current == "try":
            bad = True
        if bad:
            self.cut(CUT_SYNTAX)
            return None
        if opened and at > last + 1 and self.cut("indent"):
            return None
        if ended and at == last and self.cut("unreachable"):
            return None
        kinds = list(kinds[:at]) + [None] * (at - len(kinds))
        for number, (level, word) in enumerate(piece.levels):
            level += at
            before = current if number == 0 else (kinds[level] if level < len(kinds) else None)
            kinds = kinds[:level] + [None] * (level - len(kinds))
            kinds.append("else-try" if word == "else" and before == "except" else word)

        scopes = tuple(scope for scope in scopes if scope[0] < at)
        functions = [scope for scope in scopes if scope[1] == "def"]
        if functions:
            visible = frozenset().union(*(scope[2] for scope in functions))
            for name in piece.needs - visible - self.globals:
                if (len(functions) < 2 or name not in self.inner) and self.cut("name"):
                    return None
            if scopes[-1][1] == "def":
                level, kind, names = scopes[-1]
                scopes = scopes[:-1] + ((level, kind, names | piece.stores | piece.declared),)
        if piece.def_level is not None:
            scopes += ((at + piece.def_level, "def", frozenset(piece.params | piece.stores)),)
        elif piece.class_level is not None:
            scopes += ((at + piece.class_level, "class", frozenset()),)
        return piece.last_indent, piece.opens, piece.ends, tuple(kinds), scopes, piece.decorator

    @staticmethod
    def finished(state):
        return not state[1] and not state[5] and "try" not in state[3]

    def run(self, order, cleanup=True):
        self.runs += 1
        error, out, _, _ = run_code(self.text(order), self.max_steps, cleanup)
        return error, out

    def matches(self, order):
        error, out = self.run(order)
        return error is None and out.rstrip("\n") == self.expected

    def prefix_ok(self, order):
        error, out = self.run(order, cleanup=False)
        return error is None and (self.expected + "\n").startswith(out)

    def dfs(self, order, state):
        if time.monotonic() > self.deadline or len(self.found) >= MAX_CANDIDATES:
            self.complete = False
            return
        if len(order) == self.size:
            if self.finished(state) and self.matches(order):
                self.found.append(tuple(order))
            return
        verified = None  # 최상위 문장이 끝난 지점에서만, 필요할 때 한 번 확인한다
        for k, piece in enumerate(self.pieces):
            if not self.left[k]:
                continue
            following = self.step(state, k)
            if following is None:
                continue
            if order and piece.indent == 0 and not piece.clause and not state[5]:
                if verified is None:
                    verified = self.prefix_ok(order)
                if not verified:
                    continue
            self.left[k] -= 1
            order.append(k)
            self.dfs(order, following)
            order.pop()
            self.left[k] += 1

    def neighbours(self, seeds, repeat=True):
        """이어진 구간 하나를 옮기는 변화를 새 정답이 없을 때까지 반복한다. (정답 집합, 끝까지 확인했는가)

        repeat이 False면 seeds에서 한 번만 옮긴다.
        """
        known, queue, seen = set(seeds), list(seeds), set(seeds)
        limit = time.monotonic() + NEIGHBOUR_SECONDS
        while queue:
            order = queue.pop()
            for i in range(self.size):
                for j in range(i + 1, self.size + 1):
                    part, rest = order[i:j], order[:i] + order[j:]
                    for place in range(len(rest) + 1):
                        new = rest[:place] + part + rest[place:]
                        if new in seen:
                            continue
                        seen.add(new)
                        if time.monotonic() > limit or len(known) > MAX_CANDIDATES:
                            return known, False
                        state = self.replay(new)
                        if state is not None and self.finished(state) and self.matches(new):
                            known.add(new)
                            if repeat:
                                queue.append(new)
        return known, True

    def replay(self, order):
        state = START
        for k in order:
            state = self.step(state, k)
            if state is None:
                return None
        return state


def keys_of(search, keys, order):
    """탐색에 쓰는 종류 번호 배열을 블록 key 배열로 바꾼다. 같은 블록은 앞의 key부터 쓴다."""
    pools: dict[int, list[str]] = {}
    for key, k in zip(keys, search.kind):
        pools.setdefault(k, []).append(key)
    return [pools[k].pop(0) for k in order]


def excluded_by_meaning(problem, strict: Search, registered, seconds: float):
    """의미 규칙이 잘라 낸 배열 가운데 출력이 같은 것. (범위, 실행 수, [배열·이유])"""
    loose = Search(problem, seconds, meaning=False)
    loose.max_steps = strict.max_steps
    loose.dfs([], START)
    found, scope = set(loose.found), "full"
    if not loose.complete:
        extra, finished = loose.neighbours(registered, repeat=False)
        found |= extra
        scope = "moves" if finished else "moves-partial"
    rows = []
    for order in sorted(found):
        strict.cuts.clear()
        if strict.replay(order) is None:
            rows.append({"order": keys_of(strict, [b["key"] for b in problem["blocks"]], order), "why": next(iter(strict.cuts))})
    return scope, loose.runs, rows


def analyse(problem, budget: float, audit: float = 0):
    """문제 하나의 실행 검증 결과(직렬화 가능한 dict)."""
    result = {"id": problem["id"], "problems": [], "status": "exhaustive", "runs": 0, "equivalent": [], "ambiguous": [],
              "unused": [], "varied": [], "cuts": {}, "audit": "none", "audit_runs": 0, "excluded": []}
    reasons = unsafe_reasons(problem["solution"])
    if reasons:
        return result | {"problems": ["실행하지 않음: " + ", ".join(reasons)], "status": "unsafe"}
    search = Search(problem, budget)
    keys = [b["key"] for b in problem["blocks"]]
    registered: list[tuple[int, ...]] = []
    base = None
    for answer in problem["answers"]:
        order = tuple(search.kind[keys.index(key)] for key in answer)
        registered.append(order)
        error, out, counts, state = run_code(search.text(order))
        trace = (search.signature(order, counts), state)
        name = " ".join(answer)
        if base is None:
            base, result["actual"], steps = trace, out.rstrip("\n"), sum(counts.values())
        if error:
            result["problems"].append(f"정답 {name}: 실행 오류 {error}")
        elif out.rstrip("\n") != search.expected:
            result["problems"].append(f"정답 {name}: 출력 불일치 {out!r}")
        elif search.replay(order) is None:
            result["problems"].append(f"정답 {name}: 탐색 규칙이 정답을 거부함(도구 결함)")
        elif trace != base:
            result["varied"].append(name)  # 처리 과정이 달라도 작성자가 정답으로 등록한 배열(예: 조건 검사 순서)
    if result["problems"]:
        return result | {"status": "failed"}
    executed = {key[0] for key in base[0] if len(key) == 2}
    result["unused"] = [search.pieces[k].text for k in range(len(search.pieces))
                        if k not in executed and search.pieces[k].last_word not in ("else", "finally", "try", "nonlocal", "global")]
    if budget <= 0:
        return result | {"status": "answers-only"}

    search.max_steps = min(MAX_STEPS, steps * 5 + 200)
    search.dfs([], START)
    known = set(search.found) | set(registered)
    if not search.complete:
        extra, finished = search.neighbours(registered)
        known |= extra
        result["status"] = "limited" if finished else "limited-partial"
    result["runs"], result["cuts"] = search.runs, dict(search.cuts)
    for order in sorted(known - set(registered)):
        found = keys_of(search, keys, order)
        _, _, counts, state = run_code(search.text(order))
        if (search.signature(order, counts), state) == base:
            result["equivalent"].append(found)
        elif " ".join(found) not in REVIEWED.get(problem["id"], {}):
            result["ambiguous"].append(found)
    if audit > 0:
        result["audit"], result["audit_runs"], result["excluded"] = excluded_by_meaning(problem, search, registered, audit)
    return result


# ------------------------------------------------------------------ 작업 프로세스
def _failure(pid, reason):
    return {"id": pid, "problems": [reason], "status": "error", "equivalent": [], "ambiguous": [], "unused": [], "varied": [], "runs": 0,
            "cuts": {}, "audit": "none", "audit_runs": 0, "excluded": []}


def _worker() -> int:
    for name in sorted(ALLOWED_MODULES):
        __import__(name)
    sys.setrecursionlimit(RECURSION_LIMIT)
    sys.addaudithook(_audit)
    stdout, sys.stdout = sys.stdout, _Discard()
    for line in sys.stdin:
        job = json.loads(line)
        try:
            result = analyse(job["problem"], job["budget"], job["audit"])
        except Exception as exc:  # noqa: BLE001 - 한 문제의 도구 오류가 나머지를 막지 않게 한다
            result = _failure(job["problem"]["id"], f"도구 오류 {type(exc).__name__}: {exc}")
        stdout.write(json.dumps(result, ensure_ascii=True) + "\n")
        stdout.flush()
    return 0


def _clean_env() -> dict[str, str]:
    """비밀값이 섞일 수 있는 현재 환경변수를 넘기지 않는다. Windows에서 파이썬이 뜨는 데 필요한 값만 남긴다."""
    return {name: os.environ[name] for name in ("SYSTEMROOT", "WINDIR") if name in os.environ}


def _start(folder):
    # -I는 PYTHON* 환경변수를 무시하므로 입출력 인코딩을 옵션으로 지정한다. 해시 시드는 프로세스마다 달라진다.
    return subprocess.Popen([sys.executable, "-I", "-S", "-B", "-X", "utf8", str(Path(__file__).resolve()), "--worker"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            cwd=folder, env=_clean_env(), text=True, encoding="utf-8")


def _run_share(problems, budget, folder, audit=0):
    """문제 여러 개를 작업 프로세스 하나에 차례로 맡긴다. 멈추면 그 문제만 실패로 남기고 새 프로세스로 잇는다."""
    results, waiting = [], list(problems)
    while waiting:
        process = _start(folder)
        try:
            while waiting:
                problem = waiting.pop(0)
                process.stdin.write(json.dumps({"problem": problem, "budget": budget, "audit": audit}, ensure_ascii=True) + "\n")
                process.stdin.flush()
                timer = threading.Timer(budget + audit + 2 * NEIGHBOUR_SECONDS + WATCHDOG_SECONDS, process.kill)
                timer.start()
                line = process.stdout.readline()
                timer.cancel()
                if not line:
                    results.append(_failure(problem["id"], "시간 초과 또는 작업 프로세스 종료"))
                    break
                results.append(json.loads(line))
        finally:
            process.kill()
            process.wait()
            process.stdin.close()
            process.stdout.close()
    return results


def unreviewed(result):
    """의미 규칙이 뺀 배열 가운데 사람이 검토해 이유를 적지 않은 것."""
    return [row for row in result["excluded"] if " ".join(row["order"]) not in REVIEWED.get(result["id"], {})]


def verify(problems, *, budget: float = 5.0, jobs: int = 4, audit: float = 0):
    """원본 문제 dict 목록을 검증해 ID 순 결과 목록을 돌려준다. budget이 0이면 등록 정답만 실행한다."""
    ordered = sorted(problems, key=lambda p: -len(p["blocks"]))
    shares = [share for share in (ordered[i::jobs] for i in range(jobs)) if share]
    with tempfile.TemporaryDirectory(prefix="python-block-verify-", ignore_cleanup_errors=True) as folder:
        with ThreadPoolExecutor(max(1, len(shares))) as pool:
            done = list(pool.map(lambda share: _run_share(share, budget, folder, audit), shares))
    return sorted((r for part in done for r in part), key=lambda r: r["id"])


def main(argv: list[str] | None = None) -> int:
    from backend.app.python_block.bank import PROBLEMS_DIR, load_bank
    from backend.app.python_block.grader import problem_to_raw

    parser = argparse.ArgumentParser(description="Code Shuffle 문제 은행 실행 검증(개발 전용)")
    parser.add_argument("--root", type=Path, default=PROBLEMS_DIR, help="문제 폴더(easy/normal/hard 상위)")
    parser.add_argument("--ids", nargs="*", help="확인할 문제 ID(기본: 전체)")
    parser.add_argument("--budget", type=float, default=10.0, help="문제당 배열 탐색 시간(초). 0이면 등록 정답만 실행")
    parser.add_argument("--audit", type=float, default=5.0, help="문제당 규칙 감사 시간(초). 0이면 하지 않는다")
    parser.add_argument("--jobs", type=int, default=max(1, min(6, (os.cpu_count() or 2) - 2)))
    parser.add_argument("--repeat", type=int, default=2, help="결정성 확인을 위해 등록 정답을 실행할 프로세스 수")
    parser.add_argument("--json", type=Path, help="문제별 결과를 저장할 파일")
    args = parser.parse_args(argv)

    raws = [problem_to_raw(p) for p in load_bank(args.root).problems.values() if not args.ids or p.id in args.ids]
    results = verify(raws, budget=args.budget, jobs=args.jobs, audit=args.audit)
    failed = {r["id"]: list(r["problems"]) for r in results if r["problems"]}
    for _ in range(max(0, args.repeat - 1)):
        for again in verify(raws, budget=0, jobs=args.jobs):
            if again["problems"]:
                failed.setdefault(again["id"], []).extend(f"재실행: {reason}" for reason in again["problems"])
    if args.json:
        args.json.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"문제 {len(results)}개, 정답 배열 {sum(len(p['answers']) for p in raws)}개를 {args.repeat}회 실행, "
          f"배열 탐색 중 실행 {sum(r['runs'] for r in results)}회")
    print("탐색 범위: " + ", ".join(f"{k} {v}" for k, v in sorted(Counter(r["status"] for r in results).items())))
    print("  exhaustive는 문법 규칙과 의미 규칙으로 잘라 낸 배열을 뺀 나머지를 모두 확인했다는 뜻이다. 모든 순열을 검증한 것이 아니다.")
    cuts = sum((Counter(r["cuts"]) for r in results), Counter())
    print(f"가지를 자른 횟수: 문법 {cuts[CUT_SYNTAX]}, 의미 " + ", ".join(f"{k} {cuts[k]}" for k in MEANING))
    if args.audit > 0:
        rows = [row for r in results for row in r["excluded"]]
        print("규칙 감사 범위: " + ", ".join(f"{k} {v}" for k, v in sorted(Counter(r["audit"] for r in results).items()))
              + f", 실행 {sum(r['audit_runs'] for r in results)}회")
        print(f"출력은 같지만 의미 규칙으로 뺀 배열 {len(rows)}개("
              + (", ".join(f"{k} {v}" for k, v in sorted(Counter(row["why"] for row in rows).items())) or "없음") + ")")
    for r in results:
        for row in unreviewed(r):
            print(f"EXCLUDED {r['id']}: {' '.join(row['order'])} ({MEANING[row['why']]})")
    for pid, reasons in sorted(failed.items()):
        print(f"FAIL {pid}: {'; '.join(reasons)}")
    for label, field in (("MISSING", "equivalent"), ("AMBIGUOUS", "ambiguous")):
        for r in results:
            if r[field]:
                print(f"{label} {r['id']}: {len(r[field])}개 {[' '.join(k) for k in r[field][:3]]}")
    missing = sum(bool(r["equivalent"]) for r in results)
    unclear = sum(bool(r["ambiguous"]) for r in results)
    pending = sum(bool(unreviewed(r)) for r in results)
    print(f"실행 오류·불일치 {len(failed)}, 정답 누락 {missing}, 출력만 같은 배열이 있는 문제 {unclear}, "
          f"검토하지 않은 제외 배열이 있는 문제 {pending}")
    return 1 if failed or missing or unclear or pending else 0


if __name__ == "__main__":
    sys.exit(_worker() if "--worker" in sys.argv else main())
