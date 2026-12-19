"""Command Parser: Bash 일부 문법만 허용하는 토크나이저/구문 분석기.

허용: 작은/큰따옴표, 역슬래시, 변수($VAR, ${VAR}, $?), ~, 와일드카드(* ? [..]),
파이프 |, 리다이렉션 > >> < 2> 2>> 2>&1 &>, 명령 연결 && || ;, 주석 #.
거부: 명령 치환(`..`, $(..)), 서브셸 ( ), 백그라운드 &, here-document <<,
프로세스 치환 <( >( — 임의 코드 실행으로 이어질 수 있는 확장은 모두 실행 전에 거부한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

MAX_TOKENS = 200
MAX_PIPELINE = 8
MAX_LIST = 10
VAR_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class ParseError(Exception):
    def __init__(self, message: str, kind: str = "syntax"):
        super().__init__(message)
        self.kind = kind


@dataclass
class Part:
    kind: str  # lit | var | tilde
    text: str
    quoted: bool


@dataclass
class Word:
    parts: list[Part] = field(default_factory=list)

    @property
    def has_glob(self) -> bool:
        return any(p.kind == "lit" and not p.quoted and re.search(r"[*?\[]", p.text) for p in self.parts)

    @property
    def raw(self) -> str:
        out = []
        for p in self.parts:
            if p.kind == "var":
                out.append("$" + p.text)
            elif p.kind == "tilde":
                out.append("~")
            else:
                out.append(p.text)
        return "".join(out)


@dataclass
class Redirect:
    op: str
    target: Word | None


@dataclass
class Simple:
    words: list[Word] = field(default_factory=list)
    redirects: list[Redirect] = field(default_factory=list)


@dataclass
class Pipeline:
    commands: list[Simple]


@dataclass
class CommandList:
    items: list[tuple[Pipeline, str | None]]  # (파이프라인, 다음 항목과의 연결자)


REDIRECT_OPS = (">>", "2>>", "2>&1", "&>", "2>", ">", "<")
CONTROL_OPS = ("&&", "||", ";", "|")


def _syntax(token: str) -> ParseError:
    return ParseError(f"bash: syntax error near unexpected token `{token}'", "syntax")


def tokenize(line: str) -> list[tuple[str, object]]:
    tokens: list[tuple[str, object]] = []
    i = 0
    n = len(line)
    word: Word | None = None

    def flush():
        nonlocal word
        if word is not None:
            tokens.append(("word", word))
            word = None
        if len(tokens) > MAX_TOKENS:
            raise ParseError(f"명령어 토큰이 너무 많습니다(최대 {MAX_TOKENS}개).", "limit")

    def add(kind: str, text: str, quoted: bool):
        nonlocal word
        if word is None:
            word = Word()
        if kind == "lit" and word.parts and word.parts[-1].kind == "lit" and word.parts[-1].quoted == quoted:
            word.parts[-1].text += text
        else:
            word.parts.append(Part(kind, text, quoted))

    def read_var(pos: int, quoted: bool) -> int:
        """$ 위치에서 변수를 읽어 part를 추가하고 다음 위치를 반환한다."""
        nxt = line[pos + 1] if pos + 1 < n else ""
        if nxt == "(":
            raise ParseError("명령 치환 $(...)은 보안상 지원하지 않습니다.", "blocked")
        if nxt == "{":
            end = line.find("}", pos + 2)
            if end == -1:
                raise ParseError("bash: ${: bad substitution", "syntax")
            name = line[pos + 2:end]
            if not VAR_NAME.fullmatch(name):
                raise ParseError(f"bash: ${{{name}}}: bad substitution", "syntax")
            add("var", name, quoted)
            return end + 1
        if nxt == "?":
            add("var", "?", quoted)
            return pos + 2
        match = VAR_NAME.match(line, pos + 1)
        if match:
            add("var", match.group(0), quoted)
            return match.end()
        add("lit", "$", quoted)
        return pos + 1

    while i < n:
        ch = line[i]
        if ch in " \t":
            flush()
            i += 1
            continue
        if ch == "#" and word is None:
            break  # 주석
        if ch == "`":
            raise ParseError("명령 치환(`...`)은 보안상 지원하지 않습니다.", "blocked")
        if ch == "\\":
            if i + 1 < n:
                add("lit", line[i + 1], True)
                i += 2
            else:
                i += 1
            continue
        if ch == "'":
            end = line.find("'", i + 1)
            if end == -1:
                raise ParseError("bash: unexpected EOF while looking for matching `''", "syntax")
            add("lit", line[i + 1:end], True)
            if end == i + 1:
                add("lit", "", True)
            i = end + 1
            continue
        if ch == '"':
            j = i + 1
            if j < n and line[j] == '"':
                add("lit", "", True)
            while True:
                if j >= n:
                    raise ParseError('bash: unexpected EOF while looking for matching `"\'', "syntax")
                c = line[j]
                if c == '"':
                    j += 1
                    break
                if c == "`":
                    raise ParseError("명령 치환(`...`)은 보안상 지원하지 않습니다.", "blocked")
                if c == "\\" and j + 1 < n and line[j + 1] in '"\\$`':
                    add("lit", line[j + 1], True)
                    j += 2
                    continue
                if c == "$":
                    j = read_var(j, True)
                    continue
                add("lit", c, True)
                j += 1
            i = j
            continue
        if ch == "$":
            i = read_var(i, False)
            continue
        if ch == "~" and word is None and (i + 1 == n or line[i + 1] in "/ \t;|&><"):
            add("tilde", "~", False)
            i += 1
            continue
        # 연산자
        if ch in "()":
            raise ParseError("서브셸·괄호 문법은 지원하지 않습니다. (예: (cd dir && ls) 대신 명령을 나눠 입력)", "blocked")
        if line.startswith("<<", i):
            raise ParseError("here-document(<<)는 지원하지 않습니다. echo와 > 리다이렉션을 사용하세요.", "unsupported")
        if line.startswith("<(", i) or line.startswith(">(", i):
            raise ParseError("프로세스 치환은 보안상 지원하지 않습니다.", "blocked")
        if line.startswith("|&", i):
            raise ParseError("|& 문법은 지원하지 않습니다. 2>&1 | 를 사용하세요.", "unsupported")
        if ch == "2" and word is None and (line.startswith("2>", i)):
            flush()
            op = "2>&1" if line.startswith("2>&1", i) else ("2>>" if line.startswith("2>>", i) else "2>")
            tokens.append(("op", op))
            i += len(op)
            continue
        matched = None
        for op in ("&&", "||", "&>", ">>", ";", "|", ">", "<"):
            if line.startswith(op, i):
                matched = op
                break
        if matched:
            flush()
            tokens.append(("op", matched))
            i += len(matched)
            continue
        if ch == "&":
            raise ParseError("백그라운드 실행(&)은 지원하지 않습니다.", "unsupported")
        add("lit", ch, False)
        i += 1
    flush()
    return tokens


def parse(line: str) -> CommandList:
    tokens = tokenize(line)
    items: list[tuple[Pipeline, str | None]] = []
    pipeline: list[Simple] = []
    current = Simple()
    i = 0

    def end_simple(token: str):
        nonlocal current
        if not current.words and not current.redirects:
            raise _syntax(token)
        pipeline.append(current)
        if len(pipeline) > MAX_PIPELINE:
            raise ParseError(f"파이프는 최대 {MAX_PIPELINE}단계까지 지원합니다.", "limit")
        current = Simple()

    while i < len(tokens):
        kind, value = tokens[i]
        if kind == "word":
            current.words.append(value)
            i += 1
            continue
        op = value
        if op in REDIRECT_OPS:
            if op == "2>&1":
                current.redirects.append(Redirect(op, None))
                i += 1
                continue
            if i + 1 >= len(tokens) or tokens[i + 1][0] != "word":
                raise _syntax("newline" if i + 1 >= len(tokens) else tokens[i + 1][1])
            current.redirects.append(Redirect(op, tokens[i + 1][1]))
            i += 2
            continue
        if op == "|":
            end_simple("|")
            i += 1
            if i >= len(tokens):
                raise _syntax("newline")
            continue
        # && || ;
        end_simple(op)
        items.append((Pipeline(pipeline), op))
        if len(items) > MAX_LIST:
            raise ParseError(f"한 줄에 최대 {MAX_LIST}개의 명령까지 연결할 수 있습니다.", "limit")
        pipeline = []
        i += 1
    if current.words or current.redirects:
        pipeline.append(current)
    elif pipeline:
        raise _syntax("newline")
    if pipeline:
        items.append((Pipeline(pipeline), None))
    elif items:
        last_pipeline, last_op = items[-1]
        if last_op in ("&&", "||"):
            raise _syntax("newline")
        items[-1] = (last_pipeline, None)
    return CommandList(items)
