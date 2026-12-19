"""텍스트 처리 명령: head, tail, grep, wc, sort, uniq."""
from __future__ import annotations

import re

from ..safe_regex import Budget, BudgetExceeded, GrepPattern, PatternError
from ..system import parse_human
from ..vfs import FsError, can
from . import OptionError, command, join_lines, parse_opts, read_text, split_lines

MAX_LINE_FOR_REGEX = 4000


def _inputs(ctx, operands: list[str]):
    """(이름, 텍스트) 목록. 피연산자가 없으면 표준입력."""
    if not operands:
        yield None, ctx.stdin or ""
        return
    for raw in operands:
        if raw == "-":
            yield "(standard input)", ctx.stdin or ""
            continue
        content = read_text(ctx, raw)
        if content is not None:
            yield raw, content


def _count_arg(ctx, flags, default=10):
    value = flags.get("n", flags.get("#", default))
    text = str(value)
    plus = text.startswith("+")
    if not text.lstrip("+-").isdigit():
        ctx.error(f"{ctx.name}: invalid number of lines: '{text}'", "invalid_argument")
        return None, False
    return int(text.lstrip("+-")), plus


@command("head", "파일의 앞부분(기본 10줄)을 출력합니다.", "head [-n 줄수] [파일...]",
         options=[("-n N, -N", "앞에서 N줄 출력")], examples=["head app.log", "head -n 3 app.log"], category="텍스트")
def cmd_head(ctx):
    try:
        flags, operands = parse_opts(ctx, ctx.args, "q", valued="n", allow_numeric=True,
                                     long={"--lines": "n"})
    except OptionError:
        return 1
    count, _ = _count_arg(ctx, flags)
    if count is None:
        return 1
    status = 0
    sources = list(_inputs(ctx, operands))
    if operands and len(sources) < len(operands):
        status = 1
    for index, (name, text) in enumerate(sources):
        if len(operands) > 1:
            ctx.line(("" if index == 0 else "\n") + f"==> {name} <==")
        ctx.write(join_lines(split_lines(text)[:count]))
    return status


@command("tail", "파일의 뒷부분(기본 10줄)을 출력합니다.", "tail [-n 줄수|+시작줄] [파일...]",
         options=[("-n N, -N", "끝에서 N줄 출력"), ("-n +N", "N번째 줄부터 끝까지")],
         examples=["tail app.log", "tail -n 5 /var/log/playmate/app.log"], category="텍스트")
def cmd_tail(ctx):
    if "-f" in ctx.args or "-F" in ctx.args:
        return ctx.error("tail: -f(실시간 추적)는 가상 환경에서 지원하지 않습니다. tail -n 으로 마지막 줄을 확인하세요.",
                         "unsupported")
    try:
        flags, operands = parse_opts(ctx, ctx.args, "q", valued="n", allow_numeric=True,
                                     long={"--lines": "n"})
    except OptionError:
        return 1
    count, plus = _count_arg(ctx, flags)
    if count is None:
        return 1
    sources = list(_inputs(ctx, operands))
    status = 1 if operands and len(sources) < len(operands) else 0
    for index, (name, text) in enumerate(sources):
        if len(operands) > 1:
            ctx.line(("" if index == 0 else "\n") + f"==> {name} <==")
        lines = split_lines(text)
        picked = lines[max(count - 1, 0):] if plus else (lines[-count:] if count else [])
        ctx.write(join_lines(picked))
    return status


def compile_grep(ctx, pattern: str, *, extended: bool, fixed: bool, ignore_case: bool, word: bool):
    """사용자 패턴은 Python re(백트래킹)가 아닌 선형 시간 엔진(safe_regex)으로 컴파일한다(ReDoS 방지)."""
    try:
        return GrepPattern(pattern, extended=extended, fixed=fixed, ignore_case=ignore_case, word=word)
    except PatternError as exc:
        ctx.error(str(exc), exc.kind)
        return None


