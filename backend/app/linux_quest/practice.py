"""자유 실습 모드용 샌드박스(점수·XP 없음)."""
from __future__ import annotations

from .environment import Environment, base_environment
from .stages.kit import d, f, lines, proc, service
from .stages.normal import APP_LOG


def practice_environment() -> Environment:
    env = base_environment()
    d(env, "~/documents", "~/projects/demo/src", "~/workspace", "~/downloads")
    f(env, "~/README.txt", lines(
        "LINUX QUEST 자유 실습 환경입니다.",
        "- 점수와 XP 는 지급되지 않아요. 마음껏 실험하세요!",
        "- 'reset' 버튼으로 언제든 처음 상태로 되돌릴 수 있어요.",
        "- 추천 실습: ls -la, mkdir -p a/b, echo hi > a/b/x.txt, grep ERROR /var/log/playmate/app.log | wc -l",
    ))
    f(env, "~/documents/notes.txt", lines("banana", "apple", "cherry", "apple", "banana", "apple"))
    f(env, "~/projects/demo/src/hello.c", lines('#include <stdio.h>', '', 'int main(void) {',
                                                '    printf("Hello, LINUX QUEST!\\n");', '    return 0;', '}'))
    f(env, "~/projects/demo/run.sh", lines("#!/bin/bash", "echo \"demo script running\"", "ls"))
    f(env, "~/.hidden_tip", "숨김 파일은 ls -a 로 볼 수 있어요.\n")
    d(env, "/var/log/playmate", owner="root")
    f(env, "/var/log/playmate/app.log", APP_LOG, owner="root")
    proc(env, 2048, "data-sync", "/usr/local/bin/data-sync --loop", cpu=35.0, mem_kb=262144, state="R")
    proc(env, 2300, "nginx", "nginx: master process /usr/sbin/nginx", cpu=0.1, mem_kb=12288)
    d(env, "/etc/playmate")
    f(env, "/etc/playmate/api.conf", lines("PORT=8080", "DEBUG=false"))
    service(env, name="playmate-api", description="PLAYMATE API Server", process_name="playmate-api",
            command="/srv/playmate/bin/playmate-api", config_path="/etc/playmate/api.conf",
            config_required=["PORT=8080"], running=True, pid=3000)
    env.clock += 60
    return env
