"""파일·디렉터리 명령: ls, mkdir, rmdir, touch, cat, cp, mv, rm, chmod, find, du(파일 크기)."""
from __future__ import annotations

import copy
import fnmatch
import re

from ..environment import fmt_time
from ..system import human
from ..vfs import USER, FsError, Node, basename, can, mode_string, parent_of
from . import OptionError, command, join_lines, parse_opts, read_text

BLUE = "\x1b[01;34m"
GREEN = "\x1b[01;32m"
RED = "\x1b[01;31m"
RESET = "\x1b[0m"


def colorize(node: Node, name: str, tty: bool) -> str:
    if not tty:
        return name
    if node.is_dir:
        return f"{BLUE}{name}{RESET}"
    if node.archive is not None or name.endswith((".tar", ".tar.gz", ".tgz", ".gz")):
        return f"{RED}{name}{RESET}"
    if node.mode & 0o111:
        return f"{GREEN}{name}{RESET}"
    return name


def _long_line(node: Node, name: str, human_size: bool, tty: bool) -> str:
    links = 2 + sum(1 for child in (node.children or {}).values() if child.is_dir) if node.is_dir else 1
    size = human(node.size) if human_size else str(node.size)
    return (f"{mode_string(node)} {links:>2} {node.owner:<6} {node.group:<6} {size:>5} "
            f"{fmt_time(node.mtime)} {colorize(node, name, tty)}")


@command("ls", "디렉터리의 파일 목록을 보여줍니다.", "ls [-alhRtrd1A] [경로...]",
         options=[("-a", "숨김 파일(. 으로 시작)까지 표시"), ("-A", ". 과 .. 을 제외한 숨김 파일 표시"),
                  ("-l", "권한·소유자·크기·수정 시간을 자세히 표시"), ("-h", "-l과 함께 사람이 읽기 쉬운 크기"),
                  ("-R", "하위 디렉터리까지 재귀 표시"), ("-t", "수정 시간순 정렬"), ("-r", "역순 정렬"),
                  ("-d", "디렉터리 자체 정보 표시"), ("-1", "한 줄에 하나씩")],
         examples=["ls", "ls -a", "ls -la", "ls -lh /var/log"], category="탐색")
