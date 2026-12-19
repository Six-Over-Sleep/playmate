"""NORMAL — System Engineer: 권한·로그·프로세스 (10 스테이지)."""
from __future__ import annotations

from . import Objective, Stage
from .kit import LEADER, OPS, SENIOR, d, f, lines, proc, ran

APP_LOG_LINES = [
    "2026-03-02 08:00:01 INFO  [api] server started on :8080",
    "2026-03-02 08:00:05 INFO  [db] connection pool ready (size=10)",
    "2026-03-02 08:03:12 WARN  [api] slow request GET /api/boards 1520ms",
    "2026-03-02 08:05:44 ERROR [db] connection timeout after 3000ms",
    "2026-03-02 08:05:45 INFO  [api] retry 1/3 for DB connection",
    "2026-03-02 08:05:48 ERROR [db] connection timeout after 3000ms",
    "2026-03-02 08:06:02 INFO  [auth] discord login success member=1024",
    "2026-03-02 08:07:30 WARN  [cache] redis latency 420ms",
    "2026-03-02 08:10:11 ERROR [api] 500 Internal Server Error POST /api/quiz/sessions",
    "2026-03-02 08:11:00 INFO  [gamezone] linux-quest session created",
    "2026-03-02 08:12:19 INFO  [api] GET /api/restaurants 200 35ms",
    "2026-03-02 08:15:42 ERROR [db] deadlock detected on table quiz_sessions",
    "2026-03-02 08:16:03 WARN  [api] rate limit reached ip=10.0.3.7",
    "2026-03-02 08:20:55 INFO  [scheduler] job recruit-sync finished",
    "2026-03-02 08:21:30 ERROR [db] connection timeout after 3000ms",
    "2026-03-02 08:22:10 INFO  [api] health check ok",
    "2026-03-02 08:25:00 WARN  [disk] /var usage 81%",
    "2026-03-02 08:30:12 ERROR [mail] SMTP authentication failed",
    "2026-03-02 08:31:45 INFO  [auth] logout member=1024",
    "2026-03-02 08:33:20 ERROR [api] 502 Bad Gateway upstream=career-news",
    "2026-03-02 08:40:01 INFO  [api] GET /api/boards 200 41ms",
    "2026-03-02 08:41:17 WARN  [api] slow request GET /api/career/insights 2210ms",
    "2026-03-02 08:45:30 ERROR [db] connection timeout after 3000ms",
    "2026-03-02 08:50:00 INFO  [backup] nightly snapshot completed",
]
APP_LOG = lines(*APP_LOG_LINES)
ERROR_LINES = [l for l in APP_LOG_LINES if "ERROR" in l]
ERROR_COUNT = len(ERROR_LINES)
WARN_COUNT = sum(1 for l in APP_LOG_LINES if "WARN" in l)

SCORES = ["mina 82", "jun 95", "ari 67", "hyun 100", "doyun 74", "seo 88", "bin 59"]
VISITORS = ["10.0.3.7", "192.168.0.12", "10.0.3.7", "172.16.4.20", "10.0.3.7", "192.168.0.12",
            "203.0.113.9", "10.0.3.7", "172.16.4.20", "192.168.0.12", "10.0.3.7"]
UNIQUE_IPS = sorted(set(VISITORS))
TOP_IP = "10.0.3.7"
API_LOG = lines(
    "09:00:01 INFO  request id=1 200", "09:00:02 ERROR request id=2 upstream timeout",
    "09:00:03 INFO  request id=3 200", "09:00:04 ERROR request id=4 db refused",
    "09:00:05 WARN  request id=5 slow", "09:00:06 ERROR request id=6 db refused",
    "09:00:07 INFO  request id=7 200", "09:00:08 ERROR request id=8 auth expired",
)
API_ERRORS = API_LOG.count("ERROR")
DEPLOY_SH = lines("#!/bin/bash", "echo \"[deploy] 빌드 산출물 확인...\"", "echo \"[deploy] 설정 검증 완료\"",
                  "echo \"배포 준비 완료\"")
HEALTHCHECK_SH = lines("#!/bin/bash", "echo \"checking api... ok\"", "echo \"checking db... ok\"",
                       "echo \"HEALTHCHECK OK\"")


def _logs(env):
    d(env, "/var/log/playmate", owner="root")
    f(env, "/var/log/playmate/app.log", APP_LOG, owner="root")


