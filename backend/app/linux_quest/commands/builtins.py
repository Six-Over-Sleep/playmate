"""셸 내장 명령: help, man, pwd, whoami, cd, history, clear, echo, env, export, date, uname, hostname."""
from __future__ import annotations

from datetime import timedelta

from ..environment import BASE_TIME, HOSTNAME
from ..vfs import USER, FsError, can
from . import REGISTRY, OptionError, command, parse_opts


@command("help", "지원하는 명령어 목록을 보여줍니다.", "help [명령어]", examples=["help", "help grep"], category="도움말")
def cmd_help(ctx):
    if ctx.args:
        return cmd_man(ctx)
    ctx.line("\x1b[1mLINUX QUEST 가상 셸 — 지원 명령어\x1b[0m  (자세히: man <명령어>)")
    groups: dict[str, list] = {}
    for spec in REGISTRY.values():
        groups.setdefault(spec.category, []).append(spec)
    for category in ("도움말", "탐색", "파일", "텍스트", "권한", "시스템", "압축", "빌드"):
        specs = groups.get(category, [])
        if not specs:
            continue
        ctx.line(f"\n\x1b[36m[{category}]\x1b[0m")
        for spec in sorted(specs, key=lambda item: item.name):
            ctx.line(f"  {spec.name:<11}{spec.summary}")
    ctx.line("\n지원 문법: | > >> < 2> 2>&1 && || ; 따옴표 와일드카드(* ?) ~ $VAR")
    ctx.line("이 셸은 학습용 가상 환경이며 실제 서버 셸에서 실행되지 않습니다.")
    return 0


@command("man", "명령어 설명서를 보여줍니다.", "man <명령어>", examples=["man ls"], category="도움말")
def cmd_man(ctx):
    if not ctx.args:
        return ctx.error("What manual page do you want?\nFor example, try 'man man'.", "missing_operand")
    name = ctx.args[0]
    spec = REGISTRY.get(name)
    if spec is None:
        return ctx.error(f"No manual entry for {name}", "no_manual", 16)
    ctx.line(f"\x1b[1m{name.upper()}(1)\x1b[0m                  LINUX QUEST Manual")
    ctx.line("\n\x1b[1mNAME\x1b[0m")
    ctx.line(f"       {name} - {spec.summary}")
    ctx.line("\n\x1b[1mSYNOPSIS\x1b[0m")
    ctx.line(f"       {spec.usage}")
    if spec.options:
        ctx.line("\n\x1b[1mOPTIONS (가상 환경 지원 옵션)\x1b[0m")
        for flag, desc in spec.options:
            ctx.line(f"       \x1b[1m{flag}\x1b[0m")
            ctx.line(f"              {desc}")
    if spec.examples:
        ctx.line("\n\x1b[1mEXAMPLES\x1b[0m")
        for example in spec.examples:
            ctx.line(f"       $ {example}")
    ctx.line("\n여기 없는 옵션은 가상 환경에서 지원하지 않습니다.")
    return 0


@command("pwd", "현재 작업 디렉터리의 절대 경로를 출력합니다.", "pwd", examples=["pwd"], category="탐색")
def cmd_pwd(ctx):
    try:
        parse_opts(ctx, ctx.args, "LP")
    except OptionError:
        return 2
    ctx.line(ctx.env.cwd)
    return 0


@command("whoami", "현재 로그인한 사용자 이름을 출력합니다.", "whoami", examples=["whoami"], category="탐색")
def cmd_whoami(ctx):
    if ctx.args:
        return ctx.error(f"whoami: extra operand '{ctx.args[0]}'\nTry 'whoami --help' for more information.",
                         "invalid_option")
    ctx.line(USER)
    return 0


@command("cd", "작업 디렉터리를 이동합니다.", "cd [디렉터리]",
         options=[("~ / 인자 없음", "홈 디렉터리로 이동"), ("-", "이전 디렉터리로 이동"), ("..", "상위 디렉터리")],
         examples=["cd projects", "cd ..", "cd /var/log", "cd ~", "cd -"], category="탐색")
def cmd_cd(ctx):
    env = ctx.env
    args = [a for a in ctx.args if a != "--"]
    if len(args) > 1:
        return ctx.error("bash: cd: too many arguments", "too_many_arguments")
    target = args[0] if args else env.vars.get("HOME", "/home/player")
    if target == "-":
        target = env.oldpwd
        ctx.line(target)
    path = ctx.path(target)
    try:
        node = env.fs.resolve_checked(path, "bash: cd", display=target)
    except FsError as exc:
        return ctx.fs_error(exc)
    if not node.is_dir:
        return ctx.error(f"bash: cd: {target}: Not a directory", "not_a_directory")
    if not can(node, "x"):
        return ctx.error(f"bash: cd: {target}: Permission denied", "permission_denied")
    env.oldpwd = env.cwd
    env.cwd = path
    return 0


@command("history", "입력한 명령어 기록을 보여줍니다.", "history [-c] [개수]",
         options=[("-c", "기록 삭제")], examples=["history", "history 5"], category="도움말")
