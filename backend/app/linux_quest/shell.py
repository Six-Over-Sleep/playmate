"""Shell Executor: 파싱된 명령을 레지스트리의 가상 명령으로만 실행한다.

실제 셸·subprocess·os.system·eval/exec를 사용하지 않는다. 등록되지 않은 이름은 실행되지 않는다.
"""
from __future__ import annotations

import difflib
import fnmatch
import re
from dataclasses import dataclass, field

from .commands import REGISTRY, Ctx, Stream
from .environment import CommandRecord, Call, Environment, strip_ansi
from .parser import CommandList, ParseError, Simple, Word, parse
from .vfs import FsError, basename, can, normalize, parent_of

MAX_INPUT = 1000
MAX_HISTORY = 500
MAX_NESTED_DEPTH = 3
MAX_SCRIPT_LINES = 60
MAX_GLOB_RESULTS = 300
ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.S)

UNSUPPORTED = {
    "sudo": "sudo: 가상 환경의 player 계정은 sudo 없이 미션에 필요한 작업(서비스 제어 포함)을 할 수 있습니다.",
    "su": "su: 가상 환경에서는 사용자 전환을 지원하지 않습니다.",
    **{name: f"{name}: 텍스트 편집기는 지원하지 않습니다. echo \"내용\" > 파일 / >> 파일 로 작성하세요."
       for name in ("vi", "vim", "nano", "emacs", "gedit")},
    **{name: f"{name}: 패키지 설치는 가상 환경에서 지원하지 않습니다."
       for name in ("apt", "apt-get", "yum", "dnf", "snap", "pip", "pip3", "npm")},
    **{name: f"{name}: 외부 네트워크 접근은 가상 환경에서 차단되어 있습니다."
       for name in ("curl", "wget", "ssh", "scp", "ping", "nc", "telnet", "ftp", "git")},
    **{name: f"{name}: 임의 코드 실행 도구는 보안상 지원하지 않습니다."
       for name in ("python", "python3", "node", "perl", "ruby", "php", "eval", "exec", "source", ".", "xargs")},
    **{name: f"{name}: 가상 환경에서는 지원하지 않습니다. cat, head, tail 을 사용하세요."
       for name in ("less", "more", "view")},
    **{name: f"{name}: 이 명령은 LINUX QUEST 가상 환경에서 아직 지원하지 않습니다. help 로 지원 명령을 확인하세요."
       for name in ("sed", "awk", "cut", "tee", "chown", "chgrp", "ln", "diff", "dd", "mount", "umount",
                    "reboot", "shutdown", "useradd", "passwd", "crontab", "watch", "which", "alias", "zip", "unzip",
                    "gzip", "gunzip", "killall", "pkill", "nohup", "screen", "tmux", "docker", "service")},
}


@dataclass
class ExecResult:
    output: str
    exit_code: int
    clear: bool = False
    error_kinds: list[str] = field(default_factory=list)


def _glob_escape(text: str) -> str:
    return re.sub(r"([*?\[])", r"[\1]", text)