def cmd_ls(ctx):
    try:
        flags, operands = parse_opts(ctx, ctx.args, "alhRtrd1AF",
                                     long={"--all": "a", "--human-readable": "h", "--recursive": "R"})
    except OptionError:
        return 2
    fs = ctx.env.fs
    targets = operands or ["."]
    files, dirs, status = [], [], 0
    for raw in targets:
        path = ctx.path(raw)
        try:
            node = fs.resolve_checked(path, "ls", display=raw)
        except FsError as exc:
            msg = str(exc).replace("ls: ", "ls: cannot access '", 1).replace(f"{raw}:", f"{raw}':", 1)
            ctx.error(msg, exc.kind, 2)
            status = 2
            continue
        if node.is_dir and not flags.get("d"):
            dirs.append((raw, path, node))
        else:
            files.append((raw, node))

    def sort_entries(entries):
        if flags.get("t"):
            entries.sort(key=lambda item: (-item[1].mtime, item[0]))
        else:
            entries.sort(key=lambda item: item[0].lstrip(".").lower() or item[0])
        if flags.get("r"):
            entries.reverse()
        return entries

    def emit(entries, show_total: bool):
        if not entries:
            return
        if flags.get("l"):
            if show_total:
                blocks = sum((n.size + 1023) // 1024 if not n.is_dir else 4 for _, n in entries)
                ctx.line(f"total {human(blocks * 1024) if flags.get('h') else blocks}")
            for name, node in entries:
                ctx.line(_long_line(node, name, bool(flags.get("h")), ctx.tty))
        elif flags.get("1") or not ctx.tty:
            for name, node in entries:
                ctx.line(colorize(node, name, ctx.tty))
        else:
            ctx.line("  ".join(colorize(node, name, ctx.tty) for name, node in entries))

    emit(sort_entries([(raw, node) for raw, node in files]), False)
    multiple = len(targets) > 1 or flags.get("R")
    queue = sorted(dirs, key=lambda item: item[0])
    first = not files
    while queue:
        raw, path, node = queue.pop(0)
        if not can(node, "r"):
            ctx.error(f"ls: cannot open directory '{raw}': Permission denied", "permission_denied", 2)
            status = 2
            continue
        if multiple:
            if not first:
                ctx.line()
            ctx.line(f"{raw}:")
        first = False
        entries = []
        if flags.get("a"):
            entries.append((".", node))
            parent = fs.lookup(parent_of(path)) or node
            entries.append(("..", parent))
        children = [(name, child) for name, child in node.children.items()
                    if flags.get("a") or flags.get("A") or not name.startswith(".")]
        entries.extend(sort_entries(children))
        emit(entries, True)
        if flags.get("R"):
            subdirs = [(name, child) for name, child in sort_entries(children) if child.is_dir]
            prefix = raw.rstrip("/") if raw != "/" else ""
            queue = [(f"{prefix}/{name}" if raw != "." else f"./{name}", f"{path.rstrip('/')}/{name}", child)
                     for name, child in subdirs] + queue
    return status


@command("mkdir", "새 디렉터리를 만듭니다.", "mkdir [-p] [-v] 디렉터리...",
         options=[("-p", "상위 디렉터리까지 함께 만들고, 이미 있어도 오류를 내지 않음"), ("-v", "생성 결과 출력")],
         examples=["mkdir workspace", "mkdir -p projects/app/src"], category="파일")
def cmd_mkdir(ctx):
    try:
        flags, operands = parse_opts(ctx, ctx.args, "pv", long={"--parents": "p", "--verbose": "v"})
    except OptionError:
        return 1
    if not operands:
        return ctx.error("mkdir: missing operand\nTry 'mkdir --help' for more information.", "missing_operand")
    fs = ctx.env.fs
    status = 0
    for raw in operands:
        path = ctx.path(raw)
        try:
            if flags.get("p"):
                built = ""
                for part in [p for p in path.split("/") if p]:
                    built += "/" + part
                    node = fs.lookup(built)
                    if node is None:
                        fs.create(built, "dir", cmd="mkdir", shown=raw)
                        if flags.get("v"):
                            ctx.line(f"mkdir: created directory '{built}'")
                    elif not node.is_dir:
                        raise FsError(f"mkdir: cannot create directory '{raw}': Not a directory", "not_a_directory")
            else:
                if fs.lookup(path) is not None:
                    raise FsError(f"mkdir: cannot create directory '{raw}': File exists", "file_exists")
                parent = fs.lookup(parent_of(path))
                if parent is None:
                    raise FsError(f"mkdir: cannot create directory '{raw}': No such file or directory",
                                  "no_such_file")
                fs.create(path, "dir", cmd="mkdir", shown=raw)
                if flags.get("v"):
                    ctx.line(f"mkdir: created directory '{raw}'")
        except FsError as exc:
            message = str(exc)
            if "Permission denied" in message:
                message = f"mkdir: cannot create directory '{raw}': Permission denied"
            ctx.error(message, exc.kind)
            status = 1
    return status


@command("rmdir", "비어 있는 디렉터리를 삭제합니다.", "rmdir [-v] 디렉터리...",
         options=[("-v", "삭제 결과 출력"), ("-p", "비어 있는 상위 디렉터리까지 삭제")],
         examples=["rmdir old_dir"], category="파일")
def cmd_rmdir(ctx):
    try:
        flags, operands = parse_opts(ctx, ctx.args, "vp")
    except OptionError:
        return 1
    if not operands:
        return ctx.error("rmdir: missing operand\nTry 'rmdir --help' for more information.", "missing_operand")
    fs = ctx.env.fs
    status = 0
    for raw in operands:
        path = ctx.path(raw)
        chain = [path]
        if flags.get("p"):
            parts = [part for part in raw.split("/") if part]
            for size in range(len(parts) - 1, 0, -1):
                prefix = ("/" if raw.startswith("/") else "") + "/".join(parts[:size])
                chain.append(ctx.path(prefix))
        for target in chain:
            node = fs.lookup(target)
            if node is None:
                ctx.error(f"rmdir: failed to remove '{raw}': No such file or directory", "no_such_file")
                status = 1
                break
            if not node.is_dir:
                ctx.error(f"rmdir: failed to remove '{raw}': Not a directory", "not_a_directory")
                status = 1
                break
            if node.children:
                ctx.error(f"rmdir: failed to remove '{raw}': Directory not empty", "not_empty")
                status = 1
                break
            if target == ctx.env.cwd or target == "/":
                ctx.error(f"rmdir: failed to remove '{raw}': Device or resource busy", "busy")
                status = 1
                break
            try:
                fs.remove(target, cmd="rmdir", shown=raw)
            except FsError as exc:
                ctx.error(f"rmdir: failed to remove '{raw}': Permission denied", exc.kind)
                status = 1
                break
            if flags.get("v"):
                ctx.line(f"rmdir: removing directory, '{target}'")
    return status


@command("touch", "빈 파일을 만들거나 수정 시간을 갱신합니다.", "touch 파일...",
         examples=["touch README.md", "touch a.txt b.txt"], category="파일")
def cmd_touch(ctx):
    try:
        _, operands = parse_opts(ctx, ctx.args, "c")
    except OptionError:
        return 1
    if not operands:
        return ctx.error("touch: missing file operand\nTry 'touch --help' for more information.", "missing_operand")
    fs = ctx.env.fs
    status = 0
    for raw in operands:
        path = ctx.path(raw)
        node = fs.lookup(path)
        try:
            if node is None:
                if fs.lookup(parent_of(path)) is None:
                    raise FsError(f"touch: cannot touch '{raw}': No such file or directory", "no_such_file")
                fs.create(path, "file", cmd="touch", shown=raw)
            else:
                if node.owner != USER and not can(node, "w"):
                    raise FsError(f"touch: cannot touch '{raw}': Permission denied", "permission_denied")
                node.mtime = fs.now()
        except FsError as exc:
            message = str(exc)
            if "Permission denied" in message:
                message = f"touch: cannot touch '{raw}': Permission denied"
            ctx.error(message, exc.kind)
            status = 1
    return status


@command("cat", "파일 내용을 출력하거나 여러 파일을 이어 붙입니다.", "cat [-n] [파일...]",
         options=[("-n", "줄 번호 표시")], examples=["cat README.md", "cat -n notes.txt"], category="텍스트")
def cmd_cat(ctx):
    try:
        flags, operands = parse_opts(ctx, ctx.args, "nA", long={"--number": "n"})
    except OptionError:
        return 1
    chunks = []
    status = 0
    if not operands:
        chunks.append(ctx.stdin or "")
    for raw in operands:
        if raw == "-":
            chunks.append(ctx.stdin or "")
            continue
        node = ctx.env.fs.lookup(ctx.path(raw))
        content = read_text(ctx, raw)
        if content is None:
            status = 1
            continue
        if node is not None and (node.archive is not None or node.binary is not None):
            chunks.append(f"\x1b[2m[{raw}: 바이너리 파일입니다. 가상 환경에서는 내용 대신 요약만 표시합니다]\x1b[0m\n")
            continue
        chunks.append(content)
    text = "".join(chunks)
    if flags.get("n"):
        lines = text.split("\n")
        trailing = text.endswith("\n")
        if trailing:
            lines.pop()
        text = join_lines([f"{i:>6}\t{line}" for i, line in enumerate(lines, start=1)])
        if not trailing and lines:
            text = text[:-1]
    ctx.write(text)
    return status


def _copy_node(node: Node, now: int, preserve: bool) -> Node:
    clone = copy.deepcopy(node)
    if not preserve:
        stack = [clone]
        while stack:
            item = stack.pop()
            item.mtime = now
            item.owner = USER
            item.group = USER
            if item.children:
                stack.extend(item.children.values())
    return clone


def _inside(path: str, ancestor: str) -> bool:
    return path == ancestor or path.startswith(ancestor.rstrip("/") + "/")


@command("cp", "파일이나 디렉터리를 복사합니다.", "cp [-r] [-v] [-p] 원본... 대상",
         options=[("-r, -R", "디렉터리를 하위 내용까지 복사"), ("-v", "복사 결과 출력"), ("-p", "권한·시간 보존")],
         examples=["cp app.conf app.conf.bak", "cp -r project project_backup"], category="파일")
def cmd_cp(ctx):
    try:
        flags, operands = parse_opts(ctx, ctx.args, "rRvpaf", long={"--recursive": "r", "--verbose": "v"})
    except OptionError:
        return 1
    recursive = flags.get("r") or flags.get("R") or flags.get("a")
    return _transfer(ctx, operands, move=False, recursive=bool(recursive), verbose=bool(flags.get("v")),
                     preserve=bool(flags.get("p") or flags.get("a")))


@command("mv", "파일·디렉터리를 이동하거나 이름을 바꿉니다.", "mv [-v] 원본... 대상",
         options=[("-v", "이동 결과 출력"), ("-f", "확인 없이 덮어쓰기(가상 환경 기본 동작)")],
         examples=["mv draft.txt final.txt", "mv *.log logs/"], category="파일")
def cmd_mv(ctx):
    try:
        flags, operands = parse_opts(ctx, ctx.args, "vfn")
    except OptionError:
        return 1
    return _transfer(ctx, operands, move=True, recursive=True, verbose=bool(flags.get("v")), preserve=True)


def _transfer(ctx, operands, *, move: bool, recursive: bool, verbose: bool, preserve: bool) -> int:
    name = "mv" if move else "cp"
    fs = ctx.env.fs
    if not operands:
        return ctx.error(f"{name}: missing file operand\nTry '{name} --help' for more information.", "missing_operand")
    if len(operands) == 1:
        return ctx.error(f"{name}: missing destination file operand after '{operands[0]}'\n"
                         f"Try '{name} --help' for more information.", "missing_operand")
    *sources, dest_raw = operands
    dest = ctx.path(dest_raw)
    dest_node = fs.lookup(dest)
    if len(sources) > 1 and (dest_node is None or not dest_node.is_dir):
        return ctx.error(f"{name}: target '{dest_raw}' is not a directory", "not_a_directory")
    status = 0
    for raw in sources:
        src = ctx.path(raw)
        try:
            node = fs.resolve_checked(src, name, display=raw)
        except FsError:
            verb = "stat" if name == "cp" else "stat"
            ctx.error(f"{name}: cannot {verb} '{raw}': No such file or directory", "no_such_file")
            status = 1
            continue
        if node.is_dir and not recursive:
            ctx.error(f"cp: -r not specified; omitting directory '{raw}'", "needs_recursive")
            status = 1
            continue
        if not move and not can(node, "r"):
            ctx.error(f"cp: cannot open '{raw}' for reading: Permission denied", "permission_denied")
            status = 1
            continue
        target = dest
        current = fs.lookup(dest)
        if current is not None and current.is_dir:
            target = dest.rstrip("/") + "/" + basename(src) if dest != "/" else "/" + basename(src)
        if src == "/" or src == ctx.env.vars.get("HOME") and move:
            ctx.error(f"{name}: cannot move '{raw}': Device or resource busy", "busy")
            status = 1
            continue
        if target == src:
            ctx.error(f"{name}: '{raw}' and '{dest_raw}' are the same file", "same_file")
            status = 1
            continue
        if node.is_dir and _inside(target, src):
            if move:
                ctx.error(f"mv: cannot move '{raw}' to a subdirectory of itself, '{dest_raw}'", "invalid_argument")
            else:
                ctx.error(f"cp: cannot copy a directory, '{raw}', into itself, '{dest_raw}'", "invalid_argument")
            status = 1
            continue
        existing = fs.lookup(target)
        if existing is not None:
            if existing.is_dir and not node.is_dir:
                ctx.error(f"{name}: cannot overwrite directory '{target}' with non-directory", "is_a_directory")
                status = 1
                continue
            if not existing.is_dir and node.is_dir:
                ctx.error(f"{name}: cannot overwrite non-directory '{target}' with directory '{raw}'",
                          "not_a_directory")
                status = 1
                continue
            if existing.is_dir and existing.children:
                ctx.error(f"{name}: cannot move '{raw}' to '{target}': Directory not empty", "not_empty")
                status = 1
                continue
            if not existing.is_dir and not can(existing, "w"):
                ctx.error(f"{name}: cannot create regular file '{target}': Permission denied", "permission_denied")
                status = 1
                continue
        if fs.lookup(parent_of(target)) is None:
            ctx.error(f"{name}: cannot create regular file '{dest_raw}': No such file or directory", "no_such_file")
            status = 1
            continue
        try:
            if move:
                if _inside(ctx.env.cwd, src):
                    pass  # 현재 디렉터리 이동은 허용(실제 bash도 이동 후 경로가 바뀐다)
                detached = fs.remove(src, cmd="mv", shown=raw)
                try:
                    fs.attach(target, detached, cmd="mv", shown=dest_raw)
                except FsError:
                    fs.attach(src, detached, cmd="mv", shown=raw)
                    raise
                detached.mtime = detached.mtime if preserve else fs.now()
                if _inside(ctx.env.cwd, src):
                    ctx.env.cwd = target + ctx.env.cwd[len(src):]
            else:
                fs.validate_attach(target, node)
                clone = _copy_node(node, fs.now(), preserve)
                fs.attach(target, clone, cmd="cp", shown=dest_raw)
        except FsError as exc:
            ctx.fs_error(exc)
            status = 1
            continue
        if verbose:
            ctx.line(f"{'renamed ' if move else ''}'{raw}' -> '{target if dest_node and dest_node.is_dir else dest_raw}'")
    return status


@command("rm", "파일이나 디렉터리를 삭제합니다.", "rm [-r] [-f] [-v] 대상...",
         options=[("-r, -R", "디렉터리와 하위 내용까지 삭제"), ("-f", "없는 파일이어도 오류 없이 진행"),
                  ("-v", "삭제 결과 출력")],
         examples=["rm temp.txt", "rm -r old_logs", "rm *.tmp"], category="파일")
def cmd_rm(ctx):
    try:
        flags, operands = parse_opts(ctx, ctx.args, "rRfvid", long={"--recursive": "r", "--force": "f"})
    except OptionError:
        return 1
    recursive = flags.get("r") or flags.get("R")
    force = flags.get("f")
    if not operands:
        if force:
            return 0
        return ctx.error("rm: missing operand\nTry 'rm --help' for more information.", "missing_operand")
    fs = ctx.env.fs
    status = 0
    for raw in operands:
        path = ctx.path(raw)
        if path == "/":
            ctx.error("rm: it is dangerous to operate recursively on '/'\n"
                      "rm: use --no-preserve-root to override this failsafe", "blocked")
            status = 1
            continue
        if basename(raw) in (".", ".."):
            ctx.error(f"rm: refusing to remove '.' or '..' directory: skipping '{raw}'", "invalid_argument")
            status = 1
            continue
        node = fs.lookup(path)
        if node is None:
            if not force:
                ctx.error(f"rm: cannot remove '{raw}': No such file or directory", "no_such_file")
                status = 1
            continue
        if node.is_dir and not recursive:
            if flags.get("d") and not node.children:
                pass
            else:
                ctx.error(f"rm: cannot remove '{raw}': Is a directory", "is_a_directory")
                status = 1
                continue
        if node.is_dir and _inside(ctx.env.vars.get("HOME", "/home/player"), path):
            ctx.error(f"rm: refusing to remove '{raw}': 홈 디렉터리와 상위 경로는 가상 환경에서 보호됩니다.", "blocked")
            status = 1
            continue
        if node.is_dir:
            blocked = [p for p, n in fs.walk(path) if n.is_dir and n is not node and not can(n, "w")]
            if blocked:
                ctx.error(f"rm: cannot remove '{blocked[0]}': Permission denied", "permission_denied")
                status = 1
                continue
        try:
            fs.remove(path, cmd="rm", shown=raw)
        except FsError as exc:
            ctx.fs_error(exc)
            status = 1
            continue
        if flags.get("v"):
            ctx.line(f"removed {'directory ' if node.is_dir else ''}'{raw}'")
    return status


CHMOD_SYMBOLIC = re.compile(r"^([ugoa]*)([+\-=])([rwxX]*)$")


def apply_mode(current: int, spec: str, is_dir: bool) -> int | None:
    if re.fullmatch(r"[0-7]{1,4}", spec):
        return int(spec, 8) & 0o777
    mode = current
    for clause in spec.split(","):
        match = CHMOD_SYMBOLIC.match(clause)
        if not match:
            return None
        who, op, perms = match.groups()
        who = who or "a"
        if "a" in who:
            who = "ugo"
        bits = 0
        for perm in perms:
            value = {"r": 4, "w": 2, "x": 1, "X": 1 if (is_dir or current & 0o111) else 0}[perm]
            for target in who:
                shift = {"u": 6, "g": 3, "o": 0}[target]
                bits |= value << shift
        if op == "+":
            mode |= bits
        elif op == "-":
            mode &= ~bits
        else:
            mask = 0
            for target in who:
                mask |= 0o7 << {"u": 6, "g": 3, "o": 0}[target]
            mode = (mode & ~mask) | bits
    return mode & 0o777


@command("chmod", "파일 권한을 변경합니다.", "chmod [-R] [-v] 모드 파일...",
         options=[("모드(8진수)", "예: 755 = rwxr-xr-x, 644 = rw-r--r--"),
                  ("모드(기호)", "예: u+x, go-w, a=r, +x"), ("-R", "하위 파일까지 변경"), ("-v", "변경 결과 출력")],
         examples=["chmod +x deploy.sh", "chmod 600 secret.key", "chmod -R 755 bin"], category="권한")
def cmd_chmod(ctx):
    args = list(ctx.args)
    recursive = False
    verbose = False
    rest = []
    for arg in args:
        if arg in ("-R", "--recursive"):
            recursive = True
        elif arg in ("-v", "--verbose"):
            verbose = True
        elif arg.startswith("-") and not CHMOD_SYMBOLIC.match(arg.split(",")[0]):
            return ctx.error(f"chmod: invalid option -- '{arg[1:2]}'\nTry 'chmod --help' for more information.",
                             "invalid_option")
        else:
            rest.append(arg)
    if len(rest) < 2:
        if not rest:
            return ctx.error("chmod: missing operand\nTry 'chmod --help' for more information.", "missing_operand")
        return ctx.error(f"chmod: missing operand after '{rest[0]}'\nTry 'chmod --help' for more information.",
                         "missing_operand")
    spec, *targets = rest
    if apply_mode(0o644, spec, False) is None:
        return ctx.error(f"chmod: invalid mode: '{spec}'\nTry 'chmod --help' for more information.", "invalid_mode")
    fs = ctx.env.fs
    status = 0
    for raw in targets:
        path = ctx.path(raw)
        try:
            node = fs.resolve_checked(path, "chmod", display=raw)
        except FsError:
            ctx.error(f"chmod: cannot access '{raw}': No such file or directory", "no_such_file")
            status = 1
            continue
        items = list(fs.walk(path)) if recursive and node.is_dir else [(path, node)]
        for item_path, item in items:
            if item.owner != USER:
                ctx.error(f"chmod: changing permissions of '{raw}': Operation not permitted", "permission_denied")
                status = 1
                break
            old = item.mode
            item.mode = apply_mode(item.mode, spec, item.is_dir)
            if verbose:
                ctx.line(f"mode of '{item_path}' changed from {old:04o} to {item.mode:04o}")
    return status


SIZE_PATTERN = re.compile(r"^([+-]?)(\d+)([ckMG]?)$")


@command("find", "조건에 맞는 파일을 찾습니다.", "find [경로...] [-name 패턴] [-iname 패턴] [-type f|d] [-size +N[kMG]] [-maxdepth N]",
         options=[("-name 패턴", "이름 패턴(* ? 사용 가능, 따옴표로 감싸기 권장)"), ("-iname 패턴", "대소문자 무시"),
                  ("-type f|d", "파일(f) 또는 디렉터리(d)만"), ("-size +N[kMG]", "크기 조건(+보다 큼, -보다 작음)"),
                  ("-maxdepth N", "탐색 깊이 제한"), ("-mindepth N", "최소 깊이"), ("-perm 모드", "권한이 정확히 일치")],
         examples=['find . -name "*.log"', "find /var -type f -name app.log", "find / -size +100M"], category="탐색")
def cmd_find(ctx):
    args = list(ctx.args)
    roots = []
    while args and not args[0].startswith("-"):
        roots.append(args.pop(0))
    roots = roots or ["."]
    tests = []
    maxdepth = None
    mindepth = 0
    while args:
        opt = args.pop(0)
        if opt in ("-exec", "-execdir", "-ok", "-delete", "-fprint"):
            return ctx.error(f"find: '{opt}'는 가상 환경에서 지원하지 않습니다. 결과를 파이프(|)나 다른 명령으로 처리하세요.",
                             "unsupported")
        if opt == "-print":
            continue
        if opt not in ("-name", "-iname", "-type", "-size", "-maxdepth", "-mindepth", "-perm", "-path"):
            return ctx.error(f"find: unknown predicate `{opt}'", "invalid_option")
        if not args:
            return ctx.error(f"find: missing argument to `{opt}'", "missing_operand")
        value = args.pop(0)
        if opt == "-maxdepth" or opt == "-mindepth":
            if not value.isdigit():
                return ctx.error(f"find: Expected a positive decimal integer argument to {opt}, but got `{value}'",
                                 "invalid_argument")
            if opt == "-maxdepth":
                maxdepth = int(value)
            else:
                mindepth = int(value)
            continue
        if opt == "-type" and value not in ("f", "d"):
            return ctx.error(f"find: Unknown argument to -type: {value}", "invalid_argument")
        if opt == "-size" and not SIZE_PATTERN.match(value):
            return ctx.error(f"find: invalid -size type `{value}'", "invalid_argument")
        if opt == "-perm" and not re.fullmatch(r"-?[0-7]{3,4}", value):
            return ctx.error(f"find: invalid mode `{value}'", "invalid_argument")
        tests.append((opt, value))

    def matches(name: str, path: str, node: Node) -> bool:
        for opt, value in tests:
            if opt == "-name" and not fnmatch.fnmatchcase(name, value):
                return False
            if opt == "-iname" and not fnmatch.fnmatchcase(name.lower(), value.lower()):
                return False
            if opt == "-path" and not fnmatch.fnmatchcase(path, value):
                return False
            if opt == "-type" and (value == "d") != node.is_dir:
                return False
            if opt == "-perm":
                want = int(value.lstrip("-"), 8)
                if value.startswith("-"):
                    if node.mode & want != want:
                        return False
                elif node.mode != want:
                    return False
            if opt == "-size":
                sign, number, unit = SIZE_PATTERN.match(value).groups()
                factor = {"c": 1, "k": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "": 512}[unit]
                size_units = -(-node.size // factor)
                limit = int(number)
                if sign == "+" and not size_units > limit:
                    return False
                if sign == "-" and not size_units < limit:
                    return False
                if sign == "" and size_units != limit:
                    return False
        return True

    fs = ctx.env.fs
    status = 0
    for raw in roots:
        path = ctx.path(raw)
        try:
            start = fs.resolve_checked(path, "find", display=raw)
        except FsError:
            ctx.error(f"find: '{raw}': No such file or directory", "no_such_file")
            status = 1
            continue
        stack = [(raw, start, 0)]
        while stack:
            shown, node, depth = stack.pop()
            name = basename(shown) if shown not in (".", "/") else shown
            if depth >= mindepth and matches(name if depth else basename(ctx.path(shown)) or "/", shown, node):
                ctx.line(shown)
            if node.is_dir and (maxdepth is None or depth < maxdepth):
                if not can(node, "r") or not can(node, "x"):
                    ctx.error(f"find: '{shown}': Permission denied", "permission_denied")
                    status = 1
                    continue
                for child_name in sorted(node.children, reverse=True):
                    child_shown = (shown.rstrip("/") + "/" + child_name) if shown != "/" else "/" + child_name
                    stack.append((child_shown, node.children[child_name], depth + 1))
    return status
