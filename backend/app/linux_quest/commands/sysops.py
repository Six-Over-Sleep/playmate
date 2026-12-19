"""시스템 명령(가상): ps, top, kill, df, du, free, systemctl, journalctl."""
from __future__ import annotations

from ..environment import BASE_TIME, HOSTNAME, fmt_clock
from ..system import DISK_TOTAL, MEM_TOTAL_KB, SIGNALS, human
from ..vfs import USER, FsError, can
from . import OptionError, command, parse_opts

SIM = "\x1b[2m(가상 시스템 정보 — 실제 장치와 무관)\x1b[0m"


@command("ps", "실행 중인 (가상) 프로세스 목록을 보여줍니다.", "ps [aux | -ef | -e]",
         options=[("aux", "모든 사용자의 프로세스를 CPU·메모리와 함께 표시"), ("-ef", "전체 프로세스를 PPID와 함께 표시"),
                  ("-e", "전체 프로세스")],
         examples=["ps", "ps aux", "ps aux | grep python", "ps -ef"], category="시스템")
def cmd_ps(ctx):
    args = ctx.args
    procs = ctx.env.procs.sorted()
    style = "default"
    for arg in args:
        if arg in ("aux", "-aux", "axu", "-e", "-A", "-ef", "-eF", "ax", "-aux"):
            style = "aux" if "u" in arg else ("ef" if "f" in arg else "e")
        else:
            return ctx.error(f"error: unsupported option (가상 환경 지원: ps, ps aux, ps -ef, ps -e)\n"
                             f"  입력: {arg}", "invalid_option")
    if style == "aux":
        ctx.line("USER         PID %CPU %MEM    VSZ   RSS TTY      STAT START   TIME COMMAND")
        for p in procs:
            mem = round(p.mem_kb / MEM_TOTAL_KB * 100, 1)
            tty = "pts/0" if p.name == "bash" else "?"
            ctx.line(f"{p.user:<8} {p.pid:>7} {p.cpu:>4.1f} {mem:>4.1f} {p.mem_kb * 3:>6} {p.mem_kb:>5} "
                     f"{tty:<8} {p.state:<4} {p.start}   0:{int(p.cpu) % 60:02d} {p.command}")
    elif style == "ef":
        ctx.line("UID          PID    PPID  C STIME TTY          TIME CMD")
        for p in procs:
            ctx.line(f"{p.user:<8} {p.pid:>7} {p.ppid:>7} {int(p.cpu):>2} {p.start} "
                     f"{'pts/0' if p.name == 'bash' else '?':<8} 00:00:{int(p.cpu) % 60:02d} {p.command}")
    elif style == "e":
        ctx.line("    PID TTY          TIME CMD")
        for p in procs:
            ctx.line(f"{p.pid:>7} {'pts/0' if p.name == 'bash' else '?':<8} 00:00:{int(p.cpu) % 60:02d} {p.name}")
    else:
        ctx.line("    PID TTY          TIME CMD")
        for p in procs:
            if p.user == USER and p.name == "bash":
                ctx.line(f"{p.pid:>7} pts/0    00:00:00 {p.name}")
        ctx.line(f"{ctx.env.procs.next_pid:>7} pts/0    00:00:00 ps")
    return 0


@command("top", "(가상) 시스템 자원과 프로세스를 한 번 스냅샷으로 보여줍니다.", "top [-b] [-n 1]",
         options=[("-b -n 1", "배치 모드 1회 출력(가상 환경은 항상 1회 출력)")],
         examples=["top", "top -b -n 1 | head -15"], category="시스템")
def cmd_top(ctx):
    env = ctx.env
    procs = sorted(env.procs.sorted(), key=lambda p: (-p.cpu, p.pid))
    cpu = env.procs.cpu_total()
    used = env.procs.mem_used_kb()
    running = sum(1 for p in procs if p.state == "R")
    zombie = sum(1 for p in procs if p.state == "Z")
    ctx.line(f"top - {fmt_clock(env.clock)} up 1:{(env.clock // 60) % 60:02d},  1 user,  load average: "
             f"{cpu / 50:.2f}, {cpu / 60:.2f}, {cpu / 80:.2f}")
    ctx.line(f"Tasks: {len(procs):>3} total, {running:>3} running, {len(procs) - running - zombie:>3} sleeping, "
             f"  0 stopped, {zombie:>3} zombie")
    ctx.line(f"%Cpu(s): {cpu:>4.1f} us,  0.5 sy,  0.0 ni, {max(0.0, 100 - cpu - 0.5):>4.1f} id")
    ctx.line(f"MiB Mem :  {MEM_TOTAL_KB / 1024:>7.1f} total, {(MEM_TOTAL_KB - used) / 1024:>7.1f} free, "
             f"{used / 1024:>7.1f} used")
    ctx.line("")
    ctx.line("    PID USER      PR  NI    VIRT    RES S  %CPU  %MEM     TIME+ COMMAND")
    for p in procs[:20]:
        ctx.line(f"{p.pid:>7} {p.user:<8}  20   0 {p.mem_kb * 3:>7} {p.mem_kb:>6} {p.state} {p.cpu:>5.1f} "
                 f"{p.mem_kb / MEM_TOTAL_KB * 100:>5.1f}   0:00.{int(p.cpu * 7) % 100:02d} {p.name}")
    ctx.line(SIM if ctx.tty else "")
    return 0