@command("grep", "텍스트에서 패턴과 일치하는 줄을 찾습니다.", "grep [-icvnrlwEFoh] 패턴 [파일...]",
         options=[("-i", "대소문자 무시"), ("-v", "일치하지 않는 줄"), ("-c", "일치한 줄 수만 출력"),
                  ("-n", "줄 번호 표시"), ("-r, -R", "디렉터리 재귀 검색"), ("-l", "일치한 파일 이름만"),
                  ("-w", "단어 단위 일치"), ("-E", "확장 정규식(| + ? 등)"), ("-F", "고정 문자열"),
                  ("-o", "일치한 부분만 출력"), ("-h", "파일 이름 생략")],
         examples=["grep ERROR app.log", "grep -c ERROR app.log", "grep -i timeout *.log",
                   "grep -r TODO projects", 'grep -E "ERROR|WARN" app.log'], category="텍스트")
def cmd_grep(ctx):
    try:
        flags, operands = parse_opts(ctx, ctx.args, "icvnrRlLwEFohsHq", valued="e",
                                     long={"--ignore-case": "i", "--count": "c", "--invert-match": "v",
                                           "--line-number": "n", "--recursive": "r", "--color": "C",
                                           "--colour": "C", "--regexp": "e"})
    except OptionError:
        return 2
    if "e" in flags:
        pattern = flags["e"]
    elif operands:
        pattern = operands.pop(0)
    else:
        return ctx.error("Usage: grep [OPTION]... PATTERNS [FILE]...\nTry 'grep --help' for more information.",
                         "missing_operand", 2)
    regex = compile_grep(ctx, pattern, extended=bool(flags.get("E")), fixed=bool(flags.get("F")),
                         ignore_case=bool(flags.get("i")), word=bool(flags.get("w")))
    if regex is None:
        return 2
    recursive = flags.get("r") or flags.get("R")
    fs = ctx.env.fs
    sources: list[tuple[str | None, str]] = []
    status_error = False
    if recursive:
        for raw in operands or ["."]:
            path = ctx.path(raw)
            try:
                node = fs.resolve_checked(path, "grep", display=raw)
            except FsError:
                ctx.error(f"grep: {raw}: No such file or directory", "no_such_file")
                status_error = True
                continue
            if not node.is_dir:
                content = read_text(ctx, raw)
                if content is not None:
                    sources.append((raw, content))
                continue
            for file_path, item in fs.walk(path):
                if item.is_dir:
                    continue
                shown = raw.rstrip("/") + file_path[len(path.rstrip("/")):] if path != "/" else file_path
                if raw == ".":
                    shown = file_path[len(path.rstrip("/")) + 1:]
                if not can(item, "r"):
                    ctx.error(f"grep: {shown}: Permission denied", "permission_denied")
                    status_error = True
                    continue
                if item.archive is not None or item.binary is not None:
                    continue
                sources.append((shown, item.content))
        multi = True
    else:
        for raw in operands:
            node = fs.lookup(ctx.path(raw))
            if node is not None and node.is_dir:
                ctx.error(f"grep: {raw}: Is a directory", "is_a_directory")
                status_error = True
                continue
            content = read_text(ctx, raw)
            if content is None:
                status_error = True
                continue
            sources.append((raw, content))
        if not operands:
            sources.append((None, ctx.stdin or ""))
        multi = len(operands) > 1
    if flags.get("h"):
        multi = False
    if flags.get("H"):
        multi = True
    color = ctx.tty
    matched_any = False
    budget = Budget()
    try:
        return _grep_lines(ctx, flags, regex, sources, multi, color, budget, status_error)
    except BudgetExceeded:
        return ctx.error("grep: 검색 작업량이 제한을 넘었습니다(성능 보호). 패턴을 단순하게 하거나 대상 파일을 줄여주세요.",
                         "limit", 2)


