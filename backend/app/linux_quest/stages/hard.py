"""HARD — DevOps Master: 장애 대응·복합 명령·빌드 (10 스테이지)."""
from __future__ import annotations

from . import Objective, Stage
from .kit import BOT, LEADER, OPS, SENIOR, d, f, lines, proc, ran, service

GB = 1024 ** 3
MB = 1024 ** 2
API_CMD = "/srv/playmate/bin/playmate-api --config /etc/playmate/api.conf"
GOOD_API_CONF = lines("PORT=8080", "DEBUG=false", "LOG_PATH=/var/log/playmate/app.log")
BROKEN_API_CONF = lines("PORT=80800", "DEBUG=true", "LOG_PATH=/var/log/playmate/debug.log")
GOOD_NGINX = lines("server {", "    listen 80;", "    server_name playmate.local;", "    location /api/ {",
                   "        proxy_pass http://127.0.0.1:8080;", "    }", "}")
BROKEN_NGINX = GOOD_NGINX.replace("listen 80;", "listen 80O;")
USERS_CSV = lines("member_id,nickname,cohort", "1,tux,7", "2,penguin,7", "3,kernel,8")
POSTS_CSV = lines("post_id,member_id,title", "10,1,리눅스 첫걸음", "11,3,LINUX QUEST 후기")
SIM_BUILD = ("이 스테이지의 gcc/make 는 교육용 '가상 빌드 엔진'입니다. 실제 C 컴파일러를 실행하지 않고 "
             "소스 구조(include, 세미콜론, 함수 정의·호출)를 분석해 컴파일·링크 결과를 시뮬레이션합니다.")

ACCESS_COUNTS = [("198.51.100.23", 9), ("10.0.3.7", 7), ("203.0.113.9", 6), ("192.168.0.12", 5),
                 ("172.16.4.20", 4), ("10.0.8.1", 2), ("10.0.9.9", 1)]
PATHS = ["/api/boards", "/api/quiz/sessions", "/api/gamezone/linux-quest/stages", "/api/restaurants", "/health"]


def _access_log() -> tuple[str, int]:
    pool = []
    for ip, count in ACCESS_COUNTS:
        pool.extend([ip] * count)
    ordered = []
    step = 7
    index = 0
    used = [False] * len(pool)
    for _ in range(len(pool)):
        while used[index]:
            index = (index + 1) % len(pool)
        ordered.append(pool[index])
        used[index] = True
        index = (index + step) % len(pool)
    rows = []
    errors = 0
    for i, ip in enumerate(ordered):
        status = 200
        if i % 6 == 4:
            status = (500, 502, 503)[i % 3]
            errors += 1
        elif i % 9 == 5:
            status = 404
        rows.append(f'{ip} - - [02/Mar/2026:09:{i:02d}:{(i * 7) % 60:02d} +0900] "GET {PATHS[i % len(PATHS)]} HTTP/1.1" '
                    f'{status} {1000 + i * 37}')
    return lines(*rows), errors


ACCESS_LOG, ERRORS_5XX = _access_log()
TOP5 = [ip for ip, _ in ACCESS_COUNTS[:5]]
TOP5_COUNTS = [count for _, count in ACCESS_COUNTS[:5]]

MAIN_C = lines('#include <stdio.h>', '#include "mathlib.h"', '', 'int main(void) {',
               '    printf("PLAYMATE Calculator\\n");', '    printf("2 + 3 = %d\\n", add(2, 3));',
               '    printf("7 * 6 = %d\\n", multiply(7, 6));', '    return 0;', '}')
MATHLIB_C = lines('#include "mathlib.h"', '', 'int add(int a, int b) {', '    return a + b;', '}', '',
                  'int multiply(int a, int b) {', '    return a * b;', '}')
MATHLIB_H = lines('#ifndef MATHLIB_H', '#define MATHLIB_H', 'int add(int a, int b);',
                  'int multiply(int a, int b);', '#endif')
HELLO_C = lines('#include <stdio.h>', '#include "common.h"', '', 'int main(void) {', '    banner("hello");',
                '    printf("Hello from Makefile!\\n");', '    return 0;', '}')
COUNTER_C = lines('#include <stdio.h>', '#include "common.h"', '', 'int main(void) {', '    banner("counter");',
                  '    printf("count=%d\\n", triple(1));', '    return 0;', '}')
COMMON_C = lines('#include <stdio.h>', '#include "common.h"', '', 'void banner(char *name) {',
                 '    printf("== PLAYMATE TOOL ==\\n");', '}', '', 'int triple(int n) {', '    return n * 3;', '}')
COMMON_H = lines('#ifndef COMMON_H', '#define COMMON_H', 'void banner(char *name);', 'int triple(int n);', '#endif')
MAKEFILE = lines("CC = gcc", "CFLAGS = -Wall -O2", "", "all: hello counter", "",
                 "hello: hello.o common.o", "\t$(CC) $(CFLAGS) $^ -o $@", "",
                 "counter: counter.o common.o", "\t$(CC) $(CFLAGS) $^ -o $@", "",
                 "%.o: %.c common.h", "\t$(CC) $(CFLAGS) -c $< -o $@", "",
                 "clean:", "\trm -f hello counter *.o", "", ".PHONY: all clean")


