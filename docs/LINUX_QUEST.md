# LINUX QUEST — Master the Terminal.

PLAYMATE 성장 > 게임의 리눅스 터미널 실무 시뮬레이션 게임입니다(공통 게임 페이지 `/growth/game/linux`). 사용자는 브라우저 안의 Ubuntu GNOME 스타일 가상 데스크톱에서 명령어를 직접 입력하고, **서버의 가상 셸 엔진**이 가상 파일 시스템·프로세스·서비스 상태를 실제로 변경합니다. 미션은 명령어 문자열이 아니라 **실행 후 상태**로 채점합니다.

> 모든 명령은 Python으로 구현한 가상 객체 위에서만 동작합니다. 실제 Bash/Shell, subprocess, os.system, eval/exec, 실제 파일 시스템·프로세스·환경변수에 접근하는 코드는 없습니다(테스트로 정적 검사).

스크린샷
- 최신 develop 통합 후 실제 백엔드·PostgreSQL 실행 화면(2026-12-20): [`docs/linux-quest/integration-20261220/`](linux-quest/integration-20261220/)

| 파일 | 화면 |
| --- | --- |
| 01-growth.jpg | 성장 페이지(학습 탭) |
| 02-game-list.jpg | 게임 목록 6종 |
| 03-linux-entry.jpg | 공통 게임 페이지 안 LINUX QUEST 진입 |
| 04-difficulty-stages.jpg | 난이도 카드·스테이지(진행 기록 반영) |
| 06-terminal-easy04.jpg | 터미널 명령 실행(EASY-04, 부분 달성 1/2) |
| 07-files-sync.jpg | 터미널 ↔ 파일 탐색기 동기화 |
| 09-normal-06.jpg | NORMAL-06 파이프·리다이렉션 |
| 10-hard-08-gcc.jpg | HARD-08 GCC 빌드 [시뮬레이션] |
| 11-mission-clear.jpg | MISSION CLEAR(+XP, 업적) |
| 12-free-practice.jpg | 자유 실습(비공식, 보안 차단 문법 안내) |
| 13-time-attack.jpg | 타임어택(서버 기준 남은 시간) |
| 14-mobile.jpg | 모바일 터미널 중심 레이아웃 |
| 15-coding-battle-entry.jpg | 기존 실시간 코딩 배틀 진입(회귀 확인) |

- 이전 단계(develop 통합 전, 메모리 저장소 하네스) 화면: [`docs/linux-quest/`](linux-quest/) — 구 `/gamezone` 경로 기준이므로 참고용입니다.

| 파일(이전 단계) | 화면 |
| --- | --- |
| 00-gamezone.jpg | 게임존 목록 |
| 01-lobby.jpg | LINUX QUEST 메인(히어로·모드·난이도 카드·스테이지) |
| 02-desktop-terminal.jpg | 가상 데스크톱 + 터미널 + 미션 패널 |
| 03-mission-clear.jpg | MISSION CLEAR 결과 화면 |
| 04-hard-system-monitor.jpg | HARD-04 시스템 모니터(가상 프로세스 상태 공유) |
| 05-files-sync.jpg | 터미널 ↔ 파일 탐색기 동기화 |
| 06-hard-clear.jpg | HARD 클리어 결과(+XP, 업적, 명령 해설) |
| 07-time-attack.jpg | 타임어택(서버 기준 남은 시간, 건너뛰기, 조기 종료) |
| 08-mobile-terminal.jpg | 모바일 터미널 중심 레이아웃 |

---

## 1. 기획 및 기능