def _grep_lines(ctx, flags, regex, sources, multi, color, budget, status_error):
    matched_any = False
    for name, text in sources:
        count = 0
        for number, line in enumerate(split_lines(text), start=1):
            probe = line[:MAX_LINE_FOR_REGEX]
            found = regex.search(probe, 0, budget) is not None
            if found == bool(flags.get("v")):
                continue
            count += 1
            matched_any = True
            if flags.get("q"):
                return 0
            if flags.get("c") or flags.get("l") or flags.get("L"):
                continue
            prefix = ""
            if multi and name:
                prefix += (f"\x1b[35m{name}\x1b[0m\x1b[36m:\x1b[0m" if color else f"{name}:")
            if flags.get("n"):
                prefix += (f"\x1b[32m{number}\x1b[0m\x1b[36m:\x1b[0m" if color else f"{number}:")
            if flags.get("o") and not flags.get("v"):
                for start, end in regex.finditer(probe, budget):
                    piece = probe[start:end]
                    ctx.line(prefix + (f"\x1b[01;31m{piece}\x1b[0m" if color else piece))
                continue
            if color and not flags.get("v"):
                line = _highlight(probe, regex.finditer(probe, budget)) + line[len(probe):]
            ctx.line(prefix + line)
        if flags.get("c"):
            ctx.line((f"{name}:" if multi and name else "") + str(count))
        elif flags.get("l") and count:
            ctx.line(name or "(standard input)")
        elif flags.get("L") and not count:
            ctx.line(name or "(standard input)")
    if status_error and not matched_any:
        return 2
    return 0 if matched_any else 1


@command("wc", "줄·단어·바이트 수를 셉니다.", "wc [-lwcm] [파일...]",
         options=[("-l", "줄 수"), ("-w", "단어 수"), ("-c", "바이트 수"), ("-m", "문자 수")],
         examples=["wc -l app.log", "grep ERROR app.log | wc -l"], category="텍스트")
def cmd_wc(ctx):
    try:
        flags, operands = parse_opts(ctx, ctx.args, "lwcm", long={"--lines": "l", "--words": "w", "--bytes": "c"})
    except OptionError:
        return 1
    selected = [key for key in "lwcm" if flags.get(key)] or ["l", "w", "c"]
    rows = []
    status = 0
    sources = list(_inputs(ctx, operands))
    if operands and len(sources) < len(operands):
        status = 1
    for name, text in sources:
        values = {"l": text.count("\n"), "w": len(text.split()), "c": len(text.encode("utf-8")), "m": len(text)}
        rows.append(([values[key] for key in selected], name))
    if len(rows) > 1:
        totals = [sum(row[0][i] for row in rows) for i in range(len(selected))]
        rows.append((totals, "total"))
    if not rows:
        return status
    single = len(selected) == 1 and len(rows) == 1
    width = 1 if single else max(len(str(v)) for row in rows for v in row[0])
    if not operands and not single:
        width = max(width, 7)
    for values, name in rows:
        text = " ".join(f"{v:>{width}}" for v in values)
        ctx.line(text + (f" {name}" if name else ""))
    return status


def _sort_key_fn(flags):
    field = flags.get("k")
    sep = flags.get("t")

    def extract(line: str) -> str:
        if not field:
            return line
        spec = str(field).split(",")[0]
        index = int(re.match(r"\d+", spec).group(0)) - 1 if re.match(r"\d+", spec) else 0
        parts = line.split(sep) if sep else line.split()
        return parts[index] if index < len(parts) else ""

    if flags.get("n"):
        def key(line):
            match = re.match(r"\s*(-?\d+(?:\.\d+)?)", extract(line))
            return (float(match.group(1)) if match else 0.0, line)
    elif flags.get("h"):
        def key(line):
            return (parse_human(extract(line).split()[0] if extract(line).split() else ""), line)
    elif flags.get("f"):
        def key(line):
            return (extract(line).lower(), line)
    else:
        def key(line):
            return (extract(line), line)
    return key