def _ops_base(env):
    d(env, "/srv/playmate/bin", "/etc/playmate", "/var/log/playmate", "~/incident")
    f(env, "/srv/playmate/bin/playmate-api", "#!/bin/bash\necho playmate-api\n", mode=0o755)
    f(env, "/etc/playmate/api.conf", GOOD_API_CONF)
    f(env, "/var/log/playmate/app.log", lines("2026-03-02 08:00:01 INFO  [api] boot"))
    proc(env, 2300, "nginx", "nginx: master process /usr/sbin/nginx", cpu=0.1, mem_kb=12288, start="08:59")


def _api(env, *, running: bool, **kwargs):
    return service(env, name="playmate-api", description="PLAYMATE API Server", process_name="playmate-api",
                   command=API_CMD, config_path="/etc/playmate/api.conf", config_required=["PORT=8080"],
                   config_forbidden=["DEBUG=true"], running=running, pid=3000 if running else None, **kwargs)


def setup_01(env):
    _ops_base(env)
    f(env, "/var/log/playmate/api.log", lines(
        "2026-03-02 09:01:10 INFO  [api] deploy v2.4.0 started",
        "2026-03-02 09:01:12 INFO  [api] loading config /etc/playmate/api.conf",
        "2026-03-02 09:01:12 ERROR [api] bind 0.0.0.0:8080 failed: Address already in use",
        "2026-03-02 09:01:12 FATAL [api] shutting down (exit 1)"))
    proc(env, 3100, "legacy-api", "/srv/playmate/old/legacy-api --port 8080", cpu=0.4, mem_kb=204800, start="07:30")
    svc = _api(env, running=False, blocked_by_process="legacy-api")
    svc.journal += ["Mar 02 09:01:12 playmate playmate-api[3021]: ERROR bind 0.0.0.0:8080: Address already in use",
                    "Mar 02 09:01:12 playmate systemd[1]: playmate-api.service: Failed with result 'exit-code'."]


def setup_02(env):
    d(env, "/var/log/nginx", owner="root")
    f(env, "/var/log/nginx/access.log", ACCESS_LOG, owner="root")
    d(env, "~/analysis")


def setup_03(env):
    _ops_base(env)
    f(env, "/var/log/playmate/debug.log", "2026-03-02 DEBUG verbose trace ...\n", virtual_size=int(12.5 * GB))
    f(env, "/var/log/playmate/app.log", lines("2026-03-02 08:00:01 INFO  [api] boot", "(운영 로그 — 보존 필요)"),
      virtual_size=2 * MB)
    f(env, "/tmp/core.4411", "(core dump)\n", virtual_size=500 * MB)
    svc = _api(env, running=False, requires_disk_below=90)
    svc.journal.append("Mar 02 09:10:02 playmate playmate-api[3021]: FATAL: could not write pid file: "
                       "No space left on device")


def setup_04(env):
    _ops_base(env)
    _api(env, running=True)
    d(env, "/tmp/.cache", mode=0o755)
    f(env, "/tmp/.cache/kworker-update", "\x7fELF (suspicious binary)\n", mode=0o755)
    proc(env, 4242, "kworker-update", "/tmp/.cache/kworker-update --pool stratum+tcp://203.0.113.50:3333",
         cpu=98.5, mem_kb=524288, state="R", start="03:12", ignores_term=True)


def setup_05(env):
    _ops_base(env)
    f(env, "/etc/playmate/nginx.conf", BROKEN_NGINX)
    f(env, "/etc/playmate/nginx.conf.bak", GOOD_NGINX)
    del env.procs.procs[2300]
    svc = service(env, name="nginx", description="nginx web server", process_name="nginx",
                  command="nginx: master process /usr/sbin/nginx", config_path="/etc/playmate/nginx.conf",
                  config_required=["listen 80;"], config_forbidden=["80O"], running=False)
    svc.journal.append('Mar 02 09:20:41 playmate nginx[2299]: nginx: [emerg] invalid port in "80O" of the "listen" '
                       "directive in /etc/playmate/nginx.conf:2")


def setup_06(env):
    _ops_base(env)
    d(env, "/srv/playmate", "/backup")
    archive = [
        {"name": "data/", "dir": True, "mode": 0o755, "content": "", "mtime": 0, "virtual_size": None,
         "binary": None, "archive": None},
        {"name": "data/users.csv", "dir": False, "mode": 0o644, "content": USERS_CSV, "mtime": 0,
         "virtual_size": None, "binary": None, "archive": None},
        {"name": "data/posts.csv", "dir": False, "mode": 0o644, "content": POSTS_CSV, "mtime": 0,
         "virtual_size": None, "binary": None, "archive": None},
    ]
    f(env, "/backup/playmate-data-0301.tar.gz", "\x00PLAYMATE-VIRTUAL-TAR\x00")
    node = env.fs.lookup("/backup/playmate-data-0301.tar.gz")
    node.archive = archive
    node.virtual_size = 412
    svc = _api(env, running=False, requires_paths=["/srv/playmate/data/users.csv", "/srv/playmate/data/posts.csv"])
    svc.journal.append("Mar 02 09:30:05 playmate playmate-api[3021]: FATAL: required file not found: "
                       "/srv/playmate/data/users.csv")