- 흐름: 홈 → 성장(`/growth`) → 게임 탭(`/growth/game`) → 리눅스 게임 `게임하기` → LINUX QUEST 메인(`/growth/game/linux`) → 모드 → 난이도 → 스테이지 → 플레이(`/growth/game/linux?play=1`) → 결과·해설 → 다음 스테이지
- 공통 게임 페이지(PR #266)의 자동 연결 구조를 그대로 사용합니다. `frontend/src/components/game/linux/index.jsx`가 기본 export 하고 `GamePlayPage`가 `import.meta.glob('./*/index.jsx')` + `lazy`로 불러옵니다. 별도 라우터·메뉴·게임 목록 수정은 없습니다.
- 로비/플레이 구분은 `?play=1` 쿼리만 사용합니다. `growthNavigation.getGrowthView`는 경로만 보므로 공통 파일을 바꾸지 않고 새로고침 복원과 브라우저 뒤로 가기(플레이 → 로비 → 게임 목록)가 동작합니다.
- 모드
  - **스토리**: EASY(Junior Developer) / NORMAL(System Engineer) / HARD(DevOps Master) 각 10개, 총 30개. 이전 난이도 클리어를 강제하지 않음. 시간 감점 없음.
  - **자유 실습**: 미션·시간 제한 없음, 점수·XP·랭킹 없음. 실습 환경 초기화(`reset`) 지원.
  - **타임어택**: 난이도별 고정 5개 미션 세트(모든 참가자 동일 순서). EASY 6분 / NORMAL 9분 / HARD 13분. 서버 시각으로 마감 판정. 건너뛰기, 조기 종료, 난이도별 랭킹(완료 수 → 점수 → 소요 시간), 개인 최고 기록. 스토리와 별도 기록.
- 스토리텔링: 팀장·선임 개발자·운영팀·모니터링 알림이 업무를 요청하는 형식. HARD-10 FINAL BOSS는 장애 알림 → 로그 조사 → 원인 분석 → 설정 복구 → 서비스 재기동까지 이어지는 종합 시나리오.
- 1차 구현은 1인 플레이. 실시간 멀티플레이·기수 대항전은 `game_matches`/`game_match_players` 구조 위에서 확장 가능(미구현).

### 스테이지 목록

| ID | 제목 | 주요 명령 |
| --- | --- | --- |
| easy-01 | 서버 첫 접속 | pwd, whoami |
| easy-02 | 파일 목록 확인 | ls, ls -a, ls -l |
| easy-03 | 프로젝트 폴더 이동 | cd, cd .., cd ~ |
| easy-04 | 나만의 작업 공간 | mkdir, mkdir -p |
| easy-05 | 첫 번째 개발 파일 | touch |
| easy-06 | 팀장님의 업무 지시서 | cat, cat -n |
| easy-07 | 파일 백업하기 | cp, cp -r |
| easy-08 | 파일 이름 정리하기 | mv, 와일드카드 |
| easy-09 | 임시 파일 삭제하기 | rm, rmdir |
| easy-10 | 신입 개발자 종합 실습 | mkdir -p, echo >, touch, cp, mv |
| normal-01 | 오류 로그 찾기 | grep, > |
| normal-02 | 사라진 파일 찾기 | find, cp |
| normal-03 | 실행 권한 부여 | chmod, ls -l, ./script |
| normal-04 | 데이터 정렬 | sort -n/-r/-k |
| normal-05 | 중복 로그 제거 | sort, uniq -c, head |
| normal-06 | 로그 집계 | grep, \|, wc -l |
| normal-07 | 보고서 작성 | echo, >, >> |
| normal-08 | 프로젝트 백업 | tar -czvf / -tzvf |
| normal-09 | 실행 중인 프로세스 관리 | ps aux, top, kill |
| normal-10 | 서버 관리 종합 실습 | chmod, grep -c, find, rm |
| hard-01 | 서비스 장애 원인 분석 | systemctl status, journalctl, ps, kill, systemctl start |
| hard-02 | 복합 파이프라인 로그 분석 | grep -oE, sort, uniq -c, sort -rn, head |
| hard-03 | 디스크 용량 부족 | df -h, du -sh, sort -h, find -size, rm, systemctl restart |
| hard-04 | 비정상 프로세스 종료 | top, ps aux, kill, kill -9, rm |
| hard-05 | 서비스 설정 파일 복구 | systemctl status, mv, cp, systemctl restart |
| hard-06 | 백업으로 데이터 복원 | tar -t/-x, -C, systemctl restart |
| hard-07 | 배포 환경 권한 점검 | ls -lR, find -perm, chmod 755/600 |
| hard-08 | GCC 빌드 **[시뮬레이션]** | gcc -c, gcc -o, ./calc |
| hard-09 | Makefile 다중 빌드 **[시뮬레이션]** | make, make clean |
| hard-10 | FINAL BOSS — 서비스 장애 복구 | 종합 |

---

## 2. 시스템 아키텍처

```
[브라우저] React (frontend/src/components/game/linux, 공통 GamePlayPage가 lazy 로드)
  Desktop(GNOME 셸) ─ Terminal(렌더러) ─ Files / Monitor / Manual / Settings / Mission
        │  명령 문자열만 전송 (request_id UUID)
        ▼
[FastAPI] /api/gamezone/linux-quest  (routers/linux_quest.py)
  linux_quest_service ── RateLimiter · SessionCache(LRU) · 타임어택 마감 판정
        │ 초기 상태 + 입력 로그를 재실행해 상태 확정
        ▼
  app/linux_quest (순수 Python 가상 엔진, I/O 없음)
    parser      Command Parser (토큰/따옴표/파이프/리다이렉션/&& || ;, 금지 문법 거부)
    commands/*  Command Registry (@command 데코레이터, 옵션 허용 목록, man 데이터)
    vfs         Virtual File System (경로 정규화, 권한, 소유자, 크기·개수 제한)
    system      Process Simulator · Service Simulator (ps/top/kill/systemctl/df/free 공유 상태)
    shell       Shell Executor (파이프라인·리다이렉션·글롭·exit code·history·스크립트 실행)
    environment 스테이지 초기 환경 + 클라이언트용 스냅샷(파일 트리·프로세스·서비스)
    validator   Mission Validator (상태 기반 조건 평가)
    session     Game State Manager (입력 로그 재실행, 모드별 진행)
    scoring     Score Calculator (점수·별·타임어택 보너스)
    explain     오류 유형 → 한국어 해설 (외부 LLM 미사용)
    stages/*    스테이지 정의 데이터(UI와 분리)
        │
        ▼
  linux_quest_repository / linux_quest_xp_service ── PostgreSQL (GameZone 테이블 재사용)
```

- **Terminal Renderer**는 프런트엔드의 자체 React 컴포넌트입니다. xterm.js를 검토했으나 (1) 입력·실행은 서버 왕복이 필요해 xterm의 로컬 라인 편집 이점이 적고, (2) 한글 IME 조합·모바일 가상 키보드·접근성(스크린리더, 텍스트 선택/복사) 처리가 DOM 기반이 단순하며, (3) 의존성 추가 없이 ANSI SGR 색상만 안전하게 파싱하면 충분해 **신규 npm 의존성 없이** 구현했습니다.
- 출력은 ANSI 파서(`ansi.js`)가 텍스트 span으로만 렌더링합니다. `dangerouslySetInnerHTML`은 사용하지 않습니다.
- 프런트 파일 구성(`frontend/src/components/game/linux/`): `index.jsx`(진입점·세션 만료 안내), `LinuxQuestApp.jsx`(로비/플레이 상태·복원), `Lobby.jsx`, `Desktop.jsx`, `Window.jsx`, `Terminal.jsx`, `Apps.jsx`(Files·Monitor·Manual·Settings), `MissionPanel.jsx`, `ResultScreen.jsx`, `icons.jsx`, `driver.js`(공식/비공식 드라이버), `linuxQuestApi.js`, `ansi.js`, `completion.js`, `ids.js`, `linux-quest.css`, `linuxQuest.test.js`. 이전 경로(`components/linuxQuest`, `pages/gamezone`)는 남기지 않았습니다.
- Monaco·Pyodide·Redis·WebSocket 등 코딩 배틀 기술은 사용하지 않습니다. 프로덕션 빌드에서 LINUX QUEST는 별도 chunk(`linux-*.js` 66.97 kB, gzip 21.43 kB / `linux-*.css` 32.74 kB)이며, 진입 시 코딩 배틀·에디터 chunk를 불러오지 않습니다.

---

## 3. 화면 구성

- **메인**: LINUX QUEST 로고, 슬로건, SYSTEM ONLINE, 타이핑 애니메이션 터미널 그래픽, 게임 시작·이어하기, 모드 탭, 난이도 카드(진행률·클리어 수·최고 점수·예상 난이도·주요 명령), 스테이지 그리드(별·최고 점수), 업적, 타임어택 패널·랭킹.
- **가상 데스크톱**: GNOME 상단 바(Activities, 현재 앱, 시계, OFFICIAL/비공식·모드 배지, 타임어택 남은 시간, 가상 네트워크·SIM 표시), 좌측 Dock(Terminal·Files·Mission·Manual·System Monitor·Settings·게임존으로), Activities 오버레이.
- **창**: 드래그 이동, 크기 조절, 최소화·최대화·닫기, 클릭 시 앞으로.
- **터미널**: `player@playmate:~$` 프롬프트, 깜빡이는 블록 커서, ANSI 색상, 자동 하단 스크롤, Enter 실행, ↑/↓ 이력, Tab 명령·경로 자동완성, Ctrl+C(입력 취소 `^C`), Ctrl+L(화면 정리), Ctrl+U, 다중 줄 붙여넣기 순차 실행, 텍스트 선택·복사.
- **Files**: 경로 표시, 홈·documents·projects·workspace·/var/log·루트 바로가기, 상위 이동, 아이콘, 이름·크기·수정 시간·권한, 텍스트 미리보기, 숨김 파일 토글. **읽기 전용**(클릭으로 미션 해결 불가). 터미널 실행 후 서버 스냅샷으로 동기화.
- **System Monitor**: 가상 CPU·메모리·디스크, 서비스 상태, PID/USER/이름/상태/CPU%/MEM. 미션 데이터 기반이며 ps/top/kill/df/free와 동일 상태. "가상 시스템 상태" 안내 표시.
- **Mission 패널**: 스테이지·제목·발신자·스토리·완료 조건 체크리스트·진행률·기본 점수·획득 가능 XP·힌트(−10점)·학습 명령·재시작·(타임어택) 건너뛰기/조기 종료·결과 보기. 접기/펼치기.
- **결과 화면**: MISSION CLEAR, 점수·별·명령어 수·힌트·소요 시간, 확정 XP 또는 미지급 사유, 새 업적, 새로 사용한 명령, 개념 해설, 입력 명령별 결과·exit code·오류 해설, 추천 해결 방법, 다시 도전·다음 스테이지·목록.
- **반응형**: 900px 이하에서 터미널 중심 + 하단 탭(터미널·파일·미션·매뉴얼·모니터). `prefers-reduced-motion` 대응. 게임 진입 시 `body.lq-body-lock`으로 사이트 레이아웃을 가리고 이탈 시 제거.
- **공통 레이아웃과의 격리**: 로비는 공통 `GamePlayPage`의 `.pq-panel` 안에 그대로 표시됩니다. 전체 화면 가상 데스크톱(결과 화면 포함)은 `createPortal`로 `document.body`에 렌더링해 공통 `.pq-panel button` 스타일·쌓임 맥락이 게임 창에 섞이지 않게 했습니다. 로비 버튼 규칙은 `.lq-root` 접두 선택자를 함께 두어 공통 버튼 규칙보다 우선합니다. 모든 선택자는 `lq-` 접두사입니다.

---

## 4. 지원 명령어

`help`, `man <명령>`, Manual 앱에서 전체 사용법을 볼 수 있습니다.

| 분류 | 명령 |
| --- | --- |
| 탐색 | pwd, whoami, ls, cd, find |
| 파일 | mkdir, rmdir, touch, cp, mv, rm |
| 텍스트 | cat, echo, head, tail, grep, wc, sort, uniq |
| 권한 | chmod (8진수·기호 모드) |
| 시스템 | ps, top, kill, df, du, free, systemctl, journalctl, uname, hostname, date, env, export |
| 압축 | tar (-c/-x/-t, -z, -v, -f, -C) |
| 빌드(시뮬레이션) | gcc, make |
| 기타 | help, man, history, clear, true, false, `./script` 실행 |

셸 기능: 절대/상대 경로, `.`/`..`/`~`, 작은·큰따옴표와 백슬래시 이스케이프(공백 포함 파일명), `|`, `>`, `>>`, `<`, `2>`, `2>>`, `2>&1`, `&>`, `&&`, `||`, `;`, `#` 주석, `*`/`?`/`[...]` 글롭, 숨김 파일, 권한 검사, exit code(`$?`), 변수 `$VAR`.
지원하지 않는 옵션은 `invalid option` 오류와 지원 옵션 안내를 반환합니다. 명령 치환 `$(...)`·백틱, 서브셸 `( )`, here-document `<<`, 프로세스 치환, `|&`, 백그라운드 `&`는 파싱 단계에서 거부합니다. `sudo`/`su`, 편집기(vim·nano), 패키지 관리자(apt·pip·npm), 네트워크 도구(curl·ssh·git), 인터프리터(python·node·eval·source·xargs)는 실행하지 않고 이유를 안내합니다.

gcc/make는 **실제 컴파일러를 실행하지 않습니다.** 교육용 소스·Makefile을 분석하는 제한적 빌드 엔진이며 화면·스테이지 제목·해설에 [시뮬레이션]을 표시합니다.

## 5. 가상 파일 시스템

- `/home/player`(documents, downloads, projects, workspace, README.txt 등), `/var/log/playmate`, `/etc/playmate`, `/tmp`, `/opt`, `/srv` 등을 스테이지별 `setup`이 구성합니다.
- 노드: 종류, 이름, 내용, 권한(mode), 소유자/그룹, 수정 시각(가상 시계), 크기.
- 제한: 노드 3,000개, 파일 64KB, 전체 2MB, 이름 255자, 깊이 32, 입력 1,000자, 출력 64KB, 파이프라인 8단계, 명령 목록 10개, 글롭 결과 300개, 세션 입력 로그 400개.
- 경로는 항상 정규화되어 가상 루트 밖으로 나갈 수 없습니다(`../../..` 는 `/`에서 멈춤).
- 세션(경기)마다 초기 상태에서 새로 만들어지므로 사용자·세션 간 상태가 공유되지 않습니다.

## 6. 스테이지 정의 및 검증

스테이지는 `backend/app/linux_quest/stages/{easy,normal,hard}.py`의 데이터(`Stage`, `Objective`)로 정의합니다. 조건 유형(validator):

- 파일/디렉터리 존재·부재, 경로 위치, 내용 일치·포함·줄 집합 일치, 권한(mode), 소유자
- 명령 실행 기록 + 출력 포함(`ran`: 실제로 필요한 학습 행동을 했는지)
- 프로세스 생존/종료, 서비스 active/failed, 아카이브 내용, 빌드 산출물 존재·실행 결과

모든 조건을 동시에 만족해야 클리어합니다. 예: `mkdir workspace`, `mkdir ./workspace`, `mkdir /home/player/workspace`, `mkdir -p workspace`는 모두 같은 상태가 되므로 동일하게 인정됩니다. 공개 API는 목표 문구만 내려주고 조건·정답(solution)은 노출하지 않습니다(마지막 힌트는 사용자가 요청할 때만 공개).

## 7. API 명세 (`/api/gamezone/linux-quest`)

모든 엔드포인트는 기존 세션 인증(`get_current_member_id`)이 필요합니다. 오류 응답: `{"detail": "...", "code": "..."}`.

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| GET | /catalog | 난이도·스테이지 공개 정보, 매뉴얼, 타임어택 설정 |
| GET | /stages/{stage_id} | 스테이지 공개 상세 |
| GET | /progress | 내 진행 현황·최고 기록·업적·XP 정책·공식 플레이 가능 여부·진행 중 경기 |
| GET | /rankings?difficulty= | 타임어택 난이도별 랭킹 상위 50 + 내 순위 (서버 확정 기록만) |
| POST | /runs | 공식 경기 시작 `{mode: STORY\|TIME_ATTACK, difficulty, stage_id?}` → 201 |
| GET | /runs/{id} | 경기 상태 복원(새로고침) |
| POST | /runs/{id}/commands | 명령 실행 `{command, request_id}` |
| POST | /runs/{id}/hints | 힌트 요청 `{request_id}` |
| POST | /runs/{id}/reset | 미션 재시작 |
| POST | /runs/{id}/skip | 타임어택 건너뛰기 |
| POST | /runs/{id}/finish | 타임어택 조기 종료·확정 |
| GET | /runs/{id}/result | 확정 결과 |
| POST | /practice/execute | 비공식/자유 실습: 입력 로그를 서버가 재실행(상태 비저장, 기록 없음) |

주요 오류 코드: `OFFICIAL_UNAVAILABLE`(503, DB 마이그레이션 미적용 등), `NO_COHORT`(409, 기수 미등록 회원), `RUN_NOT_FOUND`(404, 타인 경기 포함), `RUN_FINISHED`/`ACTION_REJECTED`(409), `TIME_UP`, `RATE_LIMITED`(429), 검증 실패 422.

## 8. 데이터베이스 변경 (`database/sql/081_linux_quest.sql`)

최신 develop에 `079_anonymous_message_dm_notifications.sql`, `080_coding_battle_expand.sql`이 추가되어 LINUX QUEST 마이그레이션 번호를 **081**로 옮겼습니다(롤백: `081_linux_quest_rollback.sql`). 이전 079 파일은 커밋·푸시된 적이 없고, 이전 작업의 로컬 일회용 DB(`playmate-lq-local`)에만 적용됐습니다. 기존 마이그레이션 파일은 수정하지 않았습니다. 선행 조건: 000–080 적용.

재사용(신규 테이블 없음): `games`(slug `linux-quest` 1행, GENERAL/MINI, SOLO), `game_matches`(공식 플레이 1회, SOLO·max_players 1), `game_match_players`(점수·소요 시간·확정 시각·is_valid, 기수 스냅샷), `game_attempts`(명령/힌트/재시작 입력 로그, `UNIQUE(member_id, request_id)` 중복 방지), `member_xp_history`/`member_levels`/`xp_award_policies`/`xp_limit_policies`, `achievement_definitions`/`member_achievements`.
- 080의 코딩 배틀 전용 컬럼(`question_id`, `winner_member_id`, `finish_reason`, `rules_snapshot`, `judge_status`, `accepted_seq`)은 사용하지 않고 NULL로 둡니다. 080 트리거·부분 인덱스는 `slug='code-challenge'`·`DUEL`만 대상으로 하므로 LINUX QUEST 행에 영향이 없습니다(PostgreSQL 통합 테스트로 확인).
- 080의 "GameZone 테이블 7개" 불변식을 깨지 않도록 신규 테이블은 `game_` 접두사를 쓰지 않습니다.

신규 테이블 1개: `linux_quest_runs`(match_id PK·FK → game_matches, member_id, play_mode, difficulty, stage_id, run_status, deadline_at, cleared_count, score, hints_used, command_count, duration_ms, xp_awarded, result JSONB ≤ 64KB, created_at, finished_at)
- 필요한 이유: 모드·난이도·스테이지·클리어 수·힌트·명령 수·결과 스냅샷·"회원당 진행 중 경기 1개" 제약은 공통 테이블에 대응 컬럼이 없습니다. 코딩 배틀 전용 컬럼에 의미를 덧씌우거나 공통 테이블을 ALTER 하는 것보다 게임 전용 1:1 확장 테이블이 다른 게임에 영향이 없습니다.
- 이전 079에 있던 `linux_quest_stage_records`는 **삭제**했습니다. 스테이지별 최고 점수·별·최소 명령 수·클리어 횟수·최초 클리어 시각·XP 지급 여부는 모두 `linux_quest_runs`의 CLEARED 스토리 기록에서 집계할 수 있어 중복 저장이 불필요했습니다. 대신 집계용 부분 인덱스 `idx_linux_quest_runs_member_stage_cleared`를 추가했습니다. 이전 079가 적용된 로컬 DB에 이 테이블이 남아 있으면 081은 NOTICE만 내고 건드리지 않습니다(롤백 스크립트가 함께 정리).

신규 정책 행: `LINUX_QUEST_EASY/NORMAL/HARD` = 10/20/30 XP, `LINUX_QUEST_DAILY_XP` = 150, 업적 9종(`LQ_FIRST_COMMAND` 등).

> **적용 상태**: 팀 공용·운영 DB에는 적용하지 않았습니다. 격리된 로컬 PostgreSQL 18(Docker, 127.0.0.1:55433)에 000–080을 적용한 사본에서 최초 적용 → 재실행 → 롤백 → 재적용 → 수동 재공개까지 `backend/tests/integration/test_postgres_linux_quest.py`로 검증했습니다. 미적용 DB에서는 공식 API가 `OFFICIAL_UNAVAILABLE`을 반환하고 프런트는 비공식 모드를 안내합니다.

### 공통 개인 전적 연동 준비
- 게임 구분: `games.slug = 'linux-quest'`(코딩 배틀은 `code-challenge`). 경기·참가자 행은 `game_matches`/`game_match_players` 공통 구조에 있어 공통 전적 화면이 slug로 함께 조회할 수 있습니다.
- 지표: 플레이 수(`game_matches` FINISHED), 점수·소요 시간(`game_match_players.score/duration_ms`), 스테이지 성공·힌트·명령 수(`linux_quest_runs`). LINUX QUEST는 승패가 없는 1인 미션형이므로 코딩 배틀의 승패 지표와 같은 축으로 합치지 않는 것을 권장합니다(`winner_member_id`는 NULL).
- 공통 전적 기능 자체는 develop에 아직 없으므로 새로 만들지 않았습니다.

## 9. 점수·XP·랭킹

- 점수: EASY 100 / NORMAL 200 / HARD 300, 힌트 1회당 −10, 최저 0. 학습 모드는 시간·오타 감점 없음. 자유 실습은 점수 없음.
- 별: 힌트 0회 ★3, 1회 ★2, 2회 이상 ★1.
- 타임어택: 미션 점수 합 + 남은 시간 보너스. 비교 순서 완료 수 → 점수 → 소요 시간. XP 없음.
- XP: 기존 PLAYMATE XP 원장(`member_xp_history`)과 `calculate_level`을 그대로 사용. **스토리 스테이지 최초 클리어 1회만** 지급, `event_key = LINUX_QUEST:STAGE:{stage_id}` UNIQUE로 중복 차단, `member_levels` 행 잠금(FOR UPDATE) 트랜잭션, 일일 상한 150. 정책 행이 없으면 XP는 `UNAVAILABLE`로 표시하고 기록은 저장.
- 공식 기록은 **기수 등록 회원**만 남길 수 있습니다(기존 GameZone의 기수 스냅샷 규칙). 그 외 회원은 비공식 연습으로 동일하게 플레이할 수 있으며 결과 화면에 "비공식 — 기록·랭킹·XP 미반영"으로 표시됩니다.
- 업적: First Command, Hello Linux, File Master, Permission Master, Log Detective, Process Manager, Linux Engineer(NORMAL 전체), DevOps Master(HARD 전체), Terminal Legend(30개 전체).

## 10. 보안 설계

- 실행: 사용자 입력은 Python 가상 엔진에서만 해석. `subprocess`/`os.system`/`eval`/`exec`/`open`/`pathlib` 파일 접근/`os.environ`을 엔진 패키지에서 사용하지 않음(AST 정적 검사 테스트).
- 허용 목록: 등록된 명령만 실행, 명령별 옵션 허용 목록. 금지 셸 문법 거부.
- 크기 제한: 입력 1,000자(스키마·엔진), 출력 64KB, VFS 노드·파일·전체 크기, 세션 입력 로그 400개, 실습 로그 300개.
- 채점: 클라이언트는 명령 문자열만 보냄. 성공 여부·점수·시간은 서버가 초기 상태부터 재실행해 확정. 요청 스키마는 `extra="forbid"`라 점수/성공 필드를 보내도 422.
- 세션: 경기 소유자 검증(타인 경기는 404), 경기별 독립 VFS.
- 중복: `request_id` UUID로 재전송 중복 제거, XP event_key UNIQUE.
- 타이머: 타임어택 마감은 서버 `deadline_at` 기준. 클라이언트 시계는 표시용.
- 동시성: 같은 회원의 경기 시작은 트랜잭션 범위 `pg_advisory_xact_lock`으로 직렬화합니다(동시 시작 시 `uq_linux_quest_runs_one_running` 위반 → 500이 나던 문제를 실제 PostgreSQL에서 재현 후 수정).
- 정규식(ReDoS): `grep` 패턴은 Python `re`(백트래킹)를 쓰지 않고 `safe_regex.py`의 선형 시간 엔진(Thompson NFA + Pike VM, leftmost-longest)으로 실행합니다. 상태 수 4,000·반복 횟수 255·그룹 깊이 32·패턴 120자 제한과 명령 1회당 작업 예산(400,000 전이)을 둡니다. 수정 전에는 `(a|a)*$` 등이 64KB 파일에서 10분 넘게 CPU를 점유했고, 수정 후 최악의 경우도 약 1초 안에 결과 또는 "성능 보호" 오류를 반환합니다. Python `re`와 무작위 32,000건 비교에서 일치 여부·시작 위치가 모두 같았습니다.
- Rate limit: 명령 90회/60초, 경기 시작 20회/10분, 실습 120회/60초(프로세스 메모리 기준).
- XSS: 출력은 텍스트 노드로만 렌더링, HTML 해석 없음.
- 비공개: 스테이지 조건·solution 미노출. 인프라: 신규 AWS 리소스·컨테이너·외부 유료 API 없음.

## 11. 로컬 실행 (Windows PowerShell)

창별 전체 명령과 Discord 로그인·DB 준비 방법은 [`LINUX_QUEST_LOCAL_RUN.md`](LINUX_QUEST_LOCAL_RUN.md)를 따르세요. 요약:

- 백엔드는 반드시 **8000** 포트(`DISCORD_REDIRECT_URI=http://localhost:8000/auth/discord/callback`과 일치), 브라우저는 **`http://localhost:5173`**(127.0.0.1 아님)으로 접속합니다.
- 게임 주소: `http://localhost:5173/growth/game/linux`
- 신규 환경변수 없음. Redis·Judge0·Docker는 LINUX QUEST만 플레이할 때 필요 없습니다(로컬 PostgreSQL을 Docker로 띄울 때만 Docker 사용).

## 12. 테스트 결과 (2026-12-20, 최신 develop `3f72092` 통합 후, 로컬)

| 항목 | 결과 |
| --- | --- |
| `test_linux_quest_engine.py` | 46 passed |
| `test_linux_quest_stages.py` (30개 정답·대체 해법·오답/부분 해결 미인정·정답 비노출·점수) | 167 passed, 3 skipped(단일 명령 스테이지라 부분 해결 케이스 해당 없음) |
| `test_linux_quest_api.py` | 25 passed |
| `test_linux_quest_safe_regex.py` (신규, ReDoS·정확성) | 29 passed |
| `integration/test_postgres_linux_quest.py` (신규, 실제 PostgreSQL 18) | 10 passed |
| `linux_quest_regression_check.py` (63개 해법 경로, easy-06 우회 차단, cp 용량 경계 −1/0/+1) | PASS |
| 백엔드 전체 | feature 2542 passed / 746 skipped / 2 errors, develop 기준선 2275 passed / 733 skipped / 2 errors — 2 errors는 양쪽 동일(`test_coding_battle_submission_repository.py::test_invalid_source_code`의 매우 긴 파라미터 ID가 Windows 환경변수 32,767자 제한을 넘는 기존 문제) |
| 프런트 node 전체 | 303 / 303 passed (develop 293 + LINUX QUEST 10) |
| `npm run test:runner` (코딩 배틀 Python runner) | runner 서버(`npm run runner:dev`) 실행 시 45 / 45 passed. 서버 미실행 상태에서는 15개가 연결 거부로 실패(테스트 전제 조건) |
| `npm run build` | 성공(기존 chunk size 경고 유지). 메인 번들 898.00 → 898.36 kB(+0.36 kB), 메인 CSS 동일 |

실제 브라우저(내장 브라우저, 실제 `backend.app.main` 전체 + 로컬 PostgreSQL 18, QA 회원 세션): 홈 → 성장 → 게임 목록 6종 → 리눅스 게임 → LINUX QUEST, EASY-04(힌트 1회 → 90점 ★2, +10 XP, Hello Linux), NORMAL-06(★3, +20 XP, Log Detective), HARD-08(GCC 시뮬레이션, +30 XP), 다음 스테이지, 스테이지 목록, 자유 실습, 타임어택(조기 종료·결과), 직접 URL 진입 시 진행 중 경기 복원, 뒤로 가기(플레이 → 로비 → 게임 목록), body 잠금 해제, 모바일 375×812, 다른 게임 4종 "개발 중" 화면과 코딩 배틀 진입, 진입·이탈 10회 메모리. Discord OAuth 단계는 실제 계정이 필요해 QA 하네스의 로컬 세션으로 대체했고, 이후 요청은 실제 `get_current_member_id`가 DB로 검증했습니다.

성능(로컬, 표본 수 n): 기본 명령 API p95 38.8 ms(n=80), 복합 파이프라인 API p95 69.7 ms(n=80), 터미널 화면 반영 p95 172.7 ms(n=30, 개발 서버), 스테이지 진입 133 ms, 프로덕션 빌드 직접 진입 0.94–0.96 s(n=3), HTTP 5xx 0건.

## 13. 알려진 한계

- 081은 로컬 PostgreSQL 18에서만 검증했습니다. 팀 개발 DB 적용은 팀장님 검토 후 진행해야 합니다.
- 실제 Discord OAuth 로그인 왕복은 이번 자동 검증에 포함하지 못했습니다(사용자 계정 필요).
- Rate limit·세션 캐시는 프로세스 메모리 기반입니다. 워커가 여러 개면 워커별로 적용됩니다(정확성은 DB 로그 재실행으로 보장).
- 기수 미등록 회원은 공식 기록을 남길 수 없습니다(비공식 모드 제공).
- 비공식/자유 실습은 브라우저 sessionStorage에 입력 로그를 보관하므로 탭을 닫으면 사라집니다.
- gcc/make는 교육용 시뮬레이션이며 실제 C 컴파일은 하지 않습니다. 명령 옵션은 게임에 필요한 범위만 지원합니다.
- 실시간 멀티플레이·기수 대항전 미구현. Playwright 등 저장소 내 E2E 자동화 스위트는 추가하지 않았습니다(기존 저장소에 E2E 도구 없음).

## 14. 향후 개선

- 081 개발 DB 적용 후 CI에서 PostgreSQL 통합 테스트 실행
- 공통 개인 전적·랭킹 화면에 LINUX QUEST 지표 연결(팀 공통 작업과 협의)
- Redis 등 공유 저장소 기반 rate limit (인프라 결정 필요)
- 기수 대항전/실시간 대결 모드, 주간 타임어택 시즌
- 스테이지 추가(네트워크·cron·사용자 관리), vim/nano 라이트 편집기
- Playwright E2E 스위트 도입

## Rollback 후 수동 재공개
081은 동일 slug의 상태를 의도적으로 변경하지 않는다. 롤백 후 재적용해도 ARCHIVED가 유지된다.
운영자가 비활성화한 게임의 자동 공개를 방지하기 위한 정책이다.
폐기 가능한 로컬 DB에서 먼저 최초 적용 / 롤백 / 재적용을 검증한다.
담당자가 재공개를 결정한 경우에만 다음 문장을 별도로 실행한다:
```sql
UPDATE public.games SET status = 'PUBLISHED', updated_at = NOW()
WHERE slug = 'linux-quest' AND status = 'ARCHIVED';
```
XP 원장, 참조 중인 업적 정의 및 기존 경기 기록은 롤백 후에도 보존된다.
