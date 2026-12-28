"""grep 용 선형 시간 정규식 엔진 (ReDoS 방지).

Python `re` 는 백트래킹 엔진이라 `a*a*a*a*b`, `(a|a)*$` 같은 패턴이 긴 줄에서 수 분 이상 CPU 를 점유할 수 있다.
사용자 패턴은 이 모듈에서 Thompson NFA 로 컴파일하고 Pike VM 으로 실행한다.

- 한 위치에서 NFA 상태마다 스레드 1개만 유지하므로 작업량은 O(텍스트 길이 × 상태 수)로 제한된다.
- 추가로 명령 1회당 작업 예산(Budget)을 두어 최악의 경우에도 CPU 사용 시간을 고정 상한 안에 둔다.
- 결과는 POSIX grep 과 같은 leftmost-longest 일치 구간이다(-o, 색상 강조에 사용).

지원: BRE/ERE 리터럴, `.`, 대괄호 식([a-z], [^...], [[:digit:]] 등), `^` `$`, 그룹, `|`,
`*` `+` `?` `{m}` `{m,}` `{m,n}`, `\\w \\W \\s \\S \\d \\D \\b \\B \\< \\>`, -i, -w, -F.
미지원(명시적 오류): 역참조 `\\1`, `(?...)` 확장 문법.
"""
from __future__ import annotations

MAX_PATTERN = 120
MAX_REPEAT = 255
MAX_STATES = 4000
MAX_DEPTH = 32
DEFAULT_STEPS = 400_000

CHAR, SPLIT, ASSERT, MATCH = 0, 1, 2, 3

POSIX_CLASSES = {
    "alpha": str.isalpha, "digit": lambda c: "0" <= c <= "9", "alnum": str.isalnum,
    "upper": str.isupper, "lower": str.islower, "space": str.isspace,
    "punct": lambda c: c.isprintable() and not c.isalnum() and not c.isspace(),
    "xdigit": lambda c: c in "0123456789abcdefABCDEF", "blank": lambda c: c in " \t",
    "print": str.isprintable, "graph": lambda c: c.isprintable() and not c.isspace(),
    "cntrl": lambda c: ord(c) < 32 or ord(c) == 127,
}


class PatternError(Exception):
    def __init__(self, message: str, kind: str = "invalid_argument"):
        super().__init__(message)
        self.kind = kind


class BudgetExceeded(Exception):
    pass


class Budget:
    """명령 1회에 쓸 수 있는 NFA 전이 횟수 상한."""

    def __init__(self, steps: int | None = None):
        self.remaining = DEFAULT_STEPS if steps is None else steps

    def spend(self, amount: int) -> None:
        self.remaining -= amount
        if self.remaining < 0:
            raise BudgetExceeded()


def _is_word(ch: str | None) -> bool:
    return ch is not None and (ch.isalnum() or ch == "_")


def _digit(ch: str) -> bool:
    return "0" <= ch <= "9"


ESCAPE_CLASSES = {
    "w": lambda c: c.isalnum() or c == "_", "W": lambda c: not (c.isalnum() or c == "_"),
    "s": str.isspace, "S": lambda c: not c.isspace(),
    "d": _digit, "D": lambda c: not _digit(c),
}
ESCAPE_ASSERTS = {"b": "wordb", "B": "nwordb", "<": "wstart", ">": "wend"}
CONTROL_ESCAPES = {"t": "\t", "n": "\n", "r": "\r"}