def setup_07(env):
    _ops_base(env)
    d(env, "/srv/playmate/release/bin", "/srv/playmate/release/config", "/srv/playmate/release/logs")
    d(env, "/srv/playmate/release/uploads", mode=0o777)
    f(env, "/srv/playmate/release/bin/start.sh", lines("#!/bin/bash", "echo \"starting playmate-api\""))
    f(env, "/srv/playmate/release/config/secret.key", "virtual-secret-key-not-real\n")
    f(env, "/srv/playmate/release/config/app.conf", GOOD_API_CONF)
    svc = _api(env, running=False, executable_paths=["/srv/playmate/release/bin/start.sh"])
    svc.journal.append("Mar 02 09:40:00 playmate playmate-api[3021]: FATAL: cannot execute "
                       "/srv/playmate/release/bin/start.sh: Permission denied")


def setup_08(env):
    f(env, "~/build/calc/main.c", MAIN_C)
    f(env, "~/build/calc/mathlib.c", MATHLIB_C)
    f(env, "~/build/calc/mathlib.h", MATHLIB_H)


def setup_09(env):
    f(env, "~/build/tools/Makefile", MAKEFILE)
    f(env, "~/build/tools/hello.c", HELLO_C)
    f(env, "~/build/tools/counter.c", COUNTER_C)
    f(env, "~/build/tools/common.c", COMMON_C)
    f(env, "~/build/tools/common.h", COMMON_H)


def setup_10(env):
    _ops_base(env)
    f(env, "/etc/playmate/api.conf", BROKEN_API_CONF)
    f(env, "/etc/playmate/api.conf.bak", GOOD_API_CONF)
    f(env, "/var/log/playmate/debug.log", "DEBUG flood ...\n", virtual_size=int(12.8 * GB))
    f(env, "/var/log/playmate/app.log", lines("2026-03-02 08:00:01 INFO  [api] boot",
                                              "2026-03-02 10:02:44 WARN  [api] config reloaded with DEBUG=true",
                                              "2026-03-02 10:05:13 ERROR [disk] write failed: No space left on device"),
      virtual_size=3 * MB)
    f(env, "/srv/playmate/bin/log-flooder", "#!/bin/bash\n# debug tool\n", mode=0o755)
    proc(env, 5150, "log-flooder", "/srv/playmate/bin/log-flooder --verbose --port 8080", cpu=64.0,
         mem_kb=262144, state="R", start="10:01", ignores_term=True)
    env.hooks.append({"type": "grow", "process": "log-flooder", "path": "/var/log/playmate/debug.log",
                      "bytes": 64 * MB, "line": "DEBUG flood ...\n"})
    svc = _api(env, running=False, requires_disk_below=90, blocked_by_process="log-flooder")
    svc.journal += ["Mar 02 10:05:13 playmate playmate-api[3021]: ERROR write failed: No space left on device",
                    "Mar 02 10:05:14 playmate playmate-api[3021]: ERROR invalid PORT=80800 in /etc/playmate/api.conf",
                    "Mar 02 10:05:14 playmate systemd[1]: playmate-api.service: Failed with result 'exit-code'."]


def _api_active():
    return {"type": "service", "name": "playmate-api", "state": "active"}


