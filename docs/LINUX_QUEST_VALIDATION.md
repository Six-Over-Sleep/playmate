# LINUX QUEST 수정 검증 기록

> 아래 "2026-12-20 최신 develop 통합 후 재검증"이 최신 결과입니다. 그 아래는 이전(Codex) 단계 기록으로, 당시 미완료로 남았던 항목을 이번에 다시 검증했습니다.

브랜치 feature/linux-quest-game, 기준 1e8a2ad. 미커밋 상태 유지.

## 완료
- 수정 전 cp 반복 복사 2,296,133 bytes 및 easy-06 echo 파이프 우회 재현.
- attach 공통 검증과 cp deepcopy 이전 검증: 총 실제 저장량, 개별 파일 크기, 노드 수, 깊이.
- 서버 내부 Call에 실제 파일 읽기 경로와 내용 기록. easy-06은 지정 경로와 내용으로 판정.
- 079 rollback 후 재공개는 자동 활성화하지 않고 별도 운영자 수동 절차 문서화.
- 의존성 없는 regression check: 30 stages, 63 solution/alternative paths, stage noise, easy-06 injection/single file/multi-file/absolute path, capacity -1/0/+1 PASS.
- frontend Linux Quest node: 9 passed. 전체 *.test.js: 153 passed. npm run build 성공.

## 미완료 / 차단
- pytest: 기존 .venv에 미설치. TEMP UV_CACHE_DIR로 권한 문제 해결 후 PyPI DNS 연결 실패.
- FastAPI: Discord OAuth 필수 환경변수 누락으로 시작 실패. 인증 우회하지 않음.
- Docker daemon 미실행: 로컬 disposable PostgreSQL, migration lifecycle, 실제 동시 트랜잭션 미검증.
- Vite 127.0.0.1:15173 시작 성공. in-app browser 접속 ERR_CONNECTION_TIMED_OUT.
- 브라우저 30 stages, 화면 크기, 로그인 회귀, 스크린샷, API/렌더링 성능, ReDoS 보호 개선 미완료.
- 전체 backend 및 develop 기준선 pytest 미실행. 최신 origin fetch 미실행.
- 엔진 전체 생성/변경 경로 및 모든 요청 경계값 검증 미완료.

## 재실행 명령 (PowerShell)
```powershell
Set-Location C:\Users\Playdata\Desktop\playmate\playmate-linux-quest
$env:UV_CACHE_DIR = Join-Path $env:TEMP 'playmate-uv-cache'
uv run --with pytest==8.3.4 --with httpx==0.28.1 python -m pytest backend/tests -q -p no:cacheprovider
python backend/tests/linux_quest_regression_check.py
$tests = @(rg --files frontend/src -g '*.test.js'); node --test @tests
Set-Location frontend
npm run build
```
실제 실행 전 .env.example과 backend/app/core/config.py의 필수 설정을 로컬 전용 값으로 준비한다.
운영 DB 값을 복사하지 않는다. 로컬 PostgreSQL 준비 및 기존 migration 순서 확인 전 079를 실행하지 않는다.
백엔드: .venv/Scripts/python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 18000
프런트(frontend 폴더): $env:BACKEND_PROXY_TARGET='http://127.0.0.1:18000'; npm run dev -- --host 127.0.0.1 --port 15173
주소 http://127.0.0.1:15173/ . 각 실행 터미널 Ctrl+C로 종료.

판정: PR 제출 보류. 두 기존 결함 수정은 엔진 수준에서 확인했으나 요청된 종합 E2E는 완료되지 않았다.

---

## 2026-12-20 최신 develop 통합 후 재검증

기준: `origin/develop` `3f72092`(PR #266 공통 게임 페이지, PR #290 코딩 배틀 포함)로 fast-forward 후 LINUX QUEST 변경을 미커밋 상태로 재적용. 마이그레이션 번호 079 → 081.

| 이전 미완료 항목 | 이번 결과 |
| --- | --- |
| pytest 실행 불가(PyPI DNS) | 해결. `uv run --with pytest==8.3.4 --with httpx==0.28.1` 정상 실행 |
| Discord OAuth 환경변수로 FastAPI 기동 실패 | 원인: 이전 문서의 18000 포트가 `.env`의 `DISCORD_REDIRECT_URI`(8000)와 불일치. 8000으로 기동 시 정상. 실제 Discord 계정 로그인 왕복은 사용자 계정이 필요해 **BLOCKED** |
| Docker/PostgreSQL 미검증 | 로컬 일회용 PostgreSQL 18(Docker)에서 000–080 + 081 최초 적용·재실행·롤백·재적용·수동 재공개 PASS |
| 실제 동시 트랜잭션 | PASS. 같은 회원 동시 경기 시작에서 UniqueViolation(HTTP 500) 결함을 재현해 advisory lock으로 수정, 동시 클리어·XP 1회 지급·일일 상한 검증 |
| ReDoS 보호 | 결함 확인(Python `re` 백트래킹으로 10분 이상 CPU 점유) → 선형 시간 정규식 엔진 `safe_regex.py`로 교체. 최악 입력도 약 1초 안에 결과 또는 성능 보호 오류 |
| 실제 브라우저 플레이·화면별 UI | PASS(실제 백엔드 + PostgreSQL, 로컬 QA 세션). EASY/NORMAL/HARD 대표 스테이지, 자유 실습, 타임어택, 복원, 뒤로 가기, 모바일 |
| 성능 측정 | 기본 명령 API p95 38.8 ms, 복합 p95 69.7 ms(n=80씩), 터미널 반영 p95 172.7 ms(n=30), 프로덕션 진입 약 0.95 s |
| 백엔드 전체·develop 기준선 | feature 2542 passed / 746 skipped / 2 errors, develop 2275 / 733 / 2 errors(동일한 기존 코딩 배틀 테스트 2건, Windows 환경변수 길이 제한) |

LINUX QUEST 테스트

| 테스트 | 결과 |
| --- | --- |
| test_linux_quest_engine.py | 46 passed |
| test_linux_quest_stages.py | 167 passed, 3 skipped |
| test_linux_quest_api.py | 25 passed |
| test_linux_quest_safe_regex.py (신규) | 29 passed |
| integration/test_postgres_linux_quest.py (신규, PostgreSQL 18) | 10 passed |
| linux_quest_regression_check.py | PASS 63 solution paths; easy-06 and capacity boundaries |
| 프런트 node 전체 | 303 / 303 (LINUX QUEST 10) |
| npm run build | 성공, 기존 chunk size 경고 유지 |

이전 두 결함 수정(cp 저장 용량 우회 HIGH, easy-06 echo 우회 MEDIUM)은 통합 후에도 유지됨을 회귀 스크립트와 브라우저에서 확인했습니다.
