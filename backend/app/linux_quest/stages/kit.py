"""스테이지 데이터 작성용 도우미(가상 환경 시드 전용)."""
from __future__ import annotations

from ..environment import Environment
from ..system import Process, Service
from ..vfs import HOME

LEADER = ("한서진 팀장", "PLAYMATE 개발팀 팀장")
SENIOR = ("윤재민 선임", "백엔드 선임 개발자")
OPS = ("오하늘 매니저", "시스템 운영팀")
BOT = ("PLAYMATE Monitor", "장애 알림 봇")


def h(path: str) -> str:
    return HOME + path[1:] if path.startswith("~") else path


def d(env: Environment, *paths: str, mode: int = 0o755, owner: str = "player"):
    for path in paths:
        env.fs.seed_dir(h(path), mode=mode, owner=owner)


def f(env: Environment, path: str, content: str = "", *, mode: int = 0o644, owner: str = "player",
      virtual_size: int | None = None):
    path = h(path)
    parent = path.rsplit("/", 1)[0] or "/"
    if env.fs.lookup(parent) is None:
        env.fs.seed_dir(parent, owner=owner)
    env.fs.seed_file(path, content, mode=mode, owner=owner, virtual_size=virtual_size)


def proc(env: Environment, pid: int, name: str, command: str, **kwargs):
    env.procs.add(Process(pid=pid, name=name, command=command, **kwargs))


def service(env: Environment, *, running: bool = True, pid: int | None = None, **kwargs) -> Service:
    svc = Service(**kwargs)
    env.services[svc.name] = svc
    if running:
        svc.state = "active"
        svc.main_pid = pid
        if pid is not None:
            env.procs.add(Process(pid=pid, name=svc.process_name, command=svc.command, user="player",
                                  cpu=svc.cpu, mem_kb=svc.mem_kb, service=svc.name, start="08:59"))
        svc.journal.append(f"Mar 02 08:59:30 playmate systemd[1]: Started {svc.description}.")
    else:
        svc.state = kwargs.get("state", "failed") if "state" in kwargs else "failed"
    return svc


def lines(*items: str) -> str:
    return "".join(item + "\n" for item in items)


def ran(cmd: str, **kwargs) -> dict:
    return {"type": "ran", "cmd": cmd, **kwargs}