@command("kill", "(가상) 프로세스에 시그널을 보내 종료합니다.", "kill [-9|-15|-s 시그널] PID...",
         options=[("PID", "기본 SIGTERM(15): 정상 종료 요청"), ("-9, -KILL", "SIGKILL: 강제 종료"),
                  ("-15, -TERM", "SIGTERM"), ("-l", "시그널 목록")],
         examples=["kill 2048", "kill -9 2048"], category="시스템")
def cmd_kill(ctx):
    args = list(ctx.args)
    signal = 15
    if not args:
        return ctx.error("kill: usage: kill [-s sigspec | -n signum | -sigspec] pid ...", "missing_operand", 2)
    if args[0] == "-l":
        ctx.line(" ".join(f"{num}) SIG{name}" for name, num in sorted(SIGNALS.items(), key=lambda i: i[1])))
        return 0
    if args[0] == "-s" and len(args) > 1:
        args.pop(0)
        args[0] = "-" + args[0]
    if args[0].startswith("-"):
        spec = args.pop(0)[1:].upper().removeprefix("SIG")
        if spec.isdigit() and int(spec) in SIGNALS.values():
            signal = int(spec)
        elif spec in SIGNALS:
            signal = SIGNALS[spec]
        else:
            return ctx.error(f"bash: kill: {spec}: invalid signal specification", "invalid_option")
    if not args:
        return ctx.error("kill: usage: kill [-s sigspec | -n signum | -sigspec] pid ...", "missing_operand", 2)
    env = ctx.env
    status = 0
    for raw in args:
        if not raw.isdigit():
            ctx.error(f"bash: kill: {raw}: arguments must be process or job IDs", "invalid_argument")
            status = 1
            continue
        pid = int(raw)
        proc = env.procs.procs.get(pid)
        if proc is None:
            ctx.error(f"bash: kill: ({pid}) - No such process", "no_such_process")
            status = 1
            continue
        if proc.user != USER:
            ctx.error(f"bash: kill: ({pid}) - Operation not permitted", "permission_denied")
            status = 1
            continue
        if proc.name == "bash" and proc.pid == 1200:
            ctx.error("bash: kill: 현재 로그인 셸은 가상 환경 보호를 위해 종료할 수 없습니다.", "blocked")
            status = 1
            continue
        if signal in (19, 18, 1):
            if signal == 19:
                proc.state = "T"
            elif signal == 18:
                proc.state = "S"
            continue
        if signal == 15 and proc.ignores_term:
            continue  # SIGTERM을 무시하는 프로세스(미션: -9 필요)
        del env.procs.procs[pid]
        service = env.service_by_pid(pid)
        if service is not None:
            env.stop_service(service, failed=True)
    return status


@command("df", "(가상) 디스크 사용량을 보여줍니다.", "df [-h] [경로]",
         options=[("-h", "사람이 읽기 쉬운 단위")], examples=["df -h", "df -h /var"], category="시스템")