def setup_01(env):
    _logs(env)
    d(env, "~/report")


def setup_02(env):
    for path in ("/srv/playmate/releases/2026-02-27", "/srv/playmate/releases/2026-03-01",
                 "/srv/playmate/archive/2026/01", "/srv/playmate/archive/2026/02/old"):
        d(env, path)
    f(env, "/srv/playmate/releases/2026-03-01/app.tar", "release\n")
    f(env, "/srv/playmate/archive/2026/01/db_backup_0131.sql", "-- backup 01-31\n")
    f(env, "/srv/playmate/archive/2026/02/old/db_backup_0301.sql", "-- PLAYMATE DB backup 2026-03-01\nCREATE TABLE members(...);\n")
    f(env, "/srv/playmate/archive/2026/02/notes.md", "2월 아카이브\n")
    d(env, "~/restore")


def setup_03(env):
    f(env, "~/deploy/deploy.sh", DEPLOY_SH)
    f(env, "~/deploy/secret.env", lines("DB_PASSWORD=virtual-not-real", "API_TOKEN=virtual-token"))
    f(env, "~/deploy/README.md", "배포 스크립트 사용법\n")


def setup_04(env):
    f(env, "~/data/scores.txt", lines(*SCORES))


def setup_05(env):
    d(env, "/var/log/playmate", owner="root")
    f(env, "/var/log/playmate/visitors.log", lines(*VISITORS), owner="root")
    d(env, "~/report")


def setup_06(env):
    _logs(env)
    d(env, "~/report")


def setup_07(env):
    d(env, "~/report")


def setup_08(env):
    f(env, "~/projects/playmate-api/app/main.py", "from fastapi import FastAPI\napp = FastAPI()\n")
    f(env, "~/projects/playmate-api/app/routers/linux_quest.py", "# router\n")
    f(env, "~/projects/playmate-api/requirements.txt", "fastapi\nuvicorn\n")
    f(env, "~/projects/playmate-api/README.md", "# playmate-api\n")
    d(env, "~/backup")


def setup_09(env):
    proc(env, 2048, "data-sync", "/usr/local/bin/data-sync --loop --batch=all", cpu=97.3, mem_kb=1835008,
         state="R", start="08:12")
    proc(env, 2110, "playmate-worker", "playmate-worker --queue default", cpu=1.2, mem_kb=98304, start="08:00")
    proc(env, 2150, "node", "node /srv/playmate-web/server.js", cpu=0.8, mem_kb=131072, start="08:00")


def setup_10(env):
    d(env, "/var/log/playmate", owner="root")
    f(env, "/var/log/playmate/api.log", API_LOG, owner="root")
    f(env, "/srv/playmate/scripts/healthcheck.sh", HEALTHCHECK_SH)
    f(env, "/srv/playmate/cache/session_01.tmp", "x\n")
    f(env, "/srv/playmate/cache/thumbs/img_77.tmp", "x\n")
    f(env, "/srv/playmate/cache/thumbs/img_77.jpg", "(이미지)\n")
    f(env, "/srv/playmate/cache/config.json", '{"ttl": 60}\n')
    d(env, "~/report")