class Shell:
    def __init__(self, env: Environment):
        self.env = env
        self.clear_requested = False

    # ---------------------------------------------------------------- public
    def execute(self, line: str, *, record: bool = True) -> ExecResult:
        env = self.env
        self.clear_requested = False
        if len(line) > MAX_INPUT:
            return ExecResult(f"bash: 입력이 너무 깁니다(최대 {MAX_INPUT}자).\n", 1, error_kinds=["limit"])
        line = line.replace("\r", "").replace("\n", " ")
        if any(ord(ch) < 32 and ch != "\t" for ch in line):
            return ExecResult("bash: 제어 문자는 입력할 수 없습니다.\n", 1, error_kinds=["blocked"])
        if not line.strip():
            return ExecResult("", env.last_exit)
        env.history.append(line)
        if len(env.history) > MAX_HISTORY:
            del env.history[0]
        env.tick()
        terminal = Stream("terminal")
        calls: list[Call] = []
        kinds: list[str] = []
        try:
            tree = parse(line)
        except ParseError as exc:
            terminal.write(str(exc) + "\n")
            env.last_exit = 2
            kinds.append(exc.kind)
            code = 2
        else:
            code = self._run_list(tree, terminal, terminal, calls, kinds)
        output = terminal.text()
        env.visited.add(env.cwd)
        if record:
            env.log.append(CommandRecord(line=line, exit_code=code, output=strip_ansi(output)[:8000],
                                         calls=calls, error_kinds=kinds))
        return ExecResult(output, code, clear=self.clear_requested, error_kinds=kinds)

    def run_nested(self, line: str, out: Stream, err: Stream) -> int:
        """make 레시피·스크립트 한 줄 실행(기록·히스토리 없음, 깊이 제한)."""
        if self.env.depth >= MAX_NESTED_DEPTH:
            err.write("bash: 중첩 실행 깊이 제한을 초과했습니다.\n")
            return 1
        self.env.depth += 1
        try:
            tree = parse(line)
            calls: list[Call] = []
            kinds: list[str] = []
            return self._run_list(tree, out, err, calls, kinds)
        except ParseError as exc:
            err.write(str(exc) + "\n")
            return 2
        finally:
            self.env.depth -= 1

    # --------------------------------------------------------------- engine
    def _run_list(self, tree: CommandList, out: Stream, err: Stream, calls: list[Call], kinds: list[str]) -> int:
        code = self.env.last_exit
        skip_next = False
        for pipeline, connector in tree.items:
            if not skip_next:
                code = self._run_pipeline(pipeline.commands, out, err, calls, kinds)
                self.env.last_exit = code
            # bash: 건너뛴 명령은 $? 를 바꾸지 않으며 다음 연결자는 마지막 종료 코드로 판단한다.
            if connector == "&&":
                skip_next = code != 0
            elif connector == "||":
                skip_next = code == 0
            else:
                skip_next = False
        return code

    def _run_pipeline(self, commands: list[Simple], out: Stream, err: Stream, calls, kinds) -> int:
        stdin = None
        code = 0
        names = []
        for simple in commands:
            first = simple.words[0].raw if simple.words else ""
            names.append(basename(first) if "/" in first else first)
        for index, simple in enumerate(commands):
            last = index == len(commands) - 1
            buffer = None if last else Stream("buffer")
            target = out if last else buffer
            code, produced = self._run_simple(simple, stdin, target, err, tty=last and target.kind == "terminal",
                                              pipeline=names, calls=calls, kinds=kinds)
            stdin = buffer.text() if buffer is not None else None
        return code

    # ---------------------------------------------------------- expansions
    def _expand_word(self, word: Word) -> list[str]:
        env = self.env
        text_parts = []
        glob_parts = []
        for part in word.parts:
            if part.kind == "tilde":
                value = env.vars.get("HOME", "/home/player")
                text_parts.append(value)
                glob_parts.append(_glob_escape(value))
            elif part.kind == "var":
                if part.text == "?":
                    value = str(env.last_exit)
                elif part.text == "PWD":
                    value = env.cwd
                elif part.text == "OLDPWD":
                    value = env.oldpwd
                else:
                    value = env.vars.get(part.text, "")
                text_parts.append(value)
                glob_parts.append(_glob_escape(value))
            else:
                text_parts.append(part.text)
                glob_parts.append(_glob_escape(part.text) if part.quoted else part.text)
        literal = "".join(text_parts)
        if not word.has_glob:
            if not literal and all(p.kind == "var" and not p.quoted for p in word.parts):
                return []  # 비어 있는 따옴표 없는 변수는 인자에서 사라진다
            return [literal]
        matches = self._glob("".join(glob_parts))
        return matches or [literal]

    def _glob(self, pattern: str) -> list[str]:
        fs = self.env.fs
        absolute = pattern.startswith("/")
        components = [c for c in pattern.split("/") if c]
        results = [("/" if absolute else "", "/" if absolute else self.env.cwd)]
        for comp in components:
            next_results = []
            has_magic = re.search(r"(?<!\[)[*?]|\[(?![*?\[]\])", comp) is not None
            for shown, real in results:
                node = fs.lookup(real)
                if node is None or not node.is_dir:
                    continue
                if has_magic:
                    if not can(node, "r"):
                        continue
                    for name in sorted(node.children):
                        if name.startswith(".") and not comp.startswith("."):
                            continue
                        if fnmatch.fnmatchcase(name, comp):
                            next_results.append((self._join(shown, name), self._join_real(real, name)))
                else:
                    plain = re.sub(r"\[([*?\[])\]", r"\1", comp)
                    if plain in ("..", "."):
                        next_results.append((self._join(shown, plain), normalize(plain, real)))
                    elif plain in node.children:
                        next_results.append((self._join(shown, plain), self._join_real(real, plain)))
            results = next_results[:MAX_GLOB_RESULTS]
            if not results:
                return []
        return [shown for shown, _ in results]

    @staticmethod
    def _join(shown: str, name: str) -> str:
        if not shown:
            return name
        return shown + name if shown.endswith("/") else shown + "/" + name

    @staticmethod
    def _join_real(real: str, name: str) -> str:
        return real.rstrip("/") + "/" + name if real != "/" else "/" + name

    # ----------------------------------------------------------- execution
    def _open_redirects(self, simple: Simple, out: Stream, err: Stream, stdin, kinds):
        """리다이렉션을 순서대로 적용한다. bash처럼 > 는 명령 실행 전에 파일을 비운다."""
        fs = self.env.fs
        for redirect in simple.redirects:
            if redirect.op == "2>&1":
                err = out
                continue
            targets = self._expand_word(redirect.target)
            if len(targets) != 1:
                raise FsError(f"bash: {redirect.target.raw}: ambiguous redirect", "syntax")
            raw = targets[0]
            path = normalize(raw, self.env.cwd, self.env.vars.get("HOME", "/home/player"))
            if redirect.op == "<":
                if path == "/dev/null":
                    stdin = ""
                    continue
                node = fs.lookup(path)
                if node is None:
                    raise FsError(f"bash: {raw}: No such file or directory", "no_such_file")
                if node.is_dir:
                    raise FsError(f"bash: {raw}: Is a directory", "is_a_directory")
                if not can(node, "r"):
                    raise FsError(f"bash: {raw}: Permission denied", "permission_denied")
                stdin = node.content
                continue
            if path == "/dev/null":
                stream = Stream("null")
            else:
                node = fs.lookup(path)
                if node is not None and node.is_dir:
                    raise FsError(f"bash: {raw}: Is a directory", "is_a_directory")
                parent = fs.lookup(parent_of(path))
                if parent is None:
                    raise FsError(f"bash: {raw}: No such file or directory", "no_such_file")
                if node is not None and not can(node, "w"):
                    raise FsError(f"bash: {raw}: Permission denied", "permission_denied")
                append = redirect.op in (">>", "2>>")
                try:
                    fs.write_file(path, "", append=append, cmd="bash", shown=raw)
                except FsError as exc:
                    reason = str(exc).rsplit(": ", 1)[-1]
                    raise FsError(f"bash: {raw}: {reason}", exc.kind) from exc
                stream = Stream("file", path=path, append=True)
            if redirect.op in (">", ">>"):
                out = stream
            elif redirect.op in ("2>", "2>>"):
                err = stream
            elif redirect.op == "&>":
                out = stream
                err = stream
        return out, err, stdin

    def _flush(self, stream: Stream, err: Stream, kinds):
        if stream.kind != "file":
            return
        try:
            self.env.fs.write_file(stream.path, strip_ansi(stream.text()), append=True, cmd="bash",
                                   shown=basename(stream.path))
        except FsError as exc:
            err.write(str(exc) + "\n")
            kinds.append(exc.kind)

    def _run_simple(self, simple: Simple, stdin, out: Stream, err: Stream, *, tty: bool, pipeline, calls, kinds):
        env = self.env
        argv: list[str] = []
        try:
            for word in simple.words:
                argv.extend(self._expand_word(word))
            out, err, stdin = self._open_redirects(simple, out, err, stdin, kinds)
        except FsError as exc:
            err.write(str(exc) + "\n")
            kinds.append(exc.kind)
            return 1, ""
        tty = tty and out.kind == "terminal"
        if not argv:
            return 0, ""
        if len(argv) == 1 and ASSIGN.match(argv[0]) and simple.words[0].parts[0].kind == "lit" \
                and not simple.words[0].parts[0].quoted:
            name, value = ASSIGN.match(argv[0]).groups()
            if name in {"HOME", "USER", "PATH", "SHELL"}:
                err.write(f"bash: {name}: 가상 환경에서 보호된 변수입니다.\n")
                return 1, ""
            if len(env.vars) < 60 and len(value) <= 500:
                env.vars[name] = value
            return 0, ""
        name, args = argv[0], argv[1:]
        reads = []
        capture = Stream("buffer")
        tee = _Tee(out, capture)
        if "/" in name:
            code = self._run_path(name, args, tee, err, kinds)
        elif name in ("bash", "sh"):
            code = self._run_script_cmd(name, args, tee, err, kinds)
        elif name in ("exit", "logout"):
            err.write("가상 세션은 종료할 수 없습니다. LINUX QUEST 로비로 돌아가려면 Dock의 '로비로 돌아가기' 버튼이나 상단 바 오른쪽 메뉴의 '로비로 나가기'를 사용하세요.\n")
            code = 0
        elif name in REGISTRY:
            if args[:1] == ["--help"]:
                spec = REGISTRY[name]
                tee.write(f"Usage: {spec.usage}\n{spec.summary}\n자세한 내용: man {name}\n")
                code = 0
            else:
                ctx = Ctx(env=env, name=name, args=args, stdin=stdin, out=tee, err=err, tty=tty, shell=self)
                try:
                    code = REGISTRY[name].handler(ctx)
                except FsError as exc:
                    code = ctx.fs_error(exc)
                except RecursionError:
                    code = ctx.error(f"{name}: 처리 한도를 초과했습니다.", "limit")
                reads = ctx.reads
                kinds.extend(ctx.kinds)
        elif name in UNSUPPORTED:
            err.write(UNSUPPORTED[name] + "\n")
            kinds.append("unsupported")
            code = 127
        else:
            suggestion = difflib.get_close_matches(name, list(REGISTRY), n=1, cutoff=0.75)
            message = f"{name}: command not found"
            if suggestion:
                message = f"Command '{name}' not found, did you mean:\n  command '{suggestion[0]}'\n" + message
            err.write(message + "\n")
            kinds.append("command_not_found")
            code = 127
        self._flush(out, err, kinds)
        if err is not out:
            self._flush(err, err if err.kind != "file" else Stream("null"), kinds)
        calls.append(Call(reads=reads, name=name, args=args, exit_code=code, pipeline=pipeline,
                          stdout_to=out.path if out.kind == "file" else None,
                          output=strip_ansi(capture.text())[:4000]))
        return code, capture.text()

    def _run_path(self, name: str, args, out: Stream, err: Stream, kinds) -> int:
        env = self.env
        path = normalize(name, env.cwd, env.vars.get("HOME", "/home/player"))
        node = env.fs.lookup(path)
        if node is None:
            err.write(f"bash: {name}: No such file or directory\n")
            kinds.append("no_such_file")
            return 127
        if node.is_dir:
            err.write(f"bash: {name}: Is a directory\n")
            kinds.append("is_a_directory")
            return 126
        if not can(node, "x"):
            err.write(f"bash: {name}: Permission denied\n")
            kinds.append("not_executable")
            return 126
        if node.binary is not None:
            if node.binary.get("kind") != "exe":
                err.write(f"bash: {name}: cannot execute binary file: Exec format error\n")
                kinds.append("exec_format")
                return 126
            out.write(node.binary.get("output", ""))
            return 0
        return self._run_script(name, node.content, out, err, kinds)

    def _run_script_cmd(self, shell_name: str, args, out: Stream, err: Stream, kinds) -> int:
        if not args or args[0].startswith("-"):
            err.write(f"{shell_name}: 가상 환경에서는 스크립트 파일 실행({shell_name} 파일.sh)만 지원합니다.\n")
            kinds.append("unsupported")
            return 2
        path = normalize(args[0], self.env.cwd)
        node = self.env.fs.lookup(path)
        if node is None or node.is_dir:
            err.write(f"{shell_name}: {args[0]}: No such file or directory\n")
            kinds.append("no_such_file")
            return 127
        if not can(node, "r"):
            err.write(f"{shell_name}: {args[0]}: Permission denied\n")
            kinds.append("permission_denied")
            return 126
        return self._run_script(args[0], node.content, out, err, kinds)

    def _run_script(self, name: str, content: str, out: Stream, err: Stream, kinds) -> int:
        lines = [line for line in content.split("\n") if line.strip() and not line.strip().startswith("#")]
        if len(lines) > MAX_SCRIPT_LINES:
            err.write(f"bash: {name}: 가상 스크립트는 최대 {MAX_SCRIPT_LINES}줄까지 실행합니다.\n")
            return 1
        code = 0
        for line in lines:
            if line.strip() in ("set -e", "set -eu", "set -euo pipefail"):
                continue
            code = self.run_nested(line.strip(), out, err)
        return code


class _Tee(Stream):
    """출력 대상과 기록용 버퍼에 동시에 쓴다."""

    def __init__(self, target: Stream, capture: Stream):
        super().__init__(target.kind, path=target.path, append=target.append)
        self.target = target
        self.capture = capture
        self.parts = target.parts

    def write(self, text: str):
        self.target.write(text)
        if self.capture.size < 8000:
            self.capture.write(text)

    def text(self) -> str:
        return self.target.text()
