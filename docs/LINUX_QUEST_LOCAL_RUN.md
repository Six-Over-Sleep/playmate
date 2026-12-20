# LINUX QUEST 로컬 실행 가이드 (Windows PowerShell)

최신 develop(`3f72092`) 통합 후 기준입니다. 이전 문서의 18000 포트, `/gamezone/linux-quest` 주소는 더 이상 쓰지 않습니다.

## 0. 먼저 알아둘 점

- **포트는 고정입니다.** `.env`의 `DISCORD_REDIRECT_URI=http://localhost:8000/auth/discord/callback`과 맞아야 Discord 로그인이 됩니다. 백엔드는 **8000**, 프런트는 **5173**(Vite 설정 고정)으로 실행하고, 브라우저 주소는 **`http://localhost:5173`** 으로 통일합니다(`127.0.0.1:5173`로 접속하면 로그인 쿠키 도메인이 달라 로그인 상태가 유지되지 않을 수 있습니다).
- 백엔드는 프로젝트 루트 `.env`를 읽습니다(`backend/app/core/config.py`의 `load_dotenv(BASE_DIR / ".env")`). **이미 설정된 PowerShell 환경변수가 `.env`보다 우선**합니다(override 안 함). 아래 B 방식은 이 점을 이용해 `.env`를 고치지 않고 DB만 로컬로 바꿉니다.
- 현재 Worktree `.env`의 DB는 원격(클라우드) PostgreSQL입니다. 팀 공용 DB일 가능성이 높으므로 **081을 적용하거나 테스트 데이터를 넣지 마세요.**
- LINUX QUEST만 플레이할 때 **Redis, Judge0/채점 서비스, runner 서버는 필요 없습니다.** Docker는 B 방식(로컬 PostgreSQL)에서만 사용합니다.

| 목적 | 필요한 것 |
| --- | --- |
| A. 화면·플레이만 빠르게 확인(비공식 모드) | 기존 `.env` 그대로, 백엔드 + 프런트 |
| B. 공식 기록·XP·랭킹까지 확인 | Docker Desktop + 로컬 PostgreSQL(000–080 스키마 + 081), 백엔드 + 프런트 |
| 코딩 배틀 실제 매칭·채점까지 | 별도: Redis, 코딩 배틀 활성화 설정, `npm run runner:dev`(코딩 배틀 문서 참고). LINUX QUEST 검증에는 불필요 |

## 1. 환경 확인 (PowerShell)

```powershell
Set-Location C:\Users\Playdata\Desktop\playmate\playmate-linux-quest
```
```powershell
git branch --show-current; git log -1 --oneline; python --version; uv --version; node --version; npm --version
```
```powershell
docker info --format '{{.ServerVersion}}'
```
```powershell
Get-NetTCPConnection -State Listen -LocalPort 8000,5173 -ErrorAction SilentlyContinue | Select-Object LocalAddress,LocalPort,OwningProcess
```
8000이나 5173을 다른 프로세스가 쓰고 있으면 그 서버를 먼저 종료하세요(이미 실행 중인 PLAYMATE 서버라면 중복 실행하지 않습니다).

## 2-A. 기존 `.env` 그대로 실행 (비공식 모드)

PowerShell 창 1 — 백엔드:
```powershell
Set-Location C:\Users\Playdata\Desktop\playmate\playmate-linux-quest
uv sync
uv run --directory backend uvicorn app.main:app --reload --port 8000
```

PowerShell 창 2 — 프런트:
```powershell
Set-Location C:\Users\Playdata\Desktop\playmate\playmate-linux-quest\frontend
npm ci
npm run dev
```
`npm ci`는 처음 한 번만 필요합니다(develop에서 Monaco·Pyodide·dompurify 의존성이 추가되어 기존 `node_modules`로는 빌드가 실패할 수 있음).

해당 DB에 081이 적용되지 않았다면 LINUX QUEST는 "비공식(로컬 연습)" 모드로 30개 스테이지를 모두 플레이할 수 있고, 기록·XP·랭킹은 남지 않습니다.

## 2-B. 로컬 PostgreSQL로 공식 기록까지 실행