STAGES = [
    Stage(
        id="normal-01", difficulty="NORMAL", order=1, title="오류 로그 찾기", setup=setup_01,
        sender=LEADER[0], sender_role=LEADER[1],
        story="오늘 아침 PLAYMATE 서비스에서 오류가 났다는 제보가 들어왔어요. /var/log/playmate/app.log 에서 ERROR 줄만 "
              "찾아서 확인하고, 그 결과를 ~/report/errors.log 파일로 저장해 공유해 주세요.",
        objectives=(
            Objective("grep", "app.log 에서 ERROR 가 포함된 줄을 검색한다",
                      (ran("grep", args_any=["ERROR"], output_contains="ERROR"),)),
            Objective("save", "ERROR 줄만 ~/report/errors.log 로 저장한다",
                      ({"type": "content_lines", "path": "~/report/errors.log", "lines": ERROR_LINES},)),
        ),
        hints=("grep 패턴 파일 은 패턴이 들어 있는 줄만 출력해요. 대소문자를 구분해요!",
               "명령 결과를 파일로 저장하려면 > 리다이렉션을 써요.",
               "grep ERROR /var/log/playmate/app.log > ~/report/errors.log"),
        commands=("grep", ">"),
        concept="grep은 로그 분석의 기본 도구입니다. -i(대소문자 무시), -n(줄 번호), -c(개수), -v(제외) 옵션을 자주 씁니다. "
                "> 는 출력을 파일에 저장합니다.",
        solution=("grep ERROR /var/log/playmate/app.log", "grep ERROR /var/log/playmate/app.log > ~/report/errors.log"),
        alternatives=(("cd /var/log/playmate", "grep -w ERROR app.log > ~/report/errors.log", "cat ~/report/errors.log"),),
        tags=("log",),
    ),
    Stage(
        id="normal-02", difficulty="NORMAL", order=2, title="사라진 파일 찾기", setup=setup_02,
        sender=OPS[0], sender_role=OPS[1],
        story="3월 1일자 DB 백업 파일(db_backup_0301.sql)이 /srv/playmate 어딘가로 잘못 옮겨졌어요. "
              "find 로 위치를 찾아서 ~/restore 폴더에 복사해 주세요.",
        objectives=(
            Objective("find", "find 로 db_backup_0301.sql 의 위치를 찾는다",
                      (ran("find", args_any=["-name", "-iname"], output_contains="db_backup_0301.sql", exit=None),)),
            Objective("copy", "찾은 백업 파일을 ~/restore 로 복사한다",
                      ({"type": "contains", "path": "~/restore/db_backup_0301.sql",
                        "values": ["PLAYMATE DB backup 2026-03-01"]},
                       {"type": "exists", "path": "/srv/playmate/archive/2026/02/old/db_backup_0301.sql"})),
        ),
        hints=("find 시작경로 -name 파일이름 으로 하위 디렉터리를 모두 뒤져요.",
               "패턴에 * 를 쓸 때는 따옴표로 감싸세요: find /srv -name \"db_backup_*\"",
               "find /srv/playmate -name db_backup_0301.sql → cp (찾은 경로) ~/restore/"),
        commands=("find", "cp"),
        concept="find는 경로·이름·종류(-type)·크기(-size) 조건으로 파일을 찾습니다. 와일드카드 패턴은 셸이 먼저 해석하지 않도록 "
                "따옴표로 감싸는 것이 안전합니다.",
        solution=("find /srv/playmate -name db_backup_0301.sql",
                  "cp /srv/playmate/archive/2026/02/old/db_backup_0301.sql ~/restore/"),
        alternatives=(('find / -type f -name "*0301.sql"',
                       "cp /srv/playmate/archive/2026/02/old/db_backup_0301.sql /home/player/restore/db_backup_0301.sql"),),
        tags=("log",),
    ),
    Stage(
        id="normal-03", difficulty="NORMAL", order=3, title="실행 권한 부여", setup=setup_03,
        sender=SENIOR[0], sender_role=SENIOR[1],
        story="~/deploy/deploy.sh 를 실행하면 Permission denied 가 나요. 실행 권한을 주고 실제로 실행해 보세요. "
              "그리고 비밀번호가 든 secret.env 는 나만 읽고 쓸 수 있게(600) 바꿔 주세요.",
        objectives=(
            Objective("chmod", "deploy.sh 에 실행 권한을 부여한다",
                      ({"type": "mode_bits", "path": "~/deploy/deploy.sh", "has": 0o100},)),
            Objective("run", "./deploy.sh 를 실행해 '배포 준비 완료' 를 확인한다",
                      (ran("./deploy.sh", output_contains="배포 준비 완료"),)),
            Objective("secret", "secret.env 권한을 600(rw-------)으로 바꾼다",
                      ({"type": "mode", "path": "~/deploy/secret.env", "mode": "600"},)),
        ),
        hints=("ls -l 로 권한(rwx)을 먼저 확인하세요. x 가 없으면 실행할 수 없어요.",
               "chmod +x 파일 또는 chmod 755 파일, 나만 읽기/쓰기는 chmod 600 파일 이에요.",
               "cd deploy → chmod +x deploy.sh → ./deploy.sh → chmod 600 secret.env"),
        commands=("chmod", "ls -l", "./script"),
        concept="권한은 소유자(u)/그룹(g)/기타(o) 각각 읽기(r=4)/쓰기(w=2)/실행(x=1)로 구성됩니다. 755=rwxr-xr-x, "
                "600=rw-------. 비밀 정보 파일은 다른 사용자가 읽지 못하게 해야 합니다.",
        solution=("cd deploy", "chmod +x deploy.sh", "./deploy.sh", "chmod 600 secret.env"),
        alternatives=(("chmod 755 ~/deploy/deploy.sh", "~/deploy/deploy.sh", "chmod u=rw,go= ~/deploy/secret.env"),),
        tags=("permission",),
    ),
    Stage(
        id="normal-04", difficulty="NORMAL", order=4, title="데이터 정렬", setup=setup_04,
        sender=LEADER[0], sender_role=LEADER[1],
        story="게임존 이벤트 점수 파일 ~/data/scores.txt 를 정리해야 해요. 이름순 정렬본은 sorted_names.txt, "
              "점수가 높은 순서의 랭킹은 ranking.txt 로 같은 폴더에 만들어 주세요.",
        objectives=(
            Objective("names", "이름(첫 번째 필드) 알파벳순으로 정렬해 sorted_names.txt 로 저장한다",
                      ({"type": "content_lines", "path": "~/data/sorted_names.txt", "lines": sorted(SCORES)},)),
            Objective("ranking", "점수(두 번째 필드) 내림차순으로 정렬해 ranking.txt 로 저장한다",
                      ({"type": "content_lines", "path": "~/data/ranking.txt",
                        "lines": sorted(SCORES, key=lambda s: -int(s.split()[1]))},)),
        ),
        hints=("sort 는 기본적으로 문자열 순서로 정렬해요.",
               "숫자 크기순은 -n, 역순은 -r, 특정 필드 기준은 -k 필드번호 예요. 옵션은 -k2 -nr 처럼 함께 써요.",
               "sort scores.txt > sorted_names.txt, sort -k2 -nr scores.txt > ranking.txt"),
        commands=("sort", "sort -n", "sort -r", "sort -k"),
        concept="문자열 정렬에서는 '100' 이 '59' 보다 앞에 옵니다. 숫자는 반드시 -n 으로 정렬하고, 필드가 여러 개면 -k 로 기준을 정합니다.",
        solution=("cd data", "sort scores.txt > sorted_names.txt", "sort -k2 -nr scores.txt > ranking.txt"),
        alternatives=(("sort ~/data/scores.txt > ~/data/sorted_names.txt", "sort -rn -k 2 ~/data/scores.txt > ~/data/ranking.txt"),),
        tags=("log",),
    ),
    Stage(
        id="normal-05", difficulty="NORMAL", order=5, title="중복 로그 제거", setup=setup_05,
        sender=OPS[0], sender_role=OPS[1],
        story="/var/log/playmate/visitors.log 에 접속 IP 가 중복되어 쌓여 있어요. 중복 없는 IP 목록을 ~/report/unique_ips.txt 로, "
              "가장 많이 접속한 IP 를 ~/report/top_ip.txt 에 적어 주세요.",
        objectives=(
            Objective("unique", "정렬된 중복 없는 IP 목록을 unique_ips.txt 로 저장한다",
                      ({"type": "content_lines", "path": "~/report/unique_ips.txt", "lines": UNIQUE_IPS},)),
            Objective("count", "uniq -c 로 IP 별 접속 횟수를 집계한다", (ran("uniq", flags_any=["c"], output_contains=TOP_IP),
                                                               )),
            Objective("top", "가장 많이 접속한 IP 를 top_ip.txt 에 기록한다",
                      ({"type": "contains", "path": "~/report/top_ip.txt", "values": [TOP_IP]},
                       {"type": "not_contains", "path": "~/report/top_ip.txt", "values": ["192.168.0.12", "172.16.4.20"]})),
        ),
        hints=("uniq 는 '연속된' 중복만 합쳐요. 그래서 먼저 sort 해야 해요.",
               "sort | uniq -c | sort -rn 은 빈도 분석의 단골 파이프라인이에요. head -1 로 1위만 뽑을 수 있어요.",
               "sort visitors.log | uniq > ~/report/unique_ips.txt → sort visitors.log | uniq -c | sort -rn | head -1 > ~/report/top_ip.txt"),
        commands=("sort", "uniq", "uniq -c", "|", "head"),
        concept="파이프(|)는 앞 명령의 출력을 뒤 명령의 입력으로 넘깁니다. sort | uniq -c | sort -rn 으로 가장 많이 등장한 값을 찾을 수 있습니다.",
        solution=("cd /var/log/playmate", "sort visitors.log | uniq > ~/report/unique_ips.txt",
                  "sort visitors.log | uniq -c | sort -rn | head -1 > ~/report/top_ip.txt"),
        alternatives=(("sort -u /var/log/playmate/visitors.log > ~/report/unique_ips.txt",
                       "sort /var/log/playmate/visitors.log | uniq -c | sort -rn",
                       "echo 10.0.3.7 > ~/report/top_ip.txt"),),
        tags=("log",),
    ),
    Stage(
        id="normal-06", difficulty="NORMAL", order=6, title="로그 집계", setup=setup_06,
        sender=LEADER[0], sender_role=LEADER[1],
        story="팀장님의 긴급 업무 요청! 현재 PLAYMATE 데이터베이스 연결 오류가 의심돼요. /var/log/playmate/app.log 에서 "
              "ERROR 발생 횟수와 WARN 발생 횟수를 세어 ~/report/error_count.txt, ~/report/warn_count.txt 에 숫자로 보고해 주세요.",
        objectives=(
            Objective("count", "ERROR 줄 수를 세어 확인한다",
                      ({"type": "any", "of": [ran("wc", flags_any=["l"], piped_with="grep"),
                                              ran("grep", flags_any=["c"], args_any=["ERROR"])]},)),
            Objective("error", "ERROR 횟수를 error_count.txt 에 기록한다",
                      ({"type": "number", "path": "~/report/error_count.txt", "value": ERROR_COUNT},
                       ran("grep", args_any=["ERROR"], exit=0))),
            Objective("warn", "WARN 횟수를 warn_count.txt 에 기록한다",
                      ({"type": "number", "path": "~/report/warn_count.txt", "value": WARN_COUNT},
                       ran("grep", args_any=["WARN"], exit=0))),
        ),
        hints=("grep 으로 줄을 고르고, wc -l 로 줄 수를 세요. 두 명령은 파이프(|)로 연결해요.",
               "grep -c 패턴 파일 도 일치한 줄 수를 바로 알려줘요.",
               "grep ERROR /var/log/playmate/app.log | wc -l > ~/report/error_count.txt (WARN 도 같은 방법)"),
        commands=("grep", "wc -l", "|", "grep -c"),
        concept="grep ERROR app.log | wc -l 처럼 작은 명령을 파이프로 이어 붙이는 것이 리눅스 철학입니다. 결과를 파일로 남기면 "
                "보고와 자동화에 재사용할 수 있습니다.",
        solution=("grep ERROR /var/log/playmate/app.log | wc -l > ~/report/error_count.txt",
                  "grep WARN /var/log/playmate/app.log | wc -l > ~/report/warn_count.txt"),
        alternatives=(("cd /var/log/playmate", "grep -c ERROR app.log > ~/report/error_count.txt",
                       "grep -c WARN app.log > ~/report/warn_count.txt"),),
        tags=("log",),
    ),
    Stage(
        id="normal-07", difficulty="NORMAL", order=7, title="보고서 작성", setup=setup_07,
        sender=LEADER[0], sender_role=LEADER[1],
        story="편집기가 없는 서버에서도 보고서는 쓸 수 있어야죠. ~/report/daily.txt 를 정확히 아래 3줄로 작성해 주세요.\n"
              "# Daily Report\nstatus: OK\nchecked-by: player\n첫 줄은 > 로, 나머지는 >> 로 덧붙여 주세요.",
        objectives=(
            Objective("create", "> 로 첫 줄을 작성해 파일을 만든다", ({"type": "line_used", "text": "> "},
                                                             {"type": "exists", "path": "~/report/daily.txt"})),
            Objective("append", ">> 로 줄을 덧붙인다", ({"type": "line_used", "text": ">>"},)),
            Objective("content", "daily.txt 가 정확히 3줄 보고서 형식이다",
                      ({"type": "content_lines", "path": "~/report/daily.txt",
                        "lines": ["# Daily Report", "status: OK", "checked-by: player"]},)),
        ),
        hints=("echo \"문자열\" > 파일 은 덮어쓰기, >> 는 끝에 추가예요.",
               "# 와 공백이 들어가므로 따옴표로 감싸세요. 잘못 썼다면 > 로 다시 처음부터 쓰면 돼요.",
               "echo \"# Daily Report\" > ~/report/daily.txt → echo \"status: OK\" >> ~/report/daily.txt → echo \"checked-by: player\" >> ~/report/daily.txt"),
        commands=("echo", ">", ">>"),
        concept="> 는 파일을 비우고 새로 쓰며, >> 는 기존 내용 뒤에 덧붙입니다. 실수로 > 를 쓰면 기존 내용이 사라지니 로그 파일에는 특히 주의하세요.",
        solution=('echo "# Daily Report" > ~/report/daily.txt', 'echo "status: OK" >> ~/report/daily.txt',
                  'echo "checked-by: player" >> ~/report/daily.txt'),
        alternatives=(("cd report", "echo '# Daily Report' > daily.txt", "echo 'status: OK' >> daily.txt",
                       "echo checked-by: $USER >> daily.txt"),),
        tags=("log",),
    ),
    Stage(
        id="normal-08", difficulty="NORMAL", order=8, title="프로젝트 백업", setup=setup_08,
        sender=SENIOR[0], sender_role=SENIOR[1],
        story="배포 전에 ~/projects/playmate-api 전체를 압축 백업해 주세요. 파일 이름은 ~/backup/playmate-api.tar.gz 이고, "
              "만든 뒤에는 아카이브 안에 app/main.py 가 잘 들어갔는지 목록으로 검증해 주세요.",
        objectives=(
            Objective("create", "playmate-api 디렉터리를 ~/backup/playmate-api.tar.gz 로 압축한다",
                      ({"type": "archive_has", "path": "~/backup/playmate-api.tar.gz",
                        "entries": ["playmate-api/app/main.py", "playmate-api/requirements.txt",
                                    "playmate-api/app/routers/linux_quest.py"]},)),
            Objective("verify", "tar -t 로 아카이브 내용을 확인한다",
                      (ran("tar", flags_any=["t"], output_contains="playmate-api/app/main.py"),)),
        ),
        hints=("tar -c(만들기) -z(gzip) -v(목록 표시) -f 파일이름 을 조합해요. -f 다음에는 바로 아카이브 이름이 와야 해요.",
               "아카이브에 들어갈 경로를 짧게 하려면 projects 폴더로 이동한 뒤 playmate-api 를 지정하세요.",
               "cd ~/projects → tar -czvf ~/backup/playmate-api.tar.gz playmate-api → tar -tzvf ~/backup/playmate-api.tar.gz"),
        commands=("tar -czvf", "tar -tzvf"),
        concept="tar는 여러 파일을 하나로 묶고(-c) -z 로 gzip 압축합니다. 백업 후 -t 로 내용을 검증하는 습관이 사고를 막습니다. "
                "(이 환경의 압축은 가상으로 처리됩니다)",
        solution=("cd ~/projects", "tar -czvf ~/backup/playmate-api.tar.gz playmate-api", "tar -tzvf ~/backup/playmate-api.tar.gz"),
        alternatives=(("cd projects", "tar czf ../backup/playmate-api.tar.gz playmate-api", "tar tf ~/backup/playmate-api.tar.gz"),),
        tags=("file",),
    ),
    Stage(
        id="normal-09", difficulty="NORMAL", order=9, title="실행 중인 프로세스 관리", setup=setup_09,
        sender=OPS[0], sender_role=OPS[1],
        story="서버 CPU 사용률이 100% 가까이 치솟았어요. 원인 프로세스를 찾아서 종료해 주세요. "
              "단, 정상 서비스인 playmate-worker 와 node 는 절대 종료하면 안 돼요.",
        objectives=(
            Objective("inspect", "ps 또는 top 으로 CPU 를 많이 쓰는 프로세스를 찾는다",
                      ({"type": "any", "of": [ran("ps", output_contains="data-sync"), ran("top", output_contains="data-sync")]},)),
            Objective("kill", "원인 프로세스 data-sync 를 종료한다", ({"type": "process_absent", "name": "data-sync"},)),
            Objective("keep", "정상 프로세스(playmate-worker, node)는 유지한다",
                      ({"type": "process_running", "name": "playmate-worker"},
                       {"type": "process_running", "name": "node"}, ran("kill"))),
        ),
        hints=("ps aux 는 모든 프로세스의 %CPU, %MEM 을 보여줘요. top 은 CPU 순으로 정렬해 줘요.",
               "kill PID 로 종료해요. PID 는 ps 결과 두 번째 열이에요.",
               "ps aux | grep data-sync 로 PID 를 확인하고 kill 2048"),
        commands=("ps aux", "top", "kill"),
        concept="프로세스는 PID로 식별합니다. kill은 기본으로 SIGTERM(15)을 보내 정상 종료를 요청합니다. "
                "종료 전에는 반드시 대상이 맞는지 확인하세요.",
        solution=("ps aux", "kill 2048"),
        alternatives=(("top", "kill -15 2048"), ("ps -ef | grep data-sync", "kill -9 2048")),
        tags=("process",),
    ),
    Stage(
        id="normal-10", difficulty="NORMAL", order=10, title="서버 관리 종합 실습", setup=setup_10,
        sender=OPS[0], sender_role=OPS[1],
        story="정기 점검 시간이에요.\n1) /srv/playmate/scripts/healthcheck.sh 에 실행 권한을 주고 실행해 결과를 확인\n"
              "2) /var/log/playmate/api.log 의 ERROR 개수를 ~/report/summary.txt 에 'errors=N' 형식으로 기록\n"
              "3) /srv/playmate/cache 아래 모든 .tmp 파일(하위 폴더 포함)을 찾아 삭제",
        objectives=(
            Objective("health", "healthcheck.sh 를 실행해 HEALTHCHECK OK 를 확인한다",
                      ({"type": "mode_bits", "path": "/srv/playmate/scripts/healthcheck.sh", "has": 0o100},
                       ran("./healthcheck.sh", output_contains="HEALTHCHECK OK"))),
            Objective("summary", "summary.txt 에 errors=N 을 기록한다",
                      ({"type": "contains", "path": "~/report/summary.txt", "values": [f"errors={API_ERRORS}"]},
                       ran("grep", args_any=["ERROR"]))),
            Objective("cache", "cache 아래의 .tmp 파일을 모두 삭제한다(다른 파일은 유지)",
                      ({"type": "none_match", "dir": "/srv/playmate/cache", "pattern": "*.tmp"},
                       {"type": "exists", "path": "/srv/playmate/cache/thumbs/img_77.jpg"},
                       {"type": "exists", "path": "/srv/playmate/cache/config.json"}, ran("find"))),
        ),
        hints=("각 작업을 하나씩: chmod/실행 → grep -c → find 로 찾기 → rm.",
               "echo 로 'errors=' 와 숫자를 함께 쓰거나, 숫자를 확인한 뒤 echo \"errors=4\" > 파일 처럼 기록하세요.",
               "chmod +x /srv/playmate/scripts/healthcheck.sh → /srv/playmate/scripts/healthcheck.sh → grep -c ERROR /var/log/playmate/api.log "
               "→ echo \"errors=4\" > ~/report/summary.txt → find /srv/playmate/cache -name \"*.tmp\" → rm (찾은 파일들)"),
        commands=("chmod", "grep -c", "echo >", "find", "rm"),
        concept="실무 점검은 여러 명령의 조합입니다. find 로 대상을 '먼저 확인'하고 지우는 순서를 지키세요. "
                "가상 환경에서는 find -exec/-delete 대신 결과를 보고 rm 으로 지웁니다.",
        solution=("chmod +x /srv/playmate/scripts/healthcheck.sh", "/srv/playmate/scripts/healthcheck.sh",
                  "grep -c ERROR /var/log/playmate/api.log", f'echo "errors={API_ERRORS}" > ~/report/summary.txt',
                  'find /srv/playmate/cache -name "*.tmp"',
                  "rm /srv/playmate/cache/session_01.tmp /srv/playmate/cache/thumbs/img_77.tmp"),
        alternatives=(("cd /srv/playmate/scripts", "chmod 755 healthcheck.sh", "./healthcheck.sh",
                       "grep ERROR /var/log/playmate/api.log | wc -l", f"echo errors={API_ERRORS} >> ~/report/summary.txt",
                       "cd /srv/playmate/cache", "find . -type f -name '*.tmp'", "rm session_01.tmp thumbs/img_77.tmp"),),
        tags=("permission", "log"),
    ),
]