STAGES = [
    Stage(
        id="hard-01", difficulty="HARD", order=1, title="서비스 장애 원인 분석", setup=setup_01,
        sender=BOT[0], sender_role=BOT[1],
        story="[ALERT] playmate-api 서비스 다운 (배포 v2.4.0 직후)\n서비스 상태와 로그를 조사해 원인을 찾고, "
              "원인(포트 번호 포함)을 ~/incident/cause.txt 에 기록한 뒤 서비스를 복구하세요.",
        objectives=(
            Objective("status", "systemctl status 로 서비스 상태를 확인한다", (ran("systemctl", args_any=["status"], exit=None),)),
            Objective("logs", "로그(journalctl 또는 api.log)에서 오류 메시지를 찾는다",
                      ({"type": "any", "of": [ran("journalctl", output_contains="Address already in use"),
                                              ran("tail", output_contains="Address already in use"),
                                              ran("grep", output_contains="Address already in use"),
                                              ran("cat", output_contains="Address already in use")]},)),
            Objective("cause", "원인을 cause.txt 에 기록한다(포트 번호 포함)",
                      ({"type": "contains", "path": "~/incident/cause.txt", "values": ["8080"]},)),
            Objective("recover", "포트를 점유한 이전 프로세스를 정리하고 서비스를 다시 시작한다",
                      ({"type": "process_absent", "name": "legacy-api"}, _api_active())),
        ),
        hints=("systemctl status 서비스, journalctl -u 서비스, tail 로그 를 차례로 확인하세요.",
               "'Address already in use' 는 같은 포트를 다른 프로세스가 쓰고 있다는 뜻이에요. ps aux 로 8080 을 쓰는 프로세스를 찾아보세요.",
               "systemctl status playmate-api → tail /var/log/playmate/api.log → echo \"8080 port in use by legacy-api\" > ~/incident/cause.txt "
               "→ ps aux | grep 8080 → kill 3100 → systemctl start playmate-api"),
        commands=("systemctl status", "journalctl", "tail", "ps aux", "kill", "systemctl start"),
        concept="장애 대응은 '상태 확인 → 로그 → 원인 가설 → 조치 → 검증' 순서입니다. 포트 충돌(EADDRINUSE)은 이전 버전 프로세스가 "
                "남아 있을 때 흔히 발생합니다.",
        solution=("systemctl status playmate-api", "tail -n 5 /var/log/playmate/api.log",
                  'echo "cause: port 8080 already in use by legacy-api (pid 3100)" > ~/incident/cause.txt',
                  "ps aux | grep 8080", "kill 3100", "systemctl start playmate-api", "systemctl is-active playmate-api"),
        alternatives=(("systemctl status playmate-api", "journalctl -u playmate-api -n 20",
                       "echo 8080 > ~/incident/cause.txt", "kill -9 3100", "systemctl restart playmate-api"),),
        tags=("process", "log"),
    ),
    Stage(
        id="hard-02", difficulty="HARD", order=2, title="복합 파이프라인 로그 분석", setup=setup_02,
        sender=LEADER[0], sender_role=LEADER[1],
        story="트래픽 급증 원인 분석이 필요해요. /var/log/nginx/access.log 에서\n1) 요청이 가장 많은 IP 상위 5개를 'uniq -c' 형식"
              "(횟수 IP) 그대로 ~/analysis/top5_ips.txt 에\n2) 5xx 응답 줄 수를 ~/analysis/5xx_count.txt 에 저장해 주세요.",
        objectives=(
            Objective("pipeline", "grep → sort → uniq -c → sort -rn 파이프라인으로 IP 빈도를 집계한다",
                      (ran("uniq", flags_any=["c"], piped_with="sort"),)),
            Objective("top5", "상위 5개 IP 를 횟수와 함께 top5_ips.txt 로 저장한다",
                      ({"type": "ranking", "path": "~/analysis/top5_ips.txt", "values": TOP5, "counts": TOP5_COUNTS},)),
            Objective("5xx", "상태 코드 5xx 응답 줄 수를 5xx_count.txt 에 기록한다",
                      ({"type": "number", "path": "~/analysis/5xx_count.txt", "value": ERRORS_5XX},
                       ran("grep", args_any=["5"]))),
        ),
        hints=("각 줄의 첫 번째 필드가 IP 예요. grep -oE \"^[0-9.]+\" 로 IP 부분만 뽑을 수 있어요(-o: 일치 부분만).",
               "빈도 상위 N개: ... | sort | uniq -c | sort -rn | head -5. 5xx 는 상태 코드 앞뒤 공백까지 패턴에 넣으세요: \" 5[0-9][0-9] \"",
               "grep -oE \"^[0-9.]+\" /var/log/nginx/access.log | sort | uniq -c | sort -rn | head -5 > ~/analysis/top5_ips.txt "
               "→ grep -c \" 5[0-9][0-9] \" /var/log/nginx/access.log > ~/analysis/5xx_count.txt"),
        commands=("grep -oE", "sort", "uniq -c", "sort -rn", "head", "grep -c"),
        concept="로그 분석의 핵심은 '필드 추출 → 정렬 → 집계 → 정렬 → 상위 N' 파이프라인입니다. 정규식으로 원하는 부분만 뽑고 "
                "(-o), 앵커(^)로 줄 시작을 지정합니다.",
        solution=('grep -oE "^[0-9.]+" /var/log/nginx/access.log | sort | uniq -c | sort -rn | head -5 > ~/analysis/top5_ips.txt',
                  'grep -c " 5[0-9][0-9] " /var/log/nginx/access.log > ~/analysis/5xx_count.txt'),
        alternatives=(("cd /var/log/nginx", "grep -o '^[0-9.]*' access.log | sort | uniq -c | sort -nr | head -n 5 > ~/analysis/top5_ips.txt",
                       "grep -E '\" 5[0-9]{2} ' access.log | wc -l > ~/analysis/5xx_count.txt"),),
        tags=("log",),
    ),
    Stage(
        id="hard-03", difficulty="HARD", order=3, title="디스크 용량 부족", setup=setup_03,
        sender=OPS[0], sender_role=OPS[1],
        story="playmate-api 가 'No space left on device' 로 죽었어요. 디스크를 차지한 범인을 찾아 정리하고(사용률 80% 미만) "
              "서비스를 다시 올려 주세요. 운영 로그 app.log 는 감사 대상이라 절대 지우면 안 됩니다.",
        objectives=(
            Objective("df", "df -h 로 디스크 사용률을 확인한다", (ran("df"),)),
            Objective("du", "du 또는 find 로 용량을 많이 차지한 파일을 찾는다",
                      ({"type": "any", "of": [ran("du", output_contains="debug.log", exit=None),
                                              ran("find", output_contains="debug.log", exit=None),
                                              ran("ls", flags_any=["l"], output_contains="debug.log")]},)),
            Objective("clean", "디스크 사용률을 80% 미만으로 낮춘다(app.log 보존)",
                      ({"type": "disk_below", "percent": 80}, {"type": "exists", "path": "/var/log/playmate/app.log"})),
            Objective("service", "playmate-api 서비스를 다시 시작한다", (_api_active(),)),
        ),
        hints=("df -h 로 전체 사용률, du -sh 경로/* 로 어디가 큰지 좁혀 가요. find / -size +1G 도 좋아요.",
               "로그를 통째로 지우는 대신 > 파일 로 내용을 비울(truncate) 수도 있어요. 정리 후 서비스를 재시작해야 해요.",
               "df -h → du -sh /var/log/playmate/* → rm /var/log/playmate/debug.log (또는 > debug.log) → systemctl restart playmate-api"),
        commands=("df -h", "du -sh", "sort -h", "find -size", "rm", "systemctl restart"),
        concept="디스크 부족은 대개 로그·덤프 파일 때문입니다. df로 파일시스템 단위, du로 디렉터리 단위 사용량을 봅니다. "
                "실행 중인 프로세스가 연 파일은 rm보다 truncate(> 파일)가 안전한 경우가 많습니다.",
        solution=("df -h", "du -sh /var/log/playmate/*", "rm /var/log/playmate/debug.log", "rm /tmp/core.4411",
                  "systemctl restart playmate-api"),
        alternatives=(("df -h /", "find / -size +100M", "> /var/log/playmate/debug.log", "systemctl start playmate-api"),
                      ("df", "du -ah /var | sort -h", "cat /dev/null > /var/log/playmate/debug.log", "systemctl restart playmate-api")),
        tags=("log",),
    ),
    Stage(
        id="hard-04", difficulty="HARD", order=4, title="비정상 프로세스 종료", setup=setup_04,
        sender=BOT[0], sender_role=BOT[1],
        story="[ALERT] CPU 98% 지속. 커널 스레드처럼 이름을 위장한 의심 프로세스가 외부 채굴 풀에 접속 중입니다.\n"
              "의심 프로세스를 강제 종료하고 실행 파일을 삭제하세요. playmate-api 와 nginx 는 계속 동작해야 합니다.",
        objectives=(
            Objective("find", "top 또는 ps 로 의심 프로세스를 찾는다",
                      ({"type": "any", "of": [ran("top", output_contains="kworker-update"),
                                              ran("ps", output_contains="kworker-update")]},)),
            Objective("kill", "의심 프로세스를 종료한다(SIGTERM 을 무시합니다)", ({"type": "process_absent", "name": "kworker-update"},)),
            Objective("remove", "숨김 디렉터리의 실행 파일을 삭제한다", ({"type": "absent", "path": "/tmp/.cache/kworker-update"},)),
            Objective("keep", "정상 서비스(playmate-api, nginx)는 유지한다",
                      (_api_active(), {"type": "process_running", "name": "nginx"}, ran("kill"))),
        ),
        hints=("top 은 CPU 사용률 순으로 보여줘요. ps aux 의 COMMAND 열에서 실행 경로를 확인하세요.",
               "kill PID 후에도 살아 있다면 SIGTERM 을 무시하는 거예요. kill -9 는 강제 종료(SIGKILL)입니다.",
               "top → kill 4242 → ps aux (여전히 존재) → kill -9 4242 → ls -la /tmp/.cache → rm /tmp/.cache/kworker-update"),
        commands=("top", "ps aux", "kill", "kill -9", "ls -a", "rm"),
        concept="SIGTERM(15)은 정상 종료 '요청'이라 무시될 수 있고, SIGKILL(9)은 즉시 강제 종료합니다. 데이터 손상 위험이 있으므로 "
                "-9 는 마지막 수단으로 씁니다. 숨김 디렉터리(.cache)에 숨은 실행 파일도 함께 제거해야 재발을 막습니다.",
        solution=("top", "kill 4242", "ps aux | grep kworker", "kill -9 4242", "ls -la /tmp/.cache",
                  "rm /tmp/.cache/kworker-update"),
        alternatives=(("ps aux", "kill -KILL 4242", "rm -r /tmp/.cache"),),
        tags=("process",),
    ),
    Stage(
        id="hard-05", difficulty="HARD", order=5, title="서비스 설정 파일 복구", setup=setup_05,
        sender=SENIOR[0], sender_role=SENIOR[1],
        story="누군가 /etc/playmate/nginx.conf 를 잘못 수정해서 nginx 가 뜨지 않아요. 분석을 위해 망가진 파일은 "
              "nginx.conf.broken 으로 보관하고, 백업(nginx.conf.bak)으로 설정을 복구한 뒤 nginx 를 재시작해 주세요.",
        objectives=(
            Objective("diagnose", "서비스 상태·로그로 설정 오류를 확인한다",
                      ({"type": "any", "of": [ran("systemctl", args_any=["status"], exit=None, output_contains="80O"),
                                              ran("journalctl", output_contains="80O"),
                                              ran("grep", output_contains="80O"), ran("cat", output_contains="80O")]},)),
            Objective("keep", "망가진 설정을 nginx.conf.broken 으로 보관한다",
                      ({"type": "contains", "path": "/etc/playmate/nginx.conf.broken", "values": ["80O"]},)),
            Objective("restore", "백업으로 nginx.conf 를 복구한다",
                      ({"type": "content", "path": "/etc/playmate/nginx.conf", "equals": GOOD_NGINX},
                       {"type": "exists", "path": "/etc/playmate/nginx.conf.bak"})),
            Objective("restart", "nginx 서비스를 재시작해 active 상태로 만든다",
                      ({"type": "service", "name": "nginx", "state": "active"},)),
        ),
        hints=("systemctl status nginx 의 마지막 로그가 오류 위치를 알려줘요.",
               "mv 로 망가진 파일 이름을 바꾸고, cp 로 백업을 원래 이름으로 복사하세요. 백업 원본(.bak)은 남겨 두세요.",
               "systemctl status nginx → cd /etc/playmate → mv nginx.conf nginx.conf.broken → cp nginx.conf.bak nginx.conf → systemctl restart nginx"),
        commands=("systemctl status", "mv", "cp", "systemctl restart"),
        concept="설정 변경 전 백업(.bak)은 가장 빠른 복구 수단입니다. 망가진 파일도 바로 지우지 말고 보관해 원인 분석(포스트모템)에 씁니다.",
        solution=("systemctl status nginx", "cd /etc/playmate", "mv nginx.conf nginx.conf.broken",
                  "cp nginx.conf.bak nginx.conf", "systemctl restart nginx"),
        alternatives=(("grep -n listen /etc/playmate/nginx.conf", "cp /etc/playmate/nginx.conf /etc/playmate/nginx.conf.broken",
                       "cp /etc/playmate/nginx.conf.bak /etc/playmate/nginx.conf", "systemctl start nginx"),),
        tags=("permission",),
    ),
    Stage(
        id="hard-06", difficulty="HARD", order=6, title="백업으로 데이터 복원", setup=setup_06,
        sender=LEADER[0], sender_role=LEADER[1],
        story="스크립트 실수로 /srv/playmate/data 디렉터리가 통째로 삭제됐어요! /backup/playmate-data-0301.tar.gz 에서 "
              "내용을 먼저 확인하고, /srv/playmate 아래에 복원한 뒤 서비스를 다시 올려 주세요.",
        objectives=(
            Objective("inspect", "tar -t 로 백업 아카이브 내용을 먼저 확인한다",
                      (ran("tar", flags_any=["t"], output_contains="data/users.csv"),)),
            Objective("restore", "data/users.csv, data/posts.csv 를 /srv/playmate/data 로 복원한다",
                      ({"type": "content", "path": "/srv/playmate/data/users.csv", "equals": USERS_CSV},
                       {"type": "content", "path": "/srv/playmate/data/posts.csv", "equals": POSTS_CSV})),
            Objective("service", "playmate-api 를 다시 시작한다", (_api_active(),)),
        ),
        hints=("tar -tzvf 아카이브 로 안에 어떤 경로가 들어 있는지 먼저 보세요.",
               "-C 경로 를 주면 그 위치를 기준으로 풀려요. 아카이브 안 경로가 data/... 이므로 /srv/playmate 에 풀면 돼요.",
               "tar -tzvf /backup/playmate-data-0301.tar.gz → tar -xzvf /backup/playmate-data-0301.tar.gz -C /srv/playmate → systemctl restart playmate-api"),
        commands=("tar -t", "tar -x", "-C", "systemctl restart"),
        concept="복원 전에 아카이브 내부 경로를 확인해야 엉뚱한 위치에 풀리는 사고를 막습니다. -C 로 압축 해제 기준 디렉터리를 지정합니다.",
        solution=("tar -tzvf /backup/playmate-data-0301.tar.gz", "tar -xzvf /backup/playmate-data-0301.tar.gz -C /srv/playmate",
                  "systemctl restart playmate-api"),
        alternatives=(("tar -tf /backup/playmate-data-0301.tar.gz", "cd /srv/playmate", "tar -xzf /backup/playmate-data-0301.tar.gz",
                       "systemctl start playmate-api"),),
        tags=("file",),
    ),
    Stage(
        id="hard-07", difficulty="HARD", order=7, title="배포 환경 권한 점검", setup=setup_07,
        sender=OPS[0], sender_role=OPS[1],
        story="/srv/playmate/release 배포본의 보안 점검 결과가 나왔어요.\n- bin/start.sh 실행 권한 없음 → 서비스 기동 실패\n"
              "- config/secret.key 를 누구나 읽을 수 있음\n- uploads 가 누구나 쓸 수 있는 777\n권한을 바로잡고 서비스를 기동하세요.",
        objectives=(
            Objective("audit", "ls -l 또는 find -perm 으로 권한을 점검한다",
                      ({"type": "any", "of": [ran("ls", flags_any=["l"], output_contains="uploads"),
                                              ran("find", args_any=["-perm"]),
                                              ran("ls", flags_any=["l"], output_contains="secret.key")]},)),
            Objective("start", "start.sh 를 755 로(실행 가능, 다른 사용자 쓰기 불가) 설정한다",
                      ({"type": "mode", "path": "/srv/playmate/release/bin/start.sh", "mode": "755"},)),
            Objective("secret", "secret.key 를 600 으로 설정한다",
                      ({"type": "mode", "path": "/srv/playmate/release/config/secret.key", "mode": "600"},)),
            Objective("uploads", "uploads 디렉터리에서 다른 사용자 쓰기 권한을 제거한다",
                      ({"type": "mode_bits", "path": "/srv/playmate/release/uploads", "has": 0o700, "lacks": 0o022},)),
            Objective("service", "playmate-api 를 기동한다", (_api_active(),)),
        ),
        hints=("ls -lR /srv/playmate/release 또는 find /srv/playmate/release -perm 777 로 문제를 찾아요.",
               "디렉터리는 x 권한이 있어야 들어갈 수 있어요. 755 = rwxr-xr-x, 600 = rw-------",
               "chmod 755 bin/start.sh → chmod 600 config/secret.key → chmod 755 uploads → systemctl restart playmate-api"),
        commands=("ls -lR", "find -perm", "chmod 755", "chmod 600", "systemctl restart"),
        concept="최소 권한 원칙: 실행 파일은 755, 비밀 키는 600, 업로드 디렉터리는 777 금지. 777 디렉터리는 누구나 악성 파일을 올릴 수 있어 위험합니다.",
        solution=("ls -lR /srv/playmate/release", "cd /srv/playmate/release", "chmod 755 bin/start.sh",
                  "chmod 600 config/secret.key", "chmod 755 uploads", "systemctl restart playmate-api"),
        alternatives=(("find /srv/playmate/release -perm 777", "chmod u+x,go-w /srv/playmate/release/bin/start.sh",
                       "chmod 755 /srv/playmate/release/bin/start.sh", "chmod go-rwx /srv/playmate/release/config/secret.key",
                       "chmod go-w /srv/playmate/release/uploads", "systemctl start playmate-api"),),
        tags=("permission",),
    ),
    Stage(
        id="hard-08", difficulty="HARD", order=8, title="GCC 빌드 [시뮬레이션]", setup=setup_08,
        sender=SENIOR[0], sender_role=SENIOR[1],
        story="~/build/calc 의 C 계산기를 빌드해 주세요. main.c 는 mathlib.c 의 함수를 사용해요. mathlib.c 는 먼저 오브젝트 파일"
              "(mathlib.o)로 컴파일하고, main.c 와 링크해서 실행 파일 calc 를 만든 뒤 실행 결과를 확인해 주세요.",
        objectives=(
            Objective("object", "gcc -c 로 mathlib.o 오브젝트 파일을 만든다",
                      ({"type": "binary", "path": "~/build/calc/mathlib.o", "kind": "object"},)),
            Objective("link", "main.c 와 mathlib 를 링크해 실행 파일 calc 를 만든다",
                      ({"type": "binary", "path": "~/build/calc/calc", "kind": "exe", "sources": ["main.c", "mathlib.c"]},)),
            Objective("run", "./calc 를 실행해 2 + 3 = 5 결과를 확인한다", (ran("./calc", output_contains="2 + 3 = 5"),)),
        ),
        hints=("gcc main.c -o calc 만 하면 add 함수를 찾지 못해 'undefined reference' 링크 오류가 나요. 왜 그런지 확인해 보세요.",
               "-c 는 링크 없이 .o 만 만들어요. 링크할 때는 필요한 .c/.o 를 모두 넘겨야 해요.",
               "cd ~/build/calc → gcc -c mathlib.c → gcc main.c mathlib.o -o calc → ./calc"),
        commands=("gcc -c", "gcc -o", "./calc"),
        concept="C 빌드는 컴파일(.c → .o)과 링크(.o들 → 실행 파일) 두 단계입니다. 'undefined reference' 는 컴파일은 됐지만 링크 단계에서 "
                "함수 정의를 찾지 못했다는 뜻입니다. (가상 빌드 엔진 시뮬레이션)",
        solution=("cd ~/build/calc", "gcc -Wall -c mathlib.c", "gcc -Wall main.c mathlib.o -o calc", "./calc"),
        alternatives=(("cd build/calc", "gcc -c mathlib.c -o mathlib.o", "gcc -c main.c", "gcc main.o mathlib.o -o calc", "./calc"),),
        tags=("build",), simulated_note=SIM_BUILD,
    ),
    Stage(
        id="hard-09", difficulty="HARD", order=9, title="Makefile 다중 빌드 [시뮬레이션]", setup=setup_09,
        sender=LEADER[0], sender_role=LEADER[1],
        story="~/build/tools 에는 hello, counter 두 프로그램이 공통 모듈 common.c 를 공유해요. 매번 gcc 를 치지 말고 "
              "Makefile 로 한 번에 빌드한 뒤 두 프로그램을 실행해 보고, 다시 make 를 실행해 증분 빌드가 동작하는지 확인해 주세요.",
        objectives=(
            Objective("make", "make 로 전체(all) 빌드를 실행한다", (ran("make"),)),
            Objective("binaries", "hello 와 counter 실행 파일이 만들어진다",
                      ({"type": "binary", "path": "~/build/tools/hello", "kind": "exe", "sources": ["hello.c", "common.c"]},
                       {"type": "binary", "path": "~/build/tools/counter", "kind": "exe", "sources": ["counter.c", "common.c"]})),
            Objective("run", "./counter 를 실행해 count=3 을 확인한다", (ran("./counter", output_contains="count=3"),)),
            Objective("incremental", "다시 make 를 실행해 이미 최신 상태(up to date)임을 확인한다",
                      ({"type": "any", "of": [ran("make", output_contains="up to date"),
                                              ran("make", output_contains="Nothing to be done")]},)),
        ),
        hints=("cat Makefile 로 규칙(대상: 의존성 + 탭으로 시작하는 명령)을 먼저 읽어 보세요.",
               "make 는 첫 번째 대상(all)을 빌드해요. 바뀐 파일이 없으면 다시 실행해도 아무것도 하지 않아요.",
               "cd ~/build/tools → make → ./hello → ./counter → make"),
        commands=("make", "make clean", "Makefile"),
        concept="make 는 대상과 의존성의 수정 시간을 비교해 바뀐 부분만 다시 빌드합니다. $@(대상), $<(첫 의존성), $^(모든 의존성)은 "
                "자동 변수입니다. (가상 빌드 엔진 시뮬레이션)",
        solution=("cd ~/build/tools", "cat Makefile", "make", "./hello", "./counter", "make"),
        alternatives=(("make -C ~/build/tools all", "cd ~/build/tools", "./counter", "make counter"),),
        tags=("build",), simulated_note=SIM_BUILD,
    ),
    Stage(
        id="hard-10", difficulty="HARD", order=10, title="FINAL BOSS — 서비스 장애 복구", setup=setup_10,
        sender=BOT[0], sender_role=BOT[1],
        story="[P1 INCIDENT 10:05] PLAYMATE 전 서비스 응답 없음. playmate-api FAILED.\n당직 엔지니어로서 원인을 모두 찾아 복구하세요.\n"
              "- 상태·로그 조사\n- 원인 프로세스 처리, 디스크 확보(app.log 보존), 설정 복구(/etc/playmate)\n- 서비스 기동\n"
              "- ~/incident/report.txt 에 3줄 이상 장애 보고서 작성(원인이 된 파일 이름 포함)",
        objectives=(
            Objective("investigate", "서비스 상태와 로그를 조사한다",
                      ({"type": "any", "of": [ran("systemctl", args_any=["status"], exit=None), ran("journalctl")]},
                       {"type": "any", "of": [ran("df"), ran("du")]})),
            Objective("process", "로그를 폭증시키는 원인 프로세스를 종료한다", ({"type": "process_absent", "name": "log-flooder"},)),
            Objective("disk", "디스크 사용률을 80% 미만으로 확보한다(app.log 보존)",
                      ({"type": "disk_below", "percent": 80}, {"type": "exists", "path": "/var/log/playmate/app.log"})),
            Objective("config", "api.conf 를 정상 설정(PORT=8080, DEBUG 비활성)으로 복구한다",
                      ({"type": "contains", "path": "/etc/playmate/api.conf", "values": ["PORT=8080"]},
                       {"type": "not_contains", "path": "/etc/playmate/api.conf", "values": ["DEBUG=true", "80800"]})),
            Objective("service", "playmate-api 를 기동해 active 로 만든다", (_api_active(),)),
            Objective("report", "장애 보고서(3줄 이상, debug.log 와 api.conf 언급)를 작성한다",
                      ({"type": "min_lines", "path": "~/incident/report.txt", "count": 3},
                       {"type": "contains", "path": "~/incident/report.txt", "values": ["debug.log", "api.conf"],
                        "ignore_case": True})),
        ),
        hints=("systemctl status playmate-api 와 journalctl -u playmate-api 에 원인이 3가지 있어요: 디스크, 설정, 포트.",
               "프로세스가 살아 있는 동안 로그를 지우면 다시 쌓여요(가상 환경도 그렇게 동작합니다). 순서가 중요해요! "
               "log-flooder 는 SIGTERM 을 무시합니다.",
               "journalctl -u playmate-api → ps aux | grep flooder → kill -9 5150 → rm /var/log/playmate/debug.log → "
               "cp /etc/playmate/api.conf.bak /etc/playmate/api.conf → systemctl restart playmate-api → echo 로 report.txt 3줄 작성"),
        commands=("systemctl", "journalctl", "ps aux", "kill -9", "df -h", "du", "rm", "cp", "echo >>"),
        concept="실제 장애는 원인이 하나가 아닌 경우가 많습니다. 증상을 일으키는 '근본 원인(로그 폭증 프로세스)'을 먼저 제거하고, "
                "그 결과(디스크·설정)를 정리한 뒤 서비스를 복구하고 기록을 남기는 것이 DevOps 장애 대응의 정석입니다.",
        solution=("systemctl status playmate-api", "journalctl -u playmate-api", "df -h", "ps aux | grep log-flooder",
                  "kill -9 5150", "du -sh /var/log/playmate/*", "rm /var/log/playmate/debug.log",
                  "cp /etc/playmate/api.conf.bak /etc/playmate/api.conf", "systemctl restart playmate-api",
                  'echo "cause1: log-flooder filled debug.log (disk 98%)" > ~/incident/report.txt',
                  'echo "cause2: api.conf had DEBUG=true and PORT=80800" >> ~/incident/report.txt',
                  'echo "action: killed flooder, removed debug.log, restored api.conf, restarted api" >> ~/incident/report.txt'),
        alternatives=(("systemctl status playmate-api", "df -h", "top", "kill -KILL 5150", "> /var/log/playmate/debug.log",
                       "cd /etc/playmate", "mv api.conf api.conf.broken", "cp api.conf.bak api.conf",
                       "systemctl start playmate-api", "echo 'DEBUG.LOG flood' > ~/incident/report.txt",
                       "echo 'API.CONF broken' >> ~/incident/report.txt", "echo 'service restored' >> ~/incident/report.txt"),),
        tags=("process", "log", "permission"),
    ),
]
