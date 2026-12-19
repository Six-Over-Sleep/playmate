"""gcc / make 교육용 가상 빌드 엔진.

실제 C 컴파일러를 실행하지 않는다. 준비된 교육용 소스의 구조(중괄호 균형, 세미콜론, include,
함수 정의·호출)를 분석해 컴파일/링크 결과와 가상 실행 결과를 만든다.
산술식 평가는 Python eval을 쓰지 않고 정수 사칙연산만 해석한다.
"""
from __future__ import annotations

import ast
import re

from ..vfs import FsError, basename, can, parent_of
from . import command, read_text

LIBC = {"printf", "puts", "putchar", "scanf", "malloc", "free", "strlen", "strcmp", "strcpy", "memcpy",
        "memset", "exit", "fprintf", "sprintf", "snprintf", "abs", "atoi", "sizeof", "return", "if", "for",
        "while", "switch"}
SIM_NOTE = "\x1b[2m[시뮬레이션] 실제 C 컴파일러가 아닌 교육용 가상 빌드 엔진의 결과입니다.\x1b[0m"
FUNC_DEF = re.compile(r"^\s*(?:static\s+)?(?:int|void|double|float|char\s*\*?|long)\s+\**(\w+)\s*\(([^)]*)\)\s*\{?\s*$")
PROTO = re.compile(r"^\s*(?:extern\s+)?(?:int|void|double|float|char\s*\*?|long)\s+\**(\w+)\s*\([^)]*\)\s*;\s*$")
CALL = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
CONTROL = ("if", "for", "while", "switch", "else", "do")


class CompileError(Exception):
    pass


def _strip_comments(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), src, flags=re.S)
    return re.sub(r"//[^\n]*", "", src)


def analyze(src: str, filename: str, fs, src_dir: str, include_dirs: list[str]) -> dict:
    """소스 하나를 '컴파일'한다. 오류 시 gcc 형식 메시지로 CompileError."""
    code = _strip_comments(src)
    lines = code.split("\n")
    errors = []
    depth = 0
    for number, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("#include"):
            match = re.match(r'#include\s+(["<])([^">]+)[">]', stripped)
            if not match:
                errors.append(f"{filename}:{number}:10: error: #include expects \"FILENAME\" or <FILENAME>")
                continue
            if match.group(1) == '"':
                header = match.group(2)
                candidates = [src_dir.rstrip("/") + "/" + header] + [d.rstrip("/") + "/" + header for d in include_dirs]
                if not any(fs.lookup(c) is not None for c in candidates):
                    errors.append(f"{filename}:{number}:10: fatal error: {header}: No such file or directory\n"
                                  f"    {number} | {stripped}\n"
                                  "compilation terminated.")
                    break
            continue
        depth += stripped.count("{") - stripped.count("}")
        if depth < 0:
            errors.append(f"{filename}:{number}:1: error: expected identifier or '(' before '}}' token")
            break
        if depth >= 1 and stripped and not stripped.startswith("#") and not stripped.endswith((";", "{", "}", ":", ",")):
            head = re.match(r"(\w+)", stripped)
            if head and head.group(1) in CONTROL:
                continue
            nxt = next((l.strip() for l in lines[number:] if l.strip()), "")
            if nxt.startswith("{") or FUNC_DEF.match(line):
                continue
            errors.append(f"{filename}:{number}:{len(line.rstrip()) + 1}: error: expected ';' before "
                          f"'{nxt.split()[0] if nxt else '}'}' token\n    {number} | {line.rstrip()}\n"
                          f"      | {' ' * len(line.rstrip())}^\n      | {' ' * len(line.rstrip())};")
            break
    if not errors and depth != 0:
        errors.append(f"{filename}:{len(lines)}:1: error: expected declaration or statement at end of input")
    if errors:
        raise CompileError("\n".join(errors))
    functions: dict[str, dict] = {}
    current = None
    body: list[str] = []
    level = 0
    for line in lines:
        if current is None:
            match = FUNC_DEF.match(line)
            if match and not PROTO.match(line):
                current = {"name": match.group(1), "params": [p.strip().split()[-1].lstrip("*")
                                                                for p in match.group(2).split(",")
                                                                if p.strip() and p.strip() != "void"]}
                level = line.count("{") - line.count("}")
                body = []
                if level == 0:
                    level = 0  # 다음 줄의 { 대기
                continue
        else:
            level += line.count("{") - line.count("}")
            if line.strip() not in ("{",):
                body.append(line)
            if level <= 0 and "}" in line:
                current["body"] = body[:-1] if body and body[-1].strip() == "}" else body
                functions[current["name"]] = current
                current = None
    calls = set()
    for fn in functions.values():
        for line in fn["body"]:
            for name in CALL.findall(re.sub(r'"(?:\\.|[^"\\])*"', '""', line)):
                if name not in LIBC:
                    calls.add(name)
    return {"defines": sorted(functions), "functions": functions, "calls": sorted(calls), "source": filename}


