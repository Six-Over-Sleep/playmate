"""Game State: 한 플레이 세션의 가상 리눅스 전체 상태와 UI 스냅샷."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .system import DISK_BASE_USED, DISK_TOTAL, MEM_TOTAL_KB, Process, ProcessTable, Service
from .vfs import HOME, USER, VirtualFS, can, mode_string

HOSTNAME = "playmate"
BASE_TIME = datetime(2026, 3, 2, 9, 0, 0)
PREVIEW_BYTES = 6000
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def strip_ansi(text: str) -> str:
    return ANSI.sub("", text)


def fmt_time(offset: int, *, recent_style: bool = True) -> str:
    moment = BASE_TIME + timedelta(seconds=offset)
    return moment.strftime("%b ") + f"{moment.day:>2}" + moment.strftime(" %H:%M")


def fmt_clock(offset: int) -> str:
    return (BASE_TIME + timedelta(seconds=offset)).strftime("%H:%M:%S")


@dataclass
class Call:
    name: str
    args: list[str]
    exit_code: int
    pipeline: list[str]
    stdout_to: str | None = None
    reads: list[dict] = field(default_factory=list)
    output: str = ""  # 이 명령이 만든 표준출력(일부)


@dataclass
class CommandRecord:
    line: str
    exit_code: int
    output: str
    calls: list[Call] = field(default_factory=list)
    error_kinds: list[str] = field(default_factory=list)


class Environment:
    def __init__(self):
        self.clock = 0
        self.fs = VirtualFS(lambda: self.clock)
        self.procs = ProcessTable()
        self.services: dict[str, Service] = {}
        self.cwd = HOME
        self.oldpwd = HOME
        self.vars: dict[str, str] = {
            "HOME": HOME, "USER": USER, "LOGNAME": USER, "SHELL": "/bin/bash",
            "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8",
            "HOSTNAME": HOSTNAME, "TERM": "xterm-256color",
        }
        self.history: list[str] = []
        self.last_exit = 0
        self.log: list[CommandRecord] = []
        self.visited: set[str] = {HOME}
        self.hooks: list[dict] = []  # 시간 경과에 따른 가상 상태 변화(예: 로그 폭증 프로세스)
        self.depth = 0

    # ------------------------------------------------------------------ state
    def tick(self, seconds: int = 3):
        self.clock += seconds
        for hook in self.hooks:
            if hook["type"] == "grow" and self.procs.by_name(hook["process"]):
                node = self.fs.lookup(hook["path"])
                if node is None:
                    parent = self.fs.lookup(hook["path"].rsplit("/", 1)[0])
                    if parent is None:
                        continue
                    node = self.fs.seed_file(hook["path"], hook.get("line", ""), owner=USER)
                    node.virtual_size = hook["bytes"]
                else:
                    node.virtual_size = (node.virtual_size or node.size) + hook["bytes"]
                node.mtime = self.clock

    def disk_used(self) -> int:
        return DISK_BASE_USED + sum(node.size for _, node in self.fs.walk("/") if not node.is_dir)

    def disk_percent(self) -> float:
        return round(self.disk_used() / DISK_TOTAL * 100, 1)

    def prompt_path(self) -> str:
        if self.cwd == HOME:
            return "~"
        if self.cwd.startswith(HOME + "/"):
            return "~" + self.cwd[len(HOME):]
        return self.cwd

    def service_by_pid(self, pid: int) -> Service | None:
        for service in self.services.values():
            if service.main_pid == pid:
                return service
        return None

    def start_service(self, service: Service) -> bool:
        """설정·파일·디스크 조건을 검사해 서비스를 기동한다. 실패하면 failed 상태."""
        problem = self.service_problem(service)
        stamp = fmt_clock(self.clock)
        if problem:
            service.state = "failed"
            service.main_pid = None
            service.journal.append(f"Mar 02 {stamp} {HOSTNAME} {service.process_name}[0]: {problem}")
            service.journal.append(f"Mar 02 {stamp} {HOSTNAME} systemd[1]: {service.name}.service: Failed with result 'exit-code'.")
            return False
        for proc in list(self.procs.by_name(service.process_name)):
            if proc.service == service.name:
                del self.procs.procs[proc.pid]
        proc = self.procs.spawn(service.process_name, service.command, user=USER,
                                cpu=service.cpu, mem_kb=service.mem_kb, service=service.name,
                                start=(BASE_TIME + timedelta(seconds=self.clock)).strftime("%H:%M"))
        service.state = "active"
        service.main_pid = proc.pid
        service.since = stamp
        service.journal.append(f"Mar 02 {stamp} {HOSTNAME} systemd[1]: Started {service.description}.")
        return True

    def stop_service(self, service: Service, *, failed: bool = False):
        if service.main_pid and service.main_pid in self.procs.procs:
            del self.procs.procs[service.main_pid]
        service.main_pid = None
        service.state = "failed" if failed else "inactive"
        stamp = fmt_clock(self.clock)
        service.since = stamp
        service.journal.append(
            f"Mar 02 {stamp} {HOSTNAME} systemd[1]: "
            + (f"{service.name}.service: Main process exited, code=killed, status=9/KILL" if failed
               else f"Stopped {service.description}.")
        )

    def service_problem(self, service: Service) -> str | None:
        for path in service.requires_paths:
            if self.fs.lookup(path) is None:
                return f"FATAL: required file not found: {path}"
        for path in service.executable_paths:
            node = self.fs.lookup(path)
            if node is None or not can(node, "x"):
                return f"FATAL: cannot execute {path}: Permission denied"
        if service.config_path:
            node = self.fs.lookup(service.config_path)
            if node is None:
                return f"FATAL: config file {service.config_path} not found"
            lines = [line.strip() for line in node.content.splitlines()]
            for needed in service.config_required:
                if needed not in lines:
                    return f"FATAL: invalid configuration in {service.config_path}: missing '{needed}'"
            for bad in service.config_forbidden:
                if bad in node.content:
                    return f"FATAL: invalid configuration in {service.config_path}: unexpected '{bad}'"
        if service.blocked_by_process and self.procs.by_name(service.blocked_by_process):
            holder = self.procs.by_name(service.blocked_by_process)[0]
            return (f"ERROR: bind() to 0.0.0.0:8080 failed (98: Address already in use) "
                    f"— held by pid {holder.pid}")
        if service.requires_disk_below is not None and self.disk_percent() >= service.requires_disk_below:
            return f"FATAL: could not write pid file: No space left on device (disk {self.disk_percent()}%)"
        return None

    # ---------------------------------------------------------------- snapshot
    def snapshot(self) -> dict:
        entries = []
        for path, node in self.fs.walk("/"):
            if path == "/":
                continue
            item = {
                "path": path, "name": node.name, "type": "dir" if node.is_dir else "file",
                "size": node.size, "mode": mode_string(node), "owner": node.owner,
                "mtime": fmt_time(node.mtime),
                "executable": (not node.is_dir) and bool(node.mode & 0o111),
                "readable": can(node, "r"),
                "kind": "archive" if node.archive is not None else ("binary" if node.binary is not None else None),
            }
            if (not node.is_dir and can(node, "r") and node.archive is None and node.binary is None
                    and node.virtual_size is None and len(node.content) <= PREVIEW_BYTES):
                item["preview"] = node.content
            entries.append(item)
            if len(entries) >= 1500:
                break
        mem_used = self.procs.mem_used_kb()
        return {
            "cwd": self.cwd,
            "prompt_path": self.prompt_path(),
            "user": USER,
            "host": HOSTNAME,
            "clock": fmt_clock(self.clock),
            "files": entries,
            "processes": [
                {"pid": p.pid, "user": p.user, "name": p.name, "command": p.command,
                 "state": p.state, "cpu": p.cpu, "mem_kb": p.mem_kb}
                for p in self.procs.sorted()
            ],
            "services": [
                {"name": s.name, "description": s.description, "state": s.state,
                 "enabled": s.enabled, "main_pid": s.main_pid}
                for s in sorted(self.services.values(), key=lambda item: item.name)
            ],
            "system": {
                "cpu_percent": self.procs.cpu_total(),
                "mem_used_kb": mem_used, "mem_total_kb": MEM_TOTAL_KB,
                "disk_used": self.disk_used(), "disk_total": DISK_TOTAL,
                "disk_percent": self.disk_percent(),
                "process_count": len(self.procs.procs),
            },
        }


def base_environment() -> Environment:
    """모든 스테이지가 공유하는 Ubuntu 유사 기본 트리."""
    env = Environment()
    fs = env.fs
    for path in ("/bin", "/usr/bin", "/usr/lib", "/etc", "/var", "/var/log", "/opt", "/srv"):
        fs.seed_dir(path, owner="root")
    fs.seed_dir("/tmp", mode=0o777, owner="root")
    fs.seed_dir("/root", mode=0o700, owner="root")
    fs.seed_dir("/dev", owner="root")
    fs.seed_file("/dev/null", "", mode=0o666, owner="root")
    fs.seed_file("/etc/hostname", "playmate\n", owner="root")
    fs.seed_file("/etc/os-release",
                 'PRETTY_NAME="Ubuntu 24.04 LTS (PLAYMATE Virtual Lab)"\nNAME="Ubuntu"\n'
                 'VERSION_ID="24.04"\nID=ubuntu\n# 이 시스템은 학습용 가상 환경입니다.\n', owner="root")
    fs.seed_file("/etc/shadow", "root:*:19000:0:99999:7:::\n", mode=0o640, owner="root")
    fs.seed_file("/var/log/syslog", "Mar  2 08:59:58 playmate systemd[1]: Startup finished.\n",
                 mode=0o640, owner="root")
    fs.seed_dir(HOME, owner=USER)
    fs.seed_file(f"{HOME}/.bashrc", "# ~/.bashrc (가상)\nalias ll='ls -alF'\nexport PS1='\\u@\\h:\\w\\$ '\n")
    fs.seed_file(f"{HOME}/.profile", "# ~/.profile (가상)\n")
    env.procs.add(Process(1, "systemd", "/sbin/init", user="root", ppid=0, cpu=0.0, mem_kb=11264, start="08:59"))
    env.procs.add(Process(412, "sshd", "sshd: /usr/sbin/sshd -D", user="root", cpu=0.0, mem_kb=8192, start="08:59"))
    env.procs.add(Process(980, "cron", "/usr/sbin/cron -f", user="root", cpu=0.0, mem_kb=3072, start="08:59"))
    env.procs.add(Process(1200, "bash", "-bash", user=USER, ppid=412, cpu=0.0, mem_kb=5120, start="09:00"))
    env.procs.next_pid = 1300
    return env
