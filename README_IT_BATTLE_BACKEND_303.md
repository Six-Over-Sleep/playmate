# PLAYMATE — IT Battle 백엔드 (#303)

## 적용 범위

게임 탭의 IT Battle(SOLO). 기존 900문항 seed(game slug `it-quiz`, batch `ITB-303-v1`)를 조회한다.
공통 `games`, `game_questions`, `game_matches`, `game_match_players`, `game_attempts`를 재사용한다.
신규 테이블 `it_battle_runs`는 전투 상태와 발급된 문제·서버 마감 시각을 서버 측에서 유지한다.
DB 행 잠금, 제출 UUID, 경기별 개념 중복 방지, 서버 시간으로 중복 채점을 차단한다.
정답과 해설은 해당 문제 제출 이후에만 API 응답에 포함된다.
개발 단계이므로 랭킹 및 XP 반영은 하지 않는다(`ranked=false`, `is_valid=false`).
게임 하나의 최대 유지 시간은 30분(접근 시 만료)이다. 문제별 제한 시간은 15초.

## 1. 파일 배치

ZIP을 프로젝트 루트 `playmate/`에 풀어 동일한 폴더끼리 병합한다.
기존 파일을 삭제하거나 backend 폴더 전체를 교체하지 않는다.
공유 파일 `backend/app/main.py`는 수동으로 두 줄만 추가한다.
(`it_battle_303_main.patch`는 업로드된 main.py 기준의 선택적 패치다.)

다른 게임 라우터 import 옆:
```py
from app.routers.it_battle import router as it_battle_router  # noqa: E402
```

`app.include_router(python_block_router)` 아래:
```py
app.include_router(it_battle_router)
```

## 2. 개발 DB 적용

기존 seed는 재실행할 필요 없다. 팀원과 migration 번호 중복 여부를 먼저 확인한 뒤
DBeaver 개발 DB에서 `database/sql/085_it_battle_runs.sql` 전체를 실행한다.
DB 권한과 기존 seed marker를 확인하며, 공유 테이블의 기존 행은 삭제하거나 수정하지 않는다.

검증:
```sql
SELECT to_regclass('public.it_battle_runs');
SELECT g.slug, g.status, q.difficulty, COUNT(*) AS question_count
FROM public.games g JOIN public.game_questions q USING (game_id)
WHERE g.slug = 'it-quiz' AND q.judge_config->>'seed_batch' = 'ITB-303-v1'
GROUP BY g.slug, g.status, q.difficulty
ORDER BY q.difficulty;
```
예상: 테이블명 it_battle_runs, difficulty 1/3/5에 각 300문항.

## 3. 테스트 및 실행

프로젝트 루트의 활성 가상환경 PowerShell:
```powershell
cd backend
python -m unittest discover -s tests -p "test_it_battle_engine.py" -v
```
기대: Ran 16 tests / OK.

기존 seed가 DRAFT일 경우 로컬 전용으로 아래 환경 변수를 지정한다.
```powershell
$env:APP_ENV = "development"
$env:IT_BATTLE_ALLOW_DRAFT = "1"
python -m uvicorn app.main:app --reload --port 8000
```
Swagger: http://localhost:8000/docs
기존 로그인 세션 의존성을 그대로 사용한다. 로그인하지 않으면 401이 정상이며 OAuth를 우회하지 않는다.
서버가 정상 시작된 상태에서 로그인한 세션(같은 호스트의 브라우저)으로 API를 호출한다.
운영 환경에서는 DRAFT 허용 플래그를 사용하지 않는다.

## 4. API 계약

Base: `/api/gamezone/it-quiz`

| Method | Path | Request |
|---|---|---|
| GET | /config | - |
| POST | /runs | {"difficulty":"medium","request_id":"UUID"} |
| GET | /runs/current | - |
| GET | /runs/{run_id} | - |
| POST | /runs/{run_id}/submissions | {"question_id":"123","selected":"A","request_id":"UUID"} |
| POST | /runs/{run_id}/next | {"question_id":"123"} |
| POST | /runs/{run_id}/abandon | - |
| GET | /me/records?limit=20 | - |

UUID는 요청마다 새로 생성하되 네트워크 재시도에는 같은 UUID를 사용한다.
`run_id`와 `question.id`는 문자열로 전달한다(큰 bigint 정밀도 보호).
시작/제출/현재 경기 응답의 `run` 객체를 사용하고 나머지 단건 경기 API는 바로 경기 객체를 반환한다.
`phase`: question, feedback, finished. `stage`: 0~4.
`question.deadline`, `server_now`, `remaining_ms`는 서버 기준 시간이다.
시간 초과일 때 selected:null로 제출하되 서버 마감 이전에는 거부된다.
동일 문제를 다시 제출할 수 없으며 동일 request_id 재시도는 현재 상태로 응답한다.
게임 도중 다시 시작하면 새 게임 대신 기존 진행 중인 게임이 반환된다.
`feedback`에 정오답, 데미지, 보너스, 해설이 포함된다.
30분 총 제한 초과 경기에는 EXPIRED 결과가 기록된다.

## 5. 검증 범위

- Python 엔진 / 스키마 단위 테스트 16개 통과.
- 900문항 seed의 JSON 및 선택지 셔플 후 정답 매핑 검사 통과.
- API OpenAPI의 8개 경로 생성 확인(오프라인 import stub).
- 업로드된 main.py 기준 git apply --check 성공.
- 실제 개발 PostgreSQL 쓰기/동시성 및 Discord 로그인 인증 통합 테스트는 아직 필요하다.
- 기존 프론트엔드의 mock/연습 문제 호출을 API로 교체하는 작업은 다음 단계다.
- PUBLISHED 전환, 랭킹 및 XP 지급 정책은 팀 확인 후 별도 적용한다.