# ------------------------------------------------------------------ parser
class _Parser:
    """패턴 → AST. 노드: ("char", pred) ("assert", kind) ("cat", [..]) ("alt", [..]) ("rep", node, m, n) ("empty",)"""

    def __init__(self, pattern: str, extended: bool, ignore_case: bool):
        self.p = pattern
        self.i = 0
        self.ere = extended
        self.icase = ignore_case

    # 토큰 판별 -------------------------------------------------------
    def _peek_meta(self) -> str | None:
        """현재 위치의 메타 토큰(| ( ) { 등)을 모드에 맞춰 반환한다."""
        p, i = self.p, self.i
        if i >= len(p):
            return None
        ch = p[i]
        if self.ere:
            return ch if ch in "|()" else None
        if ch == "\\" and i + 1 < len(p) and p[i + 1] in "|()":
            return p[i + 1]
        return None

    def _advance_meta(self) -> None:
        self.i += 1 if self.ere else 2

    def parse(self):
        node = self._alt(0)
        if self.i < len(self.p):
            raise PatternError("grep: Unmatched ) or \\)")
        return node

    def _alt(self, depth: int):
        if depth > MAX_DEPTH:
            raise PatternError("grep: 정규식 그룹이 너무 깊습니다.", "limit")
        branches = [self._cat(depth)]
        while self._peek_meta() == "|":
            self._advance_meta()
            branches.append(self._cat(depth))
        return branches[0] if len(branches) == 1 else ("alt", branches)

    def _cat(self, depth: int):
        items = []
        start = self.i
        while self.i < len(self.p) and self._peek_meta() not in ("|", ")"):
            atom = self._atom(depth, at_start=self.i == start)
            atom = self._quantifiers(atom)
            items.append(atom)
        if not items:
            return ("empty",)
        return items[0] if len(items) == 1 else ("cat", items)

    def _branch_end_follows(self) -> bool:
        return self.i >= len(self.p) or self._peek_meta() in ("|", ")")

    def _atom(self, depth: int, at_start: bool):
        p = self.p
        if self._peek_meta() == "(":
            self._advance_meta()
            if self.ere and self.i < len(p) and p[self.i] == "?":
                raise PatternError("grep: 역참조·확장 그룹 문법은 가상 환경에서 지원하지 않습니다.", "unsupported")
            inner = self._alt(depth + 1)
            if self._peek_meta() != ")":
                raise PatternError("grep: Unmatched ( or \\(")
            self._advance_meta()
            return inner
        ch = p[self.i]
        if ch == "[":
            return self._bracket()
        if ch == ".":
            self.i += 1
            return ("char", lambda c: c != "\n")
        if ch == "^" and (self.ere or at_start):
            self.i += 1
            return ("assert", "bol")
        if ch == "$":
            self.i += 1
            if self.ere or self._branch_end_follows():
                return ("assert", "eol")
            return self._literal("$")
        if ch == "*" and at_start:
            self.i += 1
            return self._literal("*")
        if self.ere and ch in "*+?":
            raise PatternError("grep: 반복 기호 앞에 대상이 없습니다.")
        if self.ere and ch == "{" and at_start:
            self.i += 1
            return self._literal("{")
        if ch == "\\":
            return self._escape()
        self.i += 1
        return self._literal(ch)

    def _escape(self):
        p = self.p
        if self.i + 1 >= len(p):
            raise PatternError("grep: Trailing backslash")
        nxt = p[self.i + 1]
        self.i += 2
        if "1" <= nxt <= "9":
            raise PatternError("grep: 역참조·확장 그룹 문법은 가상 환경에서 지원하지 않습니다.", "unsupported")
        if nxt in ESCAPE_CLASSES:
            return ("char", ESCAPE_CLASSES[nxt])
        if nxt in ESCAPE_ASSERTS:
            return ("assert", ESCAPE_ASSERTS[nxt])
        if nxt in CONTROL_ESCAPES:
            return self._literal(CONTROL_ESCAPES[nxt])
        if not self.ere and nxt in "+?{}":
            # BRE 의 \+ \? \{ 는 반복 기호: 대상 없이 나오면 리터럴로 취급하지 않고 오류
            raise PatternError("grep: 반복 기호 앞에 대상이 없습니다.")
        return self._literal(nxt)

    def _literal(self, ch: str):
        """리터럴 노드. 세 번째 요소는 이 노드가 받는 문자 집합(시작 위치 사전 필터에 사용)."""
        if self.icase and ch.lower() != ch.upper():
            low, up = ch.lower(), ch.upper()
            return ("char", lambda c, low=low, up=up: c == low or c == up, frozenset((low, up)))
        return ("char", lambda c, ch=ch: c == ch, frozenset((ch,)))

    def _bracket(self):
        p = self.p
        i = self.i + 1
        negate = False
        if i < len(p) and p[i] == "^":
            negate = True
            i += 1
        items: list = []
        first = True
        while True:
            if i >= len(p):
                raise PatternError("grep: Unmatched [, [^, [:, [., or [=")
            ch = p[i]
            if ch == "]" and not first:
                i += 1
                break
            first = False
            if ch == "[" and i + 1 < len(p) and p[i + 1] == ":":
                end = p.find(":]", i + 2)
                if end < 0:
                    raise PatternError("grep: Unmatched [, [^, [:, [., or [=")
                name = p[i + 2:end]
                if name not in POSIX_CLASSES:
                    raise PatternError("grep: Invalid character class name")
                items.append(POSIX_CLASSES[name])
                i = end + 2
                continue
            if ch == "\\" and i + 1 < len(p) and p[i + 1] in ESCAPE_CLASSES:
                # GNU grep 은 대괄호 안 \ 를 리터럴로 보지만, 학습자 편의를 위해 \d \w \s 를 허용한다
                items.append(ESCAPE_CLASSES[p[i + 1]])
                i += 2
                continue
            if i + 2 < len(p) and p[i + 1] == "-" and p[i + 2] != "]":
                lo, hi = ch, p[i + 2]
                if lo > hi:
                    raise PatternError("grep: Invalid range end")
                items.append((lo, hi))
                i += 3
                continue
            items.append(ch)
            i += 1
        self.i = i
        singles = frozenset(item for item in items if isinstance(item, str))
        ranges = tuple(item for item in items if isinstance(item, tuple))
        funcs = tuple(item for item in items if callable(item))

        def member(c: str) -> bool:
            if c in singles:
                return True
            for lo, hi in ranges:
                if lo <= c <= hi:
                    return True
            return any(func(c) for func in funcs)

        if self.icase:
            def pred(c: str) -> bool:
                hit = member(c) or member(c.lower()) or member(c.upper())
                return hit != negate
        else:
            def pred(c: str) -> bool:
                return member(c) != negate
        if negate:
            base = pred
            return ("char", lambda c: c != "\n" and base(c))
        return ("char", pred)

    def _quantifiers(self, atom):
        p = self.p
        while self.i < len(p):
            ch = p[self.i]
            if ch == "*":
                self.i += 1
                atom = ("rep", atom, 0, None)
                continue
            if self.ere and ch in "+?":
                self.i += 1
                atom = ("rep", atom, 1, None) if ch == "+" else ("rep", atom, 0, 1)
                continue
            if not self.ere and ch == "\\" and self.i + 1 < len(p) and p[self.i + 1] in "+?":
                kind = p[self.i + 1]
                self.i += 2
                atom = ("rep", atom, 1, None) if kind == "+" else ("rep", atom, 0, 1)
                continue
            bound = self._bound()
            if bound is None:
                break
            atom = ("rep", atom, bound[0], bound[1])
        return atom

    def _bound(self):
        """{m} {m,} {m,n} (BRE 는 \\{ \\}). 형식이 아니면 None(ERE 에서는 리터럴 '{' 로 남는다)."""
        p, i = self.p, self.i
        if self.ere:
            if p[i] != "{":
                return None
            j = i + 1
        else:
            if not p.startswith("\\{", i):
                return None
            j = i + 2
        close = "}" if self.ere else "\\}"
        end = p.find(close, j)
        if end < 0:
            if self.ere:
                return None
            raise PatternError("grep: Unmatched \\{")
        body = p[j:end]
        parts = body.split(",")
        if len(parts) > 2 or not parts[0].isdigit() and not (len(parts) == 2 and parts[0] == ""):
            if self.ere:
                return None
            raise PatternError("grep: Invalid content of \\{\\}")
        low = int(parts[0]) if parts[0] else 0
        high: int | None
        if len(parts) == 1:
            high = low
        elif parts[1] == "":
            high = None
        elif parts[1].isdigit():
            high = int(parts[1])
        else:
            if self.ere:
                return None
            raise PatternError("grep: Invalid content of \\{\\}")
        if low > MAX_REPEAT or (high is not None and (high > MAX_REPEAT or high < low)):
            raise PatternError(f"grep: 반복 횟수는 0~{MAX_REPEAT} 범위에서 지원합니다.", "limit")
        self.i = end + len(close)
        return low, high