@command("sort", "줄 단위로 정렬합니다.", "sort [-rnhuf] [-k N] [-t 구분자] [파일...]",
         options=[("-r", "역순"), ("-n", "숫자 크기순"), ("-h", "사람이 읽는 크기순(1K, 2M, 3G)"),
                  ("-u", "중복 제거"), ("-f", "대소문자 무시"), ("-k N", "N번째 필드 기준"), ("-t 문자", "필드 구분자")],
         examples=["sort names.txt", "sort -n scores.txt", "sort -t, -k2 -n data.csv", "du -sh * | sort -h"],
         category="텍스트")
def cmd_sort(ctx):
    try:
        flags, operands = parse_opts(ctx, ctx.args, "rnhufb", valued="kt",
                                     long={"--reverse": "r", "--numeric-sort": "n", "--unique": "u",
                                           "--human-numeric-sort": "h", "--key": "k", "--field-separator": "t"})
    except OptionError:
        return 2
    if "k" in flags and not re.match(r"^\d+(,\d+)?[nrh]*$", str(flags["k"])):
        return ctx.error(f"sort: invalid number at field start: invalid count at start of '{flags['k']}'",
                         "invalid_argument", 2)
    if "k" in flags and str(flags["k"]).rstrip("0123456789,").endswith("n"):
        flags["n"] = True
    if "t" in flags and len(str(flags["t"])) != 1:
        return ctx.error("sort: multi-character tab", "invalid_argument", 2)
    lines = []
    status = 0
    sources = list(_inputs(ctx, operands))
    if operands and len(sources) < len(operands):
        status = 2
    for _, text in sources:
        lines.extend(split_lines(text))
    key = _sort_key_fn(flags)
    lines.sort(key=key, reverse=bool(flags.get("r")))
    if flags.get("u"):
        seen = set()
        unique = []
        for line in lines:
            marker = key(line)[0] if (flags.get("n") or flags.get("f") or flags.get("k")) else line
            if marker in seen:
                continue
            seen.add(marker)
            unique.append(line)
        lines = unique
    ctx.write(join_lines(lines))
    return status


@command("uniq", "연속으로 중복된 줄을 하나로 합칩니다(보통 sort 뒤에 사용).", "uniq [-cdui] [파일]",
         options=[("-c", "각 줄의 반복 횟수 표시"), ("-d", "중복된 줄만"), ("-u", "한 번만 나온 줄만"),
                  ("-i", "대소문자 무시")],
         examples=["sort access.log | uniq", "sort ips.txt | uniq -c | sort -rn"], category="텍스트")
def cmd_uniq(ctx):
    try:
        flags, operands = parse_opts(ctx, ctx.args, "cdui", long={"--count": "c"})
    except OptionError:
        return 1
    if len(operands) > 1:
        return ctx.error("uniq: 가상 환경에서는 출력 파일 인자를 지원하지 않습니다. > 리다이렉션을 사용하세요.",
                         "unsupported")
    sources = list(_inputs(ctx, operands))
    if not sources:
        return 1
    lines = split_lines(sources[0][1])
    groups: list[list] = []
    for line in lines:
        marker = line.lower() if flags.get("i") else line
        if groups and groups[-1][0] == marker:
            groups[-1][2] += 1
        else:
            groups.append([marker, line, 1])
    for _, line, count in groups:
        if flags.get("d") and count < 2:
            continue
        if flags.get("u") and count > 1:
            continue
        ctx.line(f"{count:>7} {line}" if flags.get("c") else line)
    return 0


def _highlight(text: str, spans: list[tuple[int, int]]) -> str:
    out, last = [], 0
    for start, end in spans:
        out.append(text[last:start])
        out.append(f"\x1b[01;31m{text[start:end]}\x1b[0m")
        last = end
    out.append(text[last:])
    return "".join(out)
