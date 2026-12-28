# LINUX QUEST — 최신 develop 통합 공유 사항 (2026-12-20)

기준 `origin/develop` `3f72092`(PR #266 공통 게임 페이지, PR #290 실시간 코딩 배틀 포함). 변경은 `feature/linux-quest-game`에 미커밋 상태입니다.

## 1. 공통 파일 변경 여부

| 파일 | 변경 | 이유 / 영향 |
| --- | --- | --- |
| GamePage.jsx, GamePlayPage.jsx, GrowthPage.jsx, growthNavigation.js | **변경 없음** | `components/game/linux/index.jsx` 자동 연결만 사용. 로비/플레이 구분은 `?play=1` 쿼리로 처리해 공통 라우팅 수정이 필요 없었음 |
| backend/app/main.py | 2줄 추가 | `linux_quest_router` import·`include_router` (코딩 배틀 라우터 뒤). 다른 라우터 순서·설정 변화 없음 |
| frontend/src/utils/xpLabels.js | 3줄 추가 | XP 내역 표시명 `LINUX_QUEST_EASY/NORMAL/HARD`. 기존 키 변경 없음 |
| Header.jsx, HomePage.jsx, home.css, App.jsx | **develop 그대로로 되돌림** | 이전에 추가했던 게임존 메뉴·홈 바로가기·독립 라우트는 공통 게임 페이지와 중복이라 제거 |
| pages/gamezone/GameZonePage.jsx, components/linuxQuest/ | 제거 | `components/game/linux/`로 이동, 중복 경로 없음 |

**확인 부탁(공통 스타일)**: `frontend/src/components/quiz/quiz.css:15`의 `.pq-panel button { … background: white … }`가 `GamePlayPage`의 `.pq-panel` 안에 렌더링되는 모든 게임 버튼에 적용됩니다. LINUX QUEST는 내 폴더 안에서만 해결했습니다(가상 데스크톱은 `createPortal`로 body에 렌더링, 로비 버튼은 `.lq-root` 선택자 보강). 다른 게임도 같은 영향을 받을 수 있어, 공통 쪽에서 `.pq-panel > .pq-actions button`처럼 범위를 좁히는 방안을 검토해 주시면 좋겠습니다. 공통 파일은 수정하지 않았습니다.

## 2. DB·XP

- 기존 GameZone 7개 테이블(`games`, `game_questions`, `game_matches`, `game_match_players`, `game_attempts`, `game_events`, `game_event_entries`)은 구조 변경 없이 재사용합니다. 080의 "GameZone 테이블 7개" 검사도 통과합니다(신규 테이블은 `game_` 접두사 없음).
  - `games`: slug `linux-quest` 1행(GENERAL/MINI, SOLO)
  - `game_matches`/`game_match_players`: 공식 플레이 1회 = SOLO 경기 1건, 점수·소요 시간·is_valid·기수 스냅샷
  - `game_attempts`: 명령/힌트/재시작 입력 로그, `UNIQUE(member_id, request_id)`로 중복 요청 차단
  - 080의 코딩 배틀 전용 컬럼은 NULL, 080 트리거·부분 인덱스는 `code-challenge`/`DUEL`에만 동작 → LINUX QUEST 행 영향 없음(실제 PostgreSQL로 확인)
- **신규 테이블 1개 `linux_quest_runs`(game_matches 1:1 확장)는 유지 제안**입니다. 모드·난이도·스테이지·클리어 수·힌트·명령 수·결과 스냅샷·"회원당 진행 중 경기 1개" 제약을 담을 공통 컬럼이 없고, 공통 테이블 ALTER나 코딩 배틀 컬럼 재해석보다 다른 게임 영향이 적습니다. 가상 파일 시스템 상태는 저장하지 않고(입력 로그 재실행으로 복원) DB 부담이 작습니다.
- 이전 설계의 `linux_quest_stage_records` 테이블은 runs 집계로 대체해 **삭제**했습니다.
- 마이그레이션 번호: develop의 `079_anonymous_message_dm_notifications`, `080_coding_battle_expand`와 겹치지 않게 **081**로 변경. 이전 079 파일은 커밋된 적 없음. 팀 개발 DB·운영 DB에는 적용하지 않았고, 로컬 일회용 PostgreSQL 18에서 최초 적용·재실행·롤백·재적용·수동 재공개를 검증했습니다.
- XP: 기존 원장 `member_xp_history`·`member_levels`·`xp_award_policies`·`xp_limit_policies`를 그대로 사용. 신규 정책 행만 추가(`LINUX_QUEST_EASY/NORMAL/HARD` 10/20/30, 일일 상한 `LINUX_QUEST_DAILY_XP` 150). 스토리 최초 클리어 1회만 지급(`event_key = LINUX_QUEST:STAGE:{stage_id}` UNIQUE), 자유 실습·타임어택·기수 미등록 회원은 지급 없음. 코딩 배틀은 XP를 지급하지 않으므로 정책 충돌 없음.
- 업적: `achievement_definitions`에 `LQ_` 접두사 9종 추가.

## 3. 공통 개인 전적 연동 준비

- 게임 구분은 `games.slug`(`linux-quest` / `code-challenge`)로 가능하고, 플레이 수·점수·소요 시간은 공통 `game_matches`/`game_match_players`에서 조회됩니다.
- LINUX QUEST 고유 지표(스테이지 성공 수, 별, 힌트, 타임어택 완료 수)는 `linux_quest_runs`에 있습니다. 승패가 없는 1인 미션형이라 코딩 배틀 승패와 같은 축으로 합치지 않는 것을 제안합니다.
- develop의 성장 > 게임 > "랭킹"·"게임 기록" 탭(`GamePage.jsx`)은 현재 "서비스 준비 중" 화면이라 연동할 공통 API가 아직 없습니다. LINUX QUEST 자체 랭킹(타임어택)·진행 기록은 게임 로비 안에서 제공합니다.
- 공통 전적 화면이 정해지면 게임별 요약(예: 플레이 수 / 최고 점수 / 게임 고유 지표 1–2개)을 반환하는 형태로 맞추겠습니다. 공통 기능은 새로 만들지 않았습니다.

## 4. 코딩 배틀·다른 게임과의 충돌 점검

| 항목 | 결과 |
| --- | --- |
| API 경로 | `/api/gamezone/linux-quest/*` 13개, `/api/coding-battle/*`와 충돌 없음 |
| 게임 ID·slug | 프런트 `linux`, DB `linux-quest`. 기존과 겹치지 않음 |
| CSS | 모든 선택자 `lq-` 접두사, 다른 게임 스타일 변경 없음 |
| 의존성·환경변수 | 신규 npm/Python 의존성 없음, 신규 환경변수 없음 |
| Redis·WebSocket | 사용하지 않음. LINUX QUEST만 쓸 때 기동 요건 추가 없음 |
| lazy loading | LINUX QUEST chunk 67 kB(gzip 21 kB). 진입 시 Monaco·Pyodide·코딩 배틀 chunk 미로딩, 반대로 다른 게임 진입 시 LINUX QUEST chunk 미로딩(브라우저 네트워크로 확인) |
| 코딩 배틀 화면 진입 | 정상(통합 전후 동일) |
| 백엔드 전체 테스트 | develop 기준선과 동일한 2건 외 실패 없음 |

**develop에 이미 있던 것으로 보이는 사항(LINUX QUEST와 무관)**

1. `backend/tests/test_coding_battle_submission_repository.py`의 `test_invalid_source_code` 매개변수 `"가" * 25000`(그리고 `"x" * 30001`) — Windows에서 `ValueError: the environment variable is longer than 32767 characters`로 수집 단계 오류 2건. pytest가 테스트 ID를 `PYTEST_CURRENT_TEST` 환경변수에 넣는데 ID가 너무 길어서입니다. Linux CI에서는 통과할 수 있습니다. 재현: Windows에서 `uv run --with pytest==8.3.4 --with httpx==0.28.1 python -m pytest backend/tests/test_coding_battle_submission_repository.py -q`. 제안: `pytest.param(..., id="korean-25000")`처럼 짧은 id 지정.
2. `frontend/src/App.jsx:24`가 `components/game/coding-battle/runtime/liveBattleDraft`를 정적 import 합니다(로그아웃 시 초안 삭제용). 모듈 자체는 작지만 코딩 배틀 폴더 코드가 메인 번들에 포함되는 구조라, 의도된 것인지 확인 부탁드립니다. 메인 번들 크기는 develop 898.00 kB → 통합 후 898.36 kB.
3. `npm run test:runner`는 `npm run runner:dev`(4174)가 떠 있어야 통과합니다(미기동 시 15건 ECONNREFUSED, 기동 시 45/45). 문서화되어 있지 않다면 README에 한 줄 추가를 제안합니다.

## 5. Discord 공유용 메시지

```
[LINUX QUEST develop 통합 공유]
최신 develop(3f72092) 기준으로 LINUX QUEST를 공통 게임 페이지 구조(components/game/linux/index.jsx)로 옮겼습니다. 아직 커밋 전이고, 제가 브라우저로 한 번 더 확인한 뒤 PR 올리겠습니다.

- 공통 파일(GamePage/GamePlayPage/GrowthPage/growthNavigation)은 수정하지 않았습니다. main.py 라우터 등록 2줄, xpLabels.js 표시명 3줄만 추가했습니다.
- DB: 기존 GameZone 7개 테이블 그대로 재사용 + LINUX QUEST 전용 확장 테이블 1개(linux_quest_runs)만 081로 추가하려고 합니다. develop 079/080과 번호가 겹쳐서 081로 바꿨고, 080의 7개 테이블 검사와 코딩 배틀 트리거에 영향 없는 것 로컬 PostgreSQL로 확인했습니다. 팀 DB에는 아무것도 적용하지 않았습니다.
- XP: 스토리 최초 클리어만 10/20/30, 일일 상한 150(신규 정책 행 추가). 코딩 배틀과 충돌 없음.

확인 부탁드릴 것
1) linux_quest_runs 신규 테이블 1개 추가 괜찮을지
2) quiz.css의 `.pq-panel button` 전역 규칙이 게임 화면 버튼에도 적용됩니다(저는 제 폴더에서 해결). 다른 게임도 영향 받을 수 있어요
3) Windows에서 test_coding_battle_submission_repository.py 긴 파라미터 2건이 수집 오류납니다(develop 기준선도 동일). 짧은 id 지정하면 해결될 것 같아요
자세한 내용: docs/LINUX_QUEST_INTEGRATION.md
```