PowerShell 창 1 — 로컬 PostgreSQL(최초 1회 생성):
```powershell
Set-Location C:\Users\Playdata\Desktop\playmate\playmate-linux-quest
$env:LQ_LOCAL_DB_PASSWORD = '여기에-로컬-전용-비밀번호'
docker run -d --name playmate-lq-dev -e POSTGRES_USER=playmate_local -e POSTGRES_PASSWORD=$env:LQ_LOCAL_DB_PASSWORD -e POSTGRES_DB=postgres -p 127.0.0.1:55435:5432 postgres:18
docker exec playmate-lq-dev pg_isready -U playmate_local -d postgres
```
`pg_isready`가 `accepting connections`가 될 때까지 몇 초 기다린 뒤:
```powershell
docker cp C:\Users\Playdata\Desktop\playmate\_backup\linux-quest-20261220\playmate_000_080_schema.dump playmate-lq-dev:/tmp/base.dump
docker exec playmate-lq-dev createdb -U playmate_local playmate_lq_dev
docker exec playmate-lq-dev pg_restore -U playmate_local -d playmate_lq_dev --no-owner --no-privileges /tmp/base.dump
docker cp database\sql\081_linux_quest.sql playmate-lq-dev:/tmp/081.sql
docker exec playmate-lq-dev psql -U playmate_local -d playmate_lq_dev -v ON_ERROR_STOP=1 -f /tmp/081.sql
docker exec playmate-lq-dev psql -U playmate_local -d playmate_lq_dev -tAc "SELECT slug, status FROM games WHERE slug = 'linux-quest'"
```
마지막 줄이 `linux-quest|PUBLISHED`이면 준비 완료입니다.
- 덤프는 이 PC에서 develop의 000–080 마이그레이션을 적용해 만든 **스키마 + 기본 시드 데이터**입니다(회원·개인정보 없음, 기수 1개 포함). 저장소에는 포함되지 않습니다.
- 다음부터는 `docker start playmate-lq-dev`만 실행하면 됩니다. 중지: `docker stop playmate-lq-dev`. 완전히 지우기: `docker rm -f playmate-lq-dev`.

PowerShell 창 2 — 백엔드(이 창에서만 DB를 로컬로 바꿈, `.env` 수정 없음):
```powershell
Set-Location C:\Users\Playdata\Desktop\playmate\playmate-linux-quest
$env:DB_HOST = '127.0.0.1'
$env:DB_PORT = '55435'
$env:DB_NAME = 'playmate_lq_dev'
$env:DB_USER = 'playmate_local'
$env:DB_PASSWORD = '창 1에서 정한 로컬 전용 비밀번호'
$env:DB_SSLMODE = 'disable'
uv run --directory backend uvicorn app.main:app --reload --port 8000
```
`DB_SSLMODE=disable`은 `.env`의 `APP_ENV=development`일 때만 허용됩니다(운영 모드에서는 코드가 거부).

PowerShell 창 3 — 프런트: 2-A의 창 2와 같습니다(`npm run dev`).

로그인: `http://localhost:5173` → Discord 로그인 → 로컬 DB에는 회원이 없으므로 **회원가입 화면**이 나옵니다 → 닉네임·기수 선택 후 가입. 이 회원은 로컬 DB에만 생기며, 기수에 등록되므로 공식 기록·XP·랭킹을 남길 수 있습니다. 인증 우회 기능은 사용하지 않습니다.

## 3. 접속 주소

| 용도 | 주소 |
| --- | --- |
| PLAYMATE | http://localhost:5173 |
| 성장 > 게임 목록 | http://localhost:5173/growth/game |
| LINUX QUEST | http://localhost:5173/growth/game/linux |
| 백엔드 헬스체크 | http://localhost:8000/health |
| DB 연결 확인 | http://localhost:8000/health/db |
| 스키마 점검 | http://localhost:8000/health/schema |
| API 문서 | http://localhost:8000/docs (LINUX QUEST: `gamezone-linux-quest` 태그) |

게임 종료: 가상 데스크톱 Dock 맨 아래 "로비로 돌아가기" 또는 상단 바 오른쪽 메뉴의 "로비로 나가기" → LINUX QUEST 로비 → 공통 페이지의 "← 게임 목록". 브라우저 뒤로 가기도 플레이 → 로비 → 게임 목록 순서로 동작합니다.

## 4. 게임 직접 테스트

아래 명령은 **게임 화면의 가상 터미널**(`player@playmate:~$`)에 입력합니다. PowerShell에 입력하지 마세요.

로비에서 모드(스토리/자유 실습/타임어택) → 난이도 카드(EASY/NORMAL/HARD) → 스테이지를 고르면 가상 데스크톱이 열립니다.

