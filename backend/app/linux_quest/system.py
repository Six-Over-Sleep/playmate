"""Process Simulator / Service Simulator.

가상 프로세스 테이블과 systemd 유사 서비스 상태만 관리한다. 실제 OS 프로세스와 무관하다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

DISK_TOTAL = 20 * 1024 ** 3          # 가상 루트 디스크 20G
DISK_BASE_USED = 6 * 1024 ** 3       # OS 영역(가상)
MEM_TOTAL_KB = 4 * 1024 * 1024       # 가상 메모리 4GiB
MEM_BASE_KB = 412 * 1024
SIGNALS = {"HUP": 1, "INT": 2, "KILL": 9, "TERM": 15, "STOP": 19, "CONT": 18}


@dataclass
class Process:
    pid: int
    name: str
    command: str
    user: str = "player"
    ppid: int = 1
    state: str = "S"
    cpu: float = 0.0
    mem_kb: int = 20480
    start: str = "09:00"
    ignores_term: bool = False
    service: str | None = None


@dataclass
class Service:
    name: str
    description: str
    state: str = "active"         # active | inactive | failed
    enabled: bool = True
    process_name: str = ""
    command: str = ""
    mem_kb: int = 65536
    cpu: float = 0.3
    config_path: str | None = None
    config_required: list[str] = field(default_factory=list)   # 설정 파일에 반드시 있어야 할 줄
    config_forbidden: list[str] = field(default_factory=list)  # 있으면 기동 실패하는 문자열
    requires_paths: list[str] = field(default_factory=list)    # 존재해야 하는 파일
    executable_paths: list[str] = field(default_factory=list)  # 실행 권한이 필요한 파일
    requires_disk_below: float | None = None                   # 디스크 사용률(%) 상한
    blocked_by_process: str | None = None                      # 이 프로세스가 살아 있으면 포트 충돌
    main_pid: int | None = None
    journal: list[str] = field(default_factory=list)
    since: str = "09:00:00"


class ProcessTable:
    def __init__(self):
        self.procs: dict[int, Process] = {}
        self.next_pid = 1000

    def add(self, proc: Process) -> Process:
        self.procs[proc.pid] = proc
        self.next_pid = max(self.next_pid, proc.pid + 1)
        return proc

    def spawn(self, name: str, command: str, **kwargs) -> Process:
        pid = self.next_pid
        self.next_pid += 7
        return self.add(Process(pid=pid, name=name, command=command, **kwargs))

    def by_name(self, name: str) -> list[Process]:
        return [p for p in self.procs.values() if p.name == name]

    def sorted(self) -> list[Process]:
        return [self.procs[pid] for pid in sorted(self.procs)]

    def cpu_total(self) -> float:
        return min(100.0, round(sum(p.cpu for p in self.procs.values() if p.state != "Z"), 1))

    def mem_used_kb(self) -> int:
        return MEM_BASE_KB + sum(p.mem_kb for p in self.procs.values() if p.state != "Z")


def human(size: int) -> str:
    """ls -h / df -h / du -h 스타일 크기."""
    units = ["", "K", "M", "G", "T"]
    value = float(size)
    for unit in units:
        if value < 1024 or unit == "T":
            if unit == "":
                return str(int(value))
            return (f"{value:.1f}" if value < 10 else f"{value:.0f}") + unit
        value /= 1024
    return str(size)


def parse_human(text: str) -> float:
    """sort -h 비교용: 1.5K, 20M, 3G 등을 바이트 수로 변환."""
    text = text.strip()
    if not text:
        return 0.0
    units = {"K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4}
    unit = text[-1].upper()
    try:
        if unit in units:
            return float(text[:-1]) * units[unit]
        return float(text)
    except ValueError:
        return 0.0