def cmd_df(ctx):
    try:
        flags, _ = parse_opts(ctx, ctx.args, "hT", long={"--human-readable": "h"})
    except OptionError:
        return 1
    env = ctx.env
    used = env.disk_used()
    avail = max(0, DISK_TOTAL - used)
    pct = f"{int(env.disk_percent() + 0.999)}%"
    fmt = human if flags.get("h") else (lambda n: str(n // 1024))
    header = "Size" if flags.get("h") else "1K-blocks"
    ctx.line(f"Filesystem      {header:>9} {'Used':>6} {'Avail':>6} Use% Mounted on")
    ctx.line(f"/dev/vda1       {fmt(DISK_TOTAL):>9} {fmt(used):>6} {fmt(avail):>6} {pct:>4} /")
    ctx.line(f"tmpfs           {fmt(512 * 1024 ** 2):>9} {fmt(0):>6} {fmt(512 * 1024 ** 2):>6}   0% /run")
    return 0


@command("du", "파일·디렉터리가 차지하는 (가상) 용량을 보여줍니다.", "du [-shac] [-d N] [경로...]",
         options=[("-s", "각 인자의 합계만"), ("-h", "사람이 읽기 쉬운 단위"), ("-a", "파일도 표시"),
                  ("-c", "총합 표시"), ("-d N, --max-depth=N", "깊이 제한")],
         examples=["du -sh /var/log", "du -sh /var/log/playmate/*", "du -ah . | sort -h"], category="시스템")
def cmd_du(ctx):
    try:
        flags, operands = parse_opts(ctx, ctx.args, "shac", valued="d",
                                     long={"--max-depth": "d", "--human-readable": "h", "--summarize": "s"})
    except OptionError:
        return 1
    fs = ctx.env.fs
    fmt = human if flags.get("h") else (lambda n: str(-(-n // 1024)))
    maxdepth = None
    if "d" in flags:
        if not str(flags["d"]).isdigit():
            return ctx.error(f"du: invalid maximum depth '{flags['d']}'", "invalid_argument")
        maxdepth = int(flags["d"])
    if flags.get("s"):
        maxdepth = 0
    status = 0
    grand = 0
    for raw in operands or ["."]:
        path = ctx.path(raw)
        try:
            root = fs.resolve_checked(path, "du", display=raw)
        except FsError:
            ctx.error(f"du: cannot access '{raw}': No such file or directory", "no_such_file")
            status = 1
            continue

        def size_of(node, shown, depth):
            nonlocal status
            if not node.is_dir:
                if flags.get("a") and (maxdepth is None or depth <= maxdepth) or depth == 0:
                    ctx.line(f"{fmt(node.size)}\t{shown}")
                return node.size
            if not can(node, "r") or not can(node, "x"):
                ctx.error(f"du: cannot read directory '{shown}': Permission denied", "permission_denied")
                status = 1
                return 4096
            total = 4096
            for name in sorted(node.children):
                child_shown = shown.rstrip("/") + "/" + name if shown != "/" else "/" + name
                total += size_of(node.children[name], child_shown, depth + 1)
            if maxdepth is None or depth <= maxdepth:
                ctx.line(f"{fmt(total)}\t{shown}")
            return total

        grand += size_of(root, raw, 0)
    if flags.get("c"):
        ctx.line(f"{fmt(grand)}\ttotal")
    return status


@command("free", "(가상) 메모리 사용량을 보여줍니다.", "free [-h|-m]",
         options=[("-h", "사람이 읽기 쉬운 단위"), ("-m", "MiB 단위")], examples=["free -h"], category="시스템")
def cmd_free(ctx):
    try:
        flags, _ = parse_opts(ctx, ctx.args, "hmkg", long={"--human": "h"})
    except OptionError:
        return 1
    used = ctx.env.procs.mem_used_kb()
    total = MEM_TOTAL_KB
    cache = 512 * 1024
    free = total - used - cache
    if flags.get("h"):
        def fmt(kb):
            return human(kb * 1024).replace("K", "Ki").replace("M", "Mi").replace("G", "Gi")
    elif flags.get("m"):
        def fmt(kb):
            return str(kb // 1024)
    else:
        def fmt(kb):
            return str(kb)
    ctx.line(f"{'':>15}{'total':>11}{'used':>11}{'free':>11}{'shared':>11}{'buff/cache':>11}{'available':>11}")
    ctx.line(f"{'Mem:':<15}{fmt(total):>11}{fmt(used):>11}{fmt(free):>11}{fmt(4096):>11}{fmt(cache):>11}"
             f"{fmt(free + cache):>11}")
    ctx.line(f"{'Swap:':<15}{fmt(0):>11}{fmt(0):>11}{fmt(0):>11}")
    return 0


def _status_lines(ctx, service):
    env = ctx.env
    dot = {"active": "\x1b[32m●\x1b[0m", "failed": "\x1b[31m×\x1b[0m"}.get(service.state, "○")
    state = {"active": "\x1b[32mactive (running)\x1b[0m", "failed": "\x1b[31mfailed\x1b[0m (Result: exit-code)",
             "inactive": "inactive (dead)"}[service.state]
    ctx.line(f"{dot} {service.name}.service - {service.description}")
    ctx.line(f"     Loaded: loaded (/etc/systemd/system/{service.name}.service; "
             f"{'enabled' if service.enabled else 'disabled'}; preset: enabled)")
    ctx.line(f"     Active: {state} since Mon 2026-03-02 {service.since} KST")
    if service.main_pid:
        ctx.line(f"   Main PID: {service.main_pid} ({service.process_name})")
    ctx.line("")
    for line in service.journal[-5:]:
        ctx.line(line)
    ctx.line(SIM if ctx.tty else "")


@command("systemctl", "(가상) 서비스를 조회·시작·중지·재시작합니다.",
         "systemctl status|start|stop|restart|enable|disable|is-active|is-enabled|list-units 서비스",
         options=[("status 서비스", "서비스 상태와 최근 로그"), ("start/stop/restart 서비스", "서비스 제어"),
                  ("enable/disable 서비스", "부팅 시 자동 시작 설정"), ("is-active 서비스", "active/inactive/failed 출력"),
                  ("list-units --type=service", "서비스 목록")],
         examples=["systemctl status playmate-api", "systemctl restart playmate-api"], category="시스템")
def cmd_systemctl(ctx):
    args = [a for a in ctx.args if a not in ("--no-pager", "-l", "--full")]
    if not args:
        args = ["list-units"]
    action, *names = args
    env = ctx.env
    if action in ("list-units", "list-unit-files"):
        ctx.line(f"  {'UNIT':<28}{'LOAD':<8}{'ACTIVE':<10}{'SUB':<10}DESCRIPTION")
        for service in sorted(env.services.values(), key=lambda s: s.name):
            sub = {"active": "running", "inactive": "dead", "failed": "failed"}[service.state]
            ctx.line(f"  {service.name + '.service':<28}{'loaded':<8}{service.state:<10}{sub:<10}{service.description}")
        ctx.line(f"\n{len(env.services)} loaded units listed. {SIM if ctx.tty else ''}")
        return 0
    if action == "daemon-reload":
        return 0
    if action not in ("status", "start", "stop", "restart", "reload", "enable", "disable", "is-active",
                      "is-enabled", "is-failed"):
        return ctx.error(f"Unknown command verb '{action}'.", "invalid_option")
    if not names:
        return ctx.error(f"Too few arguments.", "missing_operand")
    status = 0
    for raw in names:
        name = raw.removesuffix(".service")
        service = env.services.get(name)
        if service is None:
            if action == "status":
                ctx.error(f"Unit {name}.service could not be found.", "no_such_service", 4)
                status = 4
            else:
                ctx.error(f"Failed to {action} {name}.service: Unit {name}.service not found.", "no_such_service", 5)
                status = 5
            continue
        if action == "status":
            _status_lines(ctx, service)
            status = max(status, 0 if service.state == "active" else 3)
        elif action == "is-active":
            ctx.line(service.state)
            status = max(status, 0 if service.state == "active" else 3)
        elif action == "is-failed":
            ctx.line(service.state)
            status = 0 if service.state == "failed" else 1
        elif action == "is-enabled":
            ctx.line("enabled" if service.enabled else "disabled")
            status = 0 if service.enabled else 1
        elif action in ("enable", "disable"):
            service.enabled = action == "enable"
            if action == "enable":
                ctx.line(f"Created symlink /etc/systemd/system/multi-user.target.wants/{name}.service → "
                         f"/etc/systemd/system/{name}.service.")
            else:
                ctx.line(f"Removed \"/etc/systemd/system/multi-user.target.wants/{name}.service\".")
        elif action == "stop":
            env.stop_service(service)
        else:  # start / restart / reload
            if action in ("restart", "reload") and service.state == "active":
                env.stop_service(service)
            if action == "start" and service.state == "active":
                continue
            if not env.start_service(service):
                ctx.error(f"Job for {name}.service failed because the control process exited with error code.\n"
                          f"See \"systemctl status {name}.service\" and \"journalctl -u {name}\" for details.",
                          "service_failed")
                status = 1
    return status


@command("journalctl", "(가상) 서비스 로그(journal)를 보여줍니다.", "journalctl -u 서비스 [-n 줄수]",
         options=[("-u 서비스", "특정 서비스 로그"), ("-n N", "마지막 N줄"), ("--no-pager", "페이저 없이 출력")],
         examples=["journalctl -u playmate-api -n 20"], category="시스템")
def cmd_journalctl(ctx):
    try:
        flags, operands = parse_opts(ctx, [a for a in ctx.args if a != "--no-pager"], "xe", valued="un",
                                     long={"--unit": "u", "--lines": "n"})
    except OptionError:
        return 1
    env = ctx.env
    if "u" not in flags:
        return ctx.error("journalctl: 가상 환경에서는 -u 서비스 옵션으로 조회해주세요.", "missing_operand")
    name = str(flags["u"]).removesuffix(".service")
    service = env.services.get(name)
    lines = service.journal if service else []
    if "n" in flags:
        if not str(flags["n"]).isdigit():
            return ctx.error(f"journalctl: Failed to parse lines '{flags['n']}'", "invalid_argument")
        lines = lines[-int(flags["n"]):]
    if not lines:
        ctx.line("-- No entries --")
        return 0
    ctx.line(f"Mar 02 09:00:00 {HOSTNAME} -- Logs begin (simulated journal)")
    for line in lines:
        ctx.line(line)
    return 0