| 스테이지 | 목표 | 가상 터미널 입력 |
| --- | --- | --- |
| EASY-01 서버 첫 접속 | 위치·사용자 확인 | `pwd` → `whoami` |
| EASY-04 나만의 작업 공간 | workspace/src, workspace/logs | `mkdir -p workspace/src workspace/logs` (또는 `mkdir workspace` → `mkdir workspace/src workspace/logs`) |
| EASY-06 팀장님의 업무 지시서 | 두 문서 읽기 | `cat documents/task.txt` → `cat documents/meeting.txt` |
| NORMAL-01 오류 로그 찾기 | ERROR 검색·저장 | `grep ERROR /var/log/playmate/app.log` → `grep ERROR /var/log/playmate/app.log > ~/report/errors.log` |
| NORMAL-06 로그 집계 | ERROR/WARN 개수 기록 | `grep ERROR /var/log/playmate/app.log \| wc -l > ~/report/error_count.txt` → `grep WARN /var/log/playmate/app.log \| wc -l > ~/report/warn_count.txt` |
| NORMAL-09 프로세스 관리 | data-sync만 종료 | `ps aux` → `kill 2048` |
| HARD-01 서비스 장애 원인 분석 | 원인 기록·재기동 | `systemctl status playmate-api` → `tail -n 5 /var/log/playmate/api.log` → `echo "cause: port 8080 already in use by legacy-api (pid 3100)" > ~/incident/cause.txt` → `kill 3100` → `systemctl start playmate-api` |
| HARD-08 GCC 빌드 [시뮬레이션] | calc 빌드·실행 | `cd ~/build/calc` → `gcc -Wall -c mathlib.c` → `gcc -Wall main.c mathlib.o -o calc` → `./calc` |
| HARD-10 FINAL BOSS | 종합 복구 | 미션 패널 목표 순서대로: `systemctl status playmate-api`, `journalctl -u playmate-api`, `df -h`, `ps aux \| grep log-flooder`, `kill -9 5150`, `rm /var/log/playmate/debug.log`, `cp /etc/playmate/api.conf.bak /etc/playmate/api.conf`, `systemctl restart playmate-api`, 보고서 3줄 `echo "..." > ~/incident/report.txt` / `>>` (debug.log, api.conf 언급) |

확인 포인트

- **easy-06 우회 차단**: EASY-06에서 `echo "배포 코드 ..."` 처럼 파일을 읽지 않고 같은 글자를 출력하면 완료되지 않아야 합니다. `cat documents/task.txt documents/meeting.txt`(한 번에 두 파일)는 인정됩니다.
- **오답 처리**: `mkdir` 대신 `touch workspace`(파일 생성) → 디렉터리 조건 미충족. 없는 명령 `pdw` → `command not found`와 해설.
- **파일 탐색기 동기화**: Dock의 Files를 열어 둔 채 `mkdir demo` → 폴더 표시, `rm -r demo` → 사라짐.
- **자유 실습**: `mkdir -p lab/logs && cd lab`, `echo "hello linux" > "my file.txt"`, `cat "my file.txt"`, `chmod 600 "my file.txt" && ls -l`, `ps aux`. 초기화는 미션 패널의 "실습 환경 초기화" 버튼입니다. `$(whoami)` 같은 명령 치환은 보안상 거부됩니다.
- **타임어택**: 난이도 선택 → 시작. 남은 시간은 서버 마감 기준이라 새로고침해도 줄어든 상태가 유지됩니다. 건너뛰기·조기 종료 후 결과와 랭킹을 확인합니다. XP는 없습니다.
- **새로고침 복원**: 스토리 진행 중 F5 → 같은 경기·같은 파일 상태로 복원(B 방식). 비공식 모드는 탭의 sessionStorage로 복원됩니다.
- **힌트·점수**: 힌트 1회 → 결과 ★2, 기본 점수 −10.
- **응답 속도**: Chrome 개발자 도구(F12) → Network → `commands` 요청의 Time.

## 5. 자동화 테스트 (PowerShell, 저장소 루트)

```powershell
uv run --with pytest==8.3.4 --with httpx==0.28.1 python -m pytest backend/tests/test_linux_quest_engine.py backend/tests/test_linux_quest_stages.py backend/tests/test_linux_quest_api.py backend/tests/test_linux_quest_safe_regex.py -q -p no:cacheprovider
```
```powershell
uv run python backend/tests/linux_quest_regression_check.py
```
실제 PostgreSQL 통합 테스트(**일회용 로컬 DB 전용**: 테스트가 081 롤백·재적용과 테스트 회원 생성을 수행하므로 2-B의 개발용 DB가 아닌 별도 DB를 쓰세요):
```powershell
docker exec playmate-lq-dev createdb -U playmate_local playmate_lq_itest
docker exec playmate-lq-dev pg_restore -U playmate_local -d playmate_lq_itest --no-owner --no-privileges /tmp/base.dump
$env:PLAYMATE_LOCAL_TEST_DB_URL = "postgresql://playmate_local:$($env:LQ_LOCAL_DB_PASSWORD)@127.0.0.1:55435/playmate_lq_itest"
uv run --with pytest==8.3.4 --with httpx==0.28.1 python -m pytest backend/tests/integration/test_postgres_linux_quest.py -q -p no:cacheprovider
```
백엔드 전체:
```powershell
uv run --with pytest==8.3.4 --with httpx==0.28.1 python -m pytest backend/tests -q -p no:cacheprovider
```
프런트:
```powershell
Set-Location frontend; node --test (Get-ChildItem -Recurse -Filter *.test.js src).FullName
```
```powershell
npm run build
```