def cmd_history(ctx):
    try:
        flags, operands = parse_opts(ctx, ctx.args, "c")
    except OptionError:
        return 2
    if flags.get("c"):
        ctx.env.history.clear()
        return 0
    entries = list(enumerate(ctx.env.history, start=1))
    if operands:
        if not operands[0].isdigit():
            return ctx.error(f"bash: history: {operands[0]}: numeric argument required", "invalid_argument")
        entries = entries[-int(operands[0]):] if int(operands[0]) else []
    for number, line in entries:
        ctx.line(f"{number:>5}  {line}")
    return 0


@command("clear", "터미널 화면을 지웁니다. (단축키 Ctrl+L)", "clear", category="도움말")
def cmd_clear(ctx):
    ctx.shell.clear_requested = True
    return 0


def _unescape(text: str) -> str:
    out = []
    i = 0
    mapping = {"n": "\n", "t": "\t", "\\": "\\", "a": "", "r": "", "e": "\x1b", "0": ""}
    while i < len(text):
        if text[i] == "\\" and i + 1 < len(text) and text[i + 1] in mapping:
            out.append(mapping[text[i + 1]])
            i += 2
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


@command("echo", "문자열을 출력합니다. 리다이렉션(>, >>)과 함께 파일을 작성할 때 사용합니다.",
         "echo [-n] [-e] [문자열...]",
         options=[("-n", "줄바꿈 없이 출력"), ("-e", r"\n, \t 같은 이스케이프 해석")],
         examples=['echo "Hello Linux"', 'echo "done" >> report.txt'], category="텍스트")
def cmd_echo(ctx):
    newline = True
    escapes = False
    args = list(ctx.args)
    while args and args[0].startswith("-") and len(args[0]) > 1 and set(args[0][1:]) <= {"n", "e", "E"}:
        flag = args.pop(0)
        newline = newline and "n" not in flag
        escapes = escapes or "e" in flag
    text = " ".join(args)
    if escapes:
        text = _unescape(text)
    ctx.write(text + ("\n" if newline else ""))
    return 0


@command("env", "환경변수 목록을 보여줍니다.", "env", examples=["env", "env | grep HOME"], category="시스템")
def cmd_env(ctx):
    if ctx.args:
        return ctx.error("env: 가상 환경에서는 명령 실행 인자를 지원하지 않습니다.", "unsupported")
    env = ctx.env
    values = dict(env.vars, PWD=env.cwd, OLDPWD=env.oldpwd)
    for key in sorted(values):
        ctx.line(f"{key}={values[key]}")
    return 0


@command("export", "셸 변수를 환경변수로 설정합니다.", "export 이름=값",
         examples=["export APP_ENV=production", "echo $APP_ENV"], category="시스템")
def cmd_export(ctx):
    if not ctx.args:
        for key in sorted(ctx.env.vars):
            ctx.line(f'declare -x {key}="{ctx.env.vars[key]}"')
        return 0
    for arg in ctx.args:
        name, eq, value = arg.partition("=")
        if not name.replace("_", "a").isalnum() or name[0].isdigit():
            return ctx.error(f"bash: export: `{arg}': not a valid identifier", "invalid_argument")
        if name in {"HOME", "USER", "PATH", "SHELL"}:
            return ctx.error(f"bash: export: {name}: 가상 환경에서 보호된 변수입니다.", "blocked")
        if eq:
            if len(ctx.env.vars) >= 60 or len(value) > 500:
                return ctx.error("bash: export: 환경변수 개수/길이 제한을 초과했습니다.", "limit")
            ctx.env.vars[name] = value
    return 0


@command("date", "가상 시스템의 현재 날짜·시간을 출력합니다.", "date", category="시스템")
def cmd_date(ctx):
    moment = BASE_TIME + timedelta(seconds=ctx.env.clock)
    ctx.line(moment.strftime("%a %b ") + f"{moment.day:>2}" + moment.strftime(" %H:%M:%S KST %Y"))
    return 0


@command("uname", "시스템 정보를 출력합니다.", "uname [-a]", options=[("-a", "모든 정보")], category="시스템")
def cmd_uname(ctx):
    try:
        flags, _ = parse_opts(ctx, ctx.args, "asnrm")
    except OptionError:
        return 1
    if flags.get("a"):
        ctx.line(f"Linux {HOSTNAME} 6.8.0-playmate-virtual #1 SMP x86_64 GNU/Linux (simulated)")
    else:
        ctx.line("Linux")
    return 0


@command("hostname", "호스트 이름을 출력합니다.", "hostname", category="시스템")
def cmd_hostname(ctx):
    ctx.line(HOSTNAME)
    return 0


@command("true", "아무 작업 없이 성공(0)을 반환합니다.", "true", category="도움말")
def cmd_true(ctx):
    return 0


@command("false", "아무 작업 없이 실패(1)를 반환합니다.", "false", category="도움말")
def cmd_false(ctx):
    return 1