# ------------------------------------------------------------------ compiler
class _Program:
    __slots__ = ("kind", "arg", "out1", "out2")

    def __init__(self):
        self.kind: list[int] = []
        self.arg: list = []
        self.out1: list[int] = []
        self.out2: list[int] = []

    def new(self, kind: int, arg=None, out1: int = -1, out2: int = -1) -> int:
        if len(self.kind) >= MAX_STATES:
            raise PatternError("grep: 정규식이 너무 복잡합니다(성능 보호).", "limit")
        self.kind.append(kind)
        self.arg.append(arg)
        self.out1.append(out1)
        self.out2.append(out2)
        return len(self.kind) - 1


def _compile(node, prog: _Program, nxt: int) -> int:
    tag = node[0]
    if tag == "char":
        return prog.new(CHAR, node[1], nxt)
    if tag == "empty":
        return nxt
    if tag == "assert":
        return prog.new(ASSERT, node[1], nxt)
    if tag == "cat":
        for child in reversed(node[1]):
            nxt = _compile(child, prog, nxt)
        return nxt
    if tag == "alt":
        starts = [_compile(child, prog, nxt) for child in node[1]]
        state = starts[-1]
        for start in reversed(starts[:-1]):
            state = prog.new(SPLIT, None, start, state)
        return state
    if tag == "rep":
        _, child, low, high = node
        if high is None:
            loop = prog.new(SPLIT, None, -1, nxt)
            body = _compile(child, prog, loop)
            prog.out1[loop] = body
            tail = loop
        else:
            tail = nxt
            for _ in range(high - low):
                body = _compile(child, prog, tail)
                tail = prog.new(SPLIT, None, body, nxt)  # 선택 반복: 언제든 남은 반복을 건너뛸 수 있다
        for _ in range(low):
            tail = _compile(child, prog, tail)
        return tail
    raise PatternError("grep: Invalid regular expression")


