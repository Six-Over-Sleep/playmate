"""Command Registry: 허용된 명령어만 등록한다. 등록되지 않은 이름은 실행되지 않는다."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from ..vfs import FsError, normalize

MAX_OUTPUT = 64 * 1024


class Stream:
    """명령 출력 대상. 터미널(공유 목록), 버퍼, 파일, /dev/null."""

    def __init__(self, kind: str = "buffer", sink: list[str] | None = None, path: str | None = None,
                 append: bool = False):
        self.kind = kind
        self.parts: list[str] = sink if sink is not None else []
        self.path = path
        self.append = append
        self.size = 0
        self.truncated = False

    def write(self, text: str):
        if self.kind == "null" or not text:
            return
        if self.size + len(text) > MAX_OUTPUT:
            remaining = max(0, MAX_OUTPUT - self.size)
            if remaining:
                self.parts.append(text[:remaining])
                self.size += remaining
            if not self.truncated:
                self.truncated = True
                self.parts.append("\n\x1b[33m[출력이 64KB를 넘어 잘렸습니다]\x1b[0m\n")
            return
        self.parts.append(text)
        self.size += len(text)

    def text(self) -> str:
        return "".join(self.parts)


@dataclass
class Ctx:
    env: "object"
    name: str
    args: list[str]
    stdin: str | None
    out: Stream
    err: Stream
    tty: bool
    shell: "object"
    kinds: list[str] = field(default_factory=list)
    reads: list[dict] = field(default_factory=list)

    def write(self, text: str):
        self.out.write(text)

    def line(self, text: str = ""):
        self.out.write(text + "\n")

    def error(self, message: str, kind: str = "error", code: int = 1) -> int:
        self.err.write(message + "\n")
        self.kinds.append(kind)
        return code

    def fs_error(self, exc: FsError, code: int = 1) -> int:
        return self.error(str(exc), exc.kind, code)

    def path(self, raw: str) -> str:
        return normalize(raw, self.env.cwd, self.env.vars.get("HOME", "/home/player"))


@dataclass
class CommandSpec:
    name: str
    handler: Callable[[Ctx], int]
    summary: str
    usage: str
    options: list[tuple[str, str]] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)
    category: str = "기본"


REGISTRY: dict[str, CommandSpec] = {}


def command(name: str, summary: str, usage: str, options=None, examples=None, category="기본"):
    def wrap(fn):
        REGISTRY[name] = CommandSpec(name, fn, summary, usage, options or [], examples or [], category)
        return fn
    return wrap


class OptionError(Exception):
    pass


def parse_opts(ctx: Ctx, args: list[str], short: str = "", *, long: dict[str, str] | None = None,
               valued: str = "", allow_numeric: bool = False):
    """GNU 스타일 짧은 옵션 묶음(-la)과 일부 긴 옵션을 허용 목록으로만 해석한다.

    반환: (flags: dict[str, str|bool], operands: list[str])
    """
    long = long or {}
    flags: dict[str, object] = {}
    operands: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            operands.extend(args[i + 1:])
            break
        if arg.startswith("--") and len(arg) > 2:
            key, _, value = arg.partition("=")
            if key not in long:
                ctx.error(f"{ctx.name}: unrecognized option '{arg}'", "invalid_option")
                raise OptionError(arg)
            target = long[key]
            if target in valued:
                if not value:
                    i += 1
                    if i >= len(args):
                        ctx.error(f"{ctx.name}: option '{key}' requires an argument", "invalid_option")
                        raise OptionError(arg)
                    value = args[i]
                flags[target] = value
            else:
                flags[target] = True
            i += 1
            continue
        if arg.startswith("-") and len(arg) > 1:
            if allow_numeric and arg[1:].isdigit():
                flags["#"] = arg[1:]
                i += 1
                continue
            j = 1
            while j < len(arg):
                ch = arg[j]
                if ch not in short and ch not in valued:
                    ctx.error(f"{ctx.name}: invalid option -- '{ch}'\nTry '{ctx.name} --help' for more information.",
                              "invalid_option")
                    raise OptionError(ch)
                if ch in valued:
                    value = arg[j + 1:]
                    if not value:
                        i += 1
                        if i >= len(args):
                            ctx.error(f"{ctx.name}: option requires an argument -- '{ch}'", "invalid_option")
                            raise OptionError(ch)
                        value = args[i]
                    flags[ch] = value
                    break
                flags[ch] = True
                j += 1
            i += 1
            continue
        operands.append(arg)
        i += 1
    return flags, operands


def read_text(ctx: Ctx, raw: str, *, cmd: str | None = None) -> str | None:
    """파일 내용을 읽는다(권한·디렉터리 검사). 실패 시 오류를 쓰고 None."""
    from ..vfs import can
    name = cmd or ctx.name
    path = ctx.path(raw)
    if path == "/dev/null":
        return ""
    try:
        node = ctx.env.fs.resolve_checked(path, name, display=raw)
    except FsError as exc:
        ctx.fs_error(exc)
        return None
    if node.is_dir:
        ctx.error(f"{name}: {raw}: Is a directory", "is_a_directory")
        return None
    if not can(node, "r"):
        ctx.error(f"{name}: {raw}: Permission denied", "permission_denied")
        return None
    ctx.reads.append({"path": path, "content": node.content})
    if node.archive is not None or node.binary is not None:
        return node.content
    return node.content


def split_lines(text: str) -> list[str]:
    if not text:
        return []
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def join_lines(lines: list[str]) -> str:
    return "".join(line + "\n" for line in lines)


# 등록(import 부수효과)
from . import builtins, fileops, text, sysops, archive, build  # noqa: E402,F401