class _Arith(ast.NodeVisitor):
    def __init__(self, names: dict[str, int]):
        self.names = names

    def evaluate(self, node):
        if isinstance(node, ast.Expression):
            return self.evaluate(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, int):
            return node.value
        if isinstance(node, ast.Name) and node.id in self.names:
            return self.names[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -self.evaluate(node.operand)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Div, ast.Mod)):
            left, right = self.evaluate(node.left), self.evaluate(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if right == 0:
                raise ValueError("division by zero")
            return int(left / right) if isinstance(node.op, (ast.Div, ast.FloorDiv)) else left % right
        raise ValueError("unsupported expression")


def _eval_expr(expr: str, functions: dict, names: dict[str, int], depth: int = 0) -> int:
    expr = expr.strip()
    if depth > 4 or len(expr) > 120:
        raise ValueError("too complex")
    match = re.fullmatch(r"(\w+)\s*\((.*)\)", expr)
    if match and match.group(1) in functions:
        fn = functions[match.group(1)]
        args = [a for a in _split_args(match.group(2))]
        values = [_eval_expr(a, functions, names, depth + 1) for a in args]
        scope = dict(zip(fn["params"], values))
        for line in fn["body"]:
            ret = re.match(r"\s*return\s+(.+);", line)
            if ret:
                return _eval_expr(ret.group(1), functions, scope, depth + 1)
        raise ValueError("no return")
    tree = ast.parse(expr.replace("/", "//") if "//" not in expr else expr, mode="eval")
    return _Arith(names).evaluate(tree)


def _split_args(text: str) -> list[str]:
    args, depth, current, quoted = [], 0, "", False
    for ch in text:
        if ch == '"':
            quoted = not quoted
        if not quoted:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "," and depth == 0:
                args.append(current)
                current = ""
                continue
        current += ch
    if current.strip():
        args.append(current)
    return args


def _format(fmt: str, args: list[str], functions: dict, names: dict) -> str:
    values = iter(args)

    def repl(match):
        spec = match.group(0)
        if spec == "%%":
            return "%"
        try:
            value = _eval_expr(next(values), functions, names)
        except (StopIteration, ValueError, SyntaxError):
            return "?"
        return str(value)

    text = re.sub(r"%[-0-9.]*[dis%]", repl, fmt)
    return text.replace("\\n", "\n").replace("\\t", "\t")


def run_program(functions: dict, name: str = "main", depth: int = 0) -> str:
    """main 본문의 printf/puts와 사용자 함수 호출(1~3단계)을 순서대로 '실행'한다."""
    fn = functions.get(name)
    if fn is None or depth > 3:
        return ""
    out = []
    for line in fn["body"]:
        stripped = line.strip()
        printf = re.match(r'printf\s*\(\s*"((?:\\.|[^"\\])*)"\s*(?:,(.*))?\)\s*;', stripped)
        if printf:
            out.append(_format(printf.group(1), _split_args(printf.group(2) or ""), functions, {}))
            continue
        puts = re.match(r'puts\s*\(\s*"((?:\\.|[^"\\])*)"\s*\)\s*;', stripped)
        if puts:
            out.append(puts.group(1).replace("\\n", "\n") + "\n")
            continue
        call = re.match(r"(\w+)\s*\(.*\)\s*;", stripped)
        if call and call.group(1) in functions:
            out.append(run_program(functions, call.group(1), depth + 1))
            continue
        if re.match(r"return\b", stripped) and name == "main":
            break
    return "".join(out)


@command("gcc", "C 소스를 (가상) 컴파일·링크합니다. [시뮬레이션]", "gcc [-c] [-Wall] [-g] [-O2] [-I 경로] 소스.c... [-o 출력]",
         options=[("-o 파일", "출력 파일 이름(기본 a.out)"), ("-c", "링크 없이 오브젝트(.o)만 생성"),
                  ("-Wall, -Wextra, -g, -O0~3, -std=…", "허용되는 플래그(가상 빌드에서는 결과에 영향 없음)"),
                  ("-I 경로", "헤더 검색 경로")],
         examples=["gcc hello.c -o hello", "gcc -c utils.c", "gcc main.o utils.o -o calc"], category="빌드")
def cmd_gcc(ctx):
    args = list(ctx.args)
    output = None
    compile_only = False
    include_dirs: list[str] = []
    inputs: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "-o":
            if i + 1 >= len(args):
                return ctx.error("gcc: error: missing filename after '-o'", "missing_operand")
            output = args[i + 1]
            i += 2
            continue
        if arg == "-c":
            compile_only = True
        elif arg.startswith("-I"):
            value = arg[2:] or (args[i + 1] if i + 1 < len(args) else "")
            if not arg[2:]:
                i += 1
            include_dirs.append(ctx.path(value))
        elif arg in ("-Wall", "-Wextra", "-g", "-pedantic", "-Werror") or re.fullmatch(r"-O[0-3s]|-std=[\w+]+|-l\w+", arg):
            pass
        elif arg.startswith("-"):
            return ctx.error(f"gcc: error: unrecognized command-line option '{arg}' (가상 빌드 엔진 미지원)",
                             "invalid_option")
        else:
            inputs.append(arg)
        i += 1
    if not inputs:
        return ctx.error("gcc: fatal error: no input files\ncompilation terminated.", "missing_operand")
    if compile_only and output and len(inputs) > 1:
        return ctx.error("gcc: fatal error: cannot specify '-o' with '-c' with multiple files", "invalid_argument")
    fs = ctx.env.fs
    units = []
    for raw in inputs:
        path = ctx.path(raw)
        node = fs.lookup(path)
        if node is None:
            return ctx.error(f"gcc: error: {raw}: No such file or directory\n"
                             "gcc: fatal error: no input files\ncompilation terminated.", "no_such_file")
        if raw.endswith(".c"):
            content = read_text(ctx, raw, cmd="gcc")
            if content is None:
                return 1
            try:
                unit = analyze(content, raw, fs, parent_of(path), include_dirs)
            except CompileError as exc:
                ctx.error(str(exc), "compile_error")
                if ctx.tty:
                    ctx.err.write(SIM_NOTE + "\n")
                return 1
            units.append(unit)
        elif raw.endswith(".o"):
            if not node.binary or node.binary.get("kind") != "object":
                return ctx.error(f"/usr/bin/ld: {raw}: file not recognized: file format not recognized\n"
                                 "collect2: error: ld returned 1 exit status", "link_error")
            units.append(node.binary)
        else:
            return ctx.error(f"gcc: error: {raw}: 가상 빌드 엔진은 .c와 .o 파일만 지원합니다.", "unsupported")
    try:
        if compile_only:
            for raw, unit in zip(inputs, units):
                if not raw.endswith(".c"):
                    continue
                target = output or basename(raw)[:-2] + ".o"
                node = fs.write_file(ctx.path(target), "\x7fELF (simulated relocatable object)\n",
                                     append=False, cmd="gcc", shown=target)
                node.binary = {"kind": "object", **unit}
                node.mode = 0o644
            return 0
        defined: dict[str, str] = {}
        functions: dict = {}
        for unit in units:
            for name in unit["defines"]:
                if name in defined:
                    return ctx.error(f"/usr/bin/ld: {unit['source']}: multiple definition of `{name}'; "
                                     f"{defined[name]}: first defined here\ncollect2: error: ld returned 1 exit status",
                                     "link_error")
                defined[name] = unit["source"]
            functions.update(unit["functions"])
        if "main" not in defined:
            return ctx.error("/usr/bin/ld: /usr/lib/x86_64-linux-gnu/Scrt1.o: in function `_start':\n"
                             "(.text+0x1b): undefined reference to `main'\ncollect2: error: ld returned 1 exit status",
                             "link_error")
        missing = sorted({call for unit in units for call in unit["calls"] if call not in defined})
        if missing:
            lines = [f"/usr/bin/ld: /tmp/cc{sum(map(ord, units[0]['source'])) * 37 % 99999:05d}.o: in function `main':"]
            lines += [f"{units[0]['source']}:(.text+0x{16 + 8 * k:x}): undefined reference to `{name}'"
                      for k, name in enumerate(missing)]
            lines.append("collect2: error: ld returned 1 exit status")
            return ctx.error("\n".join(lines), "link_error")
        target = output or "a.out"
        node = fs.write_file(ctx.path(target), "\x7fELF (simulated executable)\n", append=False, cmd="gcc",
                             shown=target)
        node.binary = {"kind": "exe", "sources": [u["source"] for u in units], "output": run_program(functions)}
        node.mode = 0o755
    except FsError as exc:
        return ctx.fs_error(exc)
    return 0


# ----------------------------------------------------------------------- make
class MakeError(Exception):
    def __init__(self, message: str, code: int = 2):
        super().__init__(message)
        self.code = code


def parse_makefile(text: str):
    variables: dict[str, str] = {}
    rules: dict[str, dict] = {}
    patterns: list[dict] = []
    phony: set[str] = set()
    order: list[str] = []
    current: list[dict] = []
    for number, raw in enumerate(text.split("\n"), start=1):
        line = raw.split("#", 1)[0] if not raw.startswith("\t") else raw
        if raw.startswith("\t"):
            if not current:
                raise MakeError(f"Makefile:{number}: *** recipe commences before first target.  Stop.")
            for rule in current:
                rule["recipe"].append((number, raw[1:]))
            continue
        if not line.strip():
            continue
        if raw.startswith(" ") and current and line.strip():
            raise MakeError(f"Makefile:{number}: *** missing separator (did you mean TAB instead of 8 spaces?).  Stop.")
        assign = re.match(r"^\s*([A-Za-z_][\w]*)\s*(:=|\?=|\+=|=)\s*(.*)$", line)
        if assign and ":" not in assign.group(1):
            name, op, value = assign.groups()
            if op == "?=" and name in variables:
                continue
            variables[name] = (variables.get(name, "") + " " + value).strip() if op == "+=" else value.strip()
            current = []
            continue
        rule = re.match(r"^([^:=]+):(?!=)(.*)$", line)
        if not rule:
            raise MakeError(f"Makefile:{number}: *** missing separator.  Stop.")
        targets = rule.group(1).split()
        prereqs = rule.group(2).split()
        current = []
        for target in targets:
            if target == ".PHONY":
                phony.update(prereqs)
                continue
            entry = {"target": target, "prereqs": prereqs, "recipe": [], "line": number}
            if "%" in target:
                patterns.append(entry)
            else:
                rules[target] = entry
                order.append(target)
            current.append(entry)
    return variables, rules, patterns, phony, order


def expand(text: str, variables: dict[str, str], auto: dict[str, str] | None = None, depth: int = 0) -> str:
    if depth > 8:
        return text
    auto = auto or {}

    def repl(match):
        name = match.group(1) or match.group(2) or match.group(3)
        if name in auto:
            return auto[name]
        return expand(variables.get(name, ""), variables, auto, depth + 1)

    return re.sub(r"\$\(([^)]+)\)|\$\{([^}]+)\}|\$([@<^])", repl, text)


@command("make", "Makefile 규칙에 따라 (가상) 빌드를 실행합니다. [시뮬레이션]", "make [-C 디렉터리] [-f 파일] [대상...]",
         options=[("대상", "기본값은 Makefile의 첫 번째 대상"), ("-C 디렉터리", "해당 디렉터리에서 실행"),
                  ("-f 파일", "다른 Makefile 사용"), ("-n", "실행하지 않고 명령만 출력")],
         examples=["make", "make clean", "make -C calculator"], category="빌드")
def cmd_make(ctx):
    args = list(ctx.args)
    directory = ctx.env.cwd
    makefile = None
    dry = False
    goals = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("-C", "-f") and i + 1 < len(args):
            if arg == "-C":
                directory = ctx.path(args[i + 1])
            else:
                makefile = args[i + 1]
            i += 2
            continue
        if arg == "-n":
            dry = True
        elif arg.startswith("-"):
            return ctx.error(f"make: invalid option -- '{arg.lstrip('-')[:1]}'", "invalid_option", 2)
        else:
            goals.append(arg)
        i += 1
    fs = ctx.env.fs
    if not fs.is_dir(directory):
        return ctx.error(f"make: *** {directory}: No such file or directory.  Stop.", "no_such_file", 2)
    candidates = [makefile] if makefile else ["GNUmakefile", "makefile", "Makefile"]
    mk_path = None
    for name in candidates:
        path = name if name.startswith("/") else directory.rstrip("/") + "/" + name
        if fs.lookup(path) is not None:
            mk_path = path
            break
    if mk_path is None:
        if goals:
            return ctx.error(f"make: *** No rule to make target '{goals[0]}'.  Stop.", "no_rule", 2)
        return ctx.error("make: *** No targets specified and no makefile found.  Stop.", "no_makefile", 2)
    node = fs.lookup(mk_path)
    if not can(node, "r"):
        return ctx.error(f"make: {mk_path}: Permission denied", "permission_denied", 2)
    try:
        variables, rules, patterns, phony, order = parse_makefile(node.content)
    except MakeError as exc:
        return ctx.error(str(exc), "make_error", exc.code)
    if directory != ctx.env.cwd:
        ctx.line(f"make: Entering directory '{directory}'")
    saved_cwd = ctx.env.cwd
    ctx.env.cwd = directory
    built_any = False
    status = 0

    def rule_for(target: str):
        if target in rules:
            return rules[target]
        for pattern in patterns:
            prefix, _, suffix = pattern["target"].partition("%")
            if target.startswith(prefix) and target.endswith(suffix):
                stem = target[len(prefix):len(target) - len(suffix) if suffix else None]
                prereqs = [p.replace("%", stem) for p in pattern["prereqs"]]
                if all(fs.lookup(ctx.path(p)) is not None or p in rules for p in prereqs):
                    return {"target": target, "prereqs": prereqs, "recipe": pattern["recipe"], "line": pattern["line"]}
        return None

    def build(target: str, parent: str | None, stack: tuple) -> int:
        nonlocal built_any
        if target in stack:
            ctx.error(f"make: Circular {target} <- {stack[-1]} dependency dropped.", "make_error")
            return 0
        if len(stack) > 20:
            raise MakeError("make: *** 의존성 깊이가 너무 깊습니다.  Stop.")
        rule = rule_for(target)
        path = ctx.path(target)
        exists = fs.lookup(path)
        if rule is None:
            if exists is not None:
                return exists.mtime
            needed = f", needed by '{parent}'" if parent else ""
            raise MakeError(f"make: *** No rule to make target '{target}'{needed}.  Stop.")
        newest = 0
        for prereq in rule["prereqs"]:
            newest = max(newest, build(prereq, target, stack + (target,)))
        exists = fs.lookup(path)
        if target not in phony and exists is not None and exists.mtime >= newest and rule["prereqs"] is not None:
            if exists.mtime >= newest:
                return exists.mtime
        auto = {"@": target, "<": rule["prereqs"][0] if rule["prereqs"] else "", "^": " ".join(dict.fromkeys(rule["prereqs"]))}
        for line_no, recipe in rule["recipe"]:
            command_line = expand(recipe, variables, auto).strip()
            silent = command_line.startswith("@")
            ignore = command_line.lstrip("@").startswith("-")
            command_line = command_line.lstrip("@-").strip()
            if not command_line:
                continue
            if not silent or dry:
                ctx.line(command_line)
            built_any = True
            if dry:
                continue
            code = ctx.shell.run_nested(command_line, ctx.out, ctx.err)
            if code != 0 and not ignore:
                raise MakeError(f"make: *** [Makefile:{line_no}: {target}] Error {code}")
        if not rule["recipe"] and target not in phony:
            pass
        built_any = built_any or bool(rule["recipe"])
        after = fs.lookup(path)
        return after.mtime if after is not None else ctx.env.fs.now()

    try:
        targets = goals or ([order[0]] if order else [])
        if not targets:
            raise MakeError("make: *** No targets.  Stop.")
        for goal in targets:
            before = built_any
            built_any = False
            build(goal, None, ())
            if not built_any:
                rule = rule_for(goal)
                if goal in phony or (rule and not rule["recipe"]):
                    ctx.line(f"make: Nothing to be done for '{goal}'.")
                else:
                    ctx.line(f"make: '{goal}' is up to date.")
            built_any = built_any or before
    except MakeError as exc:
        ctx.error(str(exc), "make_error")
        status = exc.code
    finally:
        ctx.env.cwd = saved_cwd if fs.is_dir(saved_cwd) else ctx.env.cwd
    if directory != saved_cwd:
        ctx.line(f"make: Leaving directory '{directory}'")
    return status