def _first_chars(node) -> frozenset | None:
    """일치가 반드시 이 문자들 중 하나로 시작하면 그 집합, 알 수 없으면 None."""
    tag = node[0]
    if tag == "char":
        return node[2] if len(node) > 2 else None
    if tag == "cat":
        for child in node[1]:
            if child[0] == "assert":
                continue  # 폭 0 단정은 첫 문자 위치를 바꾸지 않는다
            return _first_chars(child)
        return None
    if tag == "alt":
        sets = [_first_chars(child) for child in node[1]]
        if any(item is None for item in sets):
            return None
        return frozenset().union(*sets)
    if tag == "rep" and node[2] >= 1:
        return _first_chars(node[1])
    return None


# ------------------------------------------------------------------ matcher
class GrepPattern:
    """컴파일된 grep 패턴. search/finditer 는 (시작, 끝) 구간을 돌려준다."""

    def __init__(self, pattern: str, *, extended: bool = False, fixed: bool = False,
                 ignore_case: bool = False, word: bool = False):
        if len(pattern) > MAX_PATTERN:
            raise PatternError(f"grep: 패턴이 너무 깁니다(최대 {MAX_PATTERN}자).", "limit")
        if fixed:
            parser = _Parser("", False, ignore_case)
            items = [parser._literal(ch) for ch in pattern]
            ast = ("cat", items) if items else ("empty",)
        else:
            ast = _Parser(pattern, extended, ignore_case).parse()
        if word:
            ast = ("cat", [("assert", "nwprev"), ast, ("assert", "nwnext")])
        self.first = _first_chars(ast)
        prog = _Program()
        match_state = prog.new(MATCH)
        self.start = _compile(ast, prog, match_state)
        self.prog = prog

    # -- 내부 -----------------------------------------------------------
    @staticmethod
    def _assert_ok(kind: str, text: str, pos: int) -> bool:
        prev = text[pos - 1] if pos > 0 else None
        cur = text[pos] if pos < len(text) else None
        if kind == "bol":
            return pos == 0
        if kind == "eol":
            return pos == len(text)
        if kind == "wordb":
            return _is_word(prev) != _is_word(cur)
        if kind == "nwordb":
            return _is_word(prev) == _is_word(cur)
        if kind == "wstart":
            return not _is_word(prev) and _is_word(cur)
        if kind == "wend":
            return _is_word(prev) and not _is_word(cur)
        if kind == "nwprev":
            return not _is_word(prev)
        if kind == "nwnext":
            return not _is_word(cur)
        return False

    def _add(self, threads: dict, seen: set, state: int, origin: int, text: str, pos: int) -> int:
        """ε-전이를 따라가며 문자/일치 상태를 threads 에 추가한다. 방문한 상태 수를 반환(작업량)."""
        kind, arg, out1, out2 = self.prog.kind, self.prog.arg, self.prog.out1, self.prog.out2
        stack = [state]
        work = 0
        while stack:
            st = stack.pop()
            if st in seen:
                continue
            seen.add(st)
            work += 1
            k = kind[st]
            if k == SPLIT:
                stack.append(out2[st])
                stack.append(out1[st])
            elif k == ASSERT:
                if self._assert_ok(arg[st], text, pos):
                    stack.append(out1[st])
            else:
                threads[st] = origin
        return work

    def search(self, text: str, pos: int = 0, budget: Budget | None = None) -> tuple[int, int] | None:
        """pos 이후의 leftmost-longest 일치 구간."""
        budget = budget or Budget()
        kind, arg, out1 = self.prog.kind, self.prog.arg, self.prog.out1
        n = len(text)
        threads: dict[int, int] = {}
        seen: set[int] = set()
        best: tuple[int, int] | None = None
        i = pos
        first = self.first
        while True:
            if best is None and not threads and first is not None:
                # 진행 중인 스레드가 없으면 시작 가능한 다음 위치로 C 속도 탐색(str.find)으로 건너뛴다
                hits = [found for found in (text.find(ch, i) for ch in first) if found >= 0]
                if not hits:
                    return None
                if min(hits) != i:
                    i = min(hits)
                    seen = set()
            if best is None:
                budget.spend(self._add(threads, seen, self.start, i, text, i))
            for st, origin in threads.items():
                if kind[st] == MATCH and (best is None or origin < best[0] or (origin == best[0] and i > best[1])):
                    best = (origin, i)
            if best is not None:
                threads = {st: o for st, o in threads.items() if o <= best[0] and kind[st] == CHAR}
            if i >= n or (best is not None and not threads):
                return best
            ch = text[i]
            nxt: dict[int, int] = {}
            seen = set()
            work = len(threads)
            for st, origin in threads.items():
                if kind[st] == CHAR and arg[st](ch):
                    work += self._add(nxt, seen, out1[st], origin, text, i + 1)
            budget.spend(work)
            # seen 은 i + 1 위치 기준 방문 기록이므로 다음 반복의 새 시작 스레드 추가에 그대로 쓴다
            threads = nxt
            i += 1

    def finditer(self, text: str, budget: Budget | None = None) -> list[tuple[int, int]]:
        """겹치지 않는 비어 있지 않은 일치 구간 목록(grep -o / 색상 강조)."""
        budget = budget or Budget()
        spans = []
        pos = 0
        n = len(text)
        while pos <= n:
            found = self.search(text, pos, budget)
            if found is None:
                break
            start, end = found
            if end > start:
                spans.append(found)
                pos = end
            else:
                pos = start + 1
        return spans
