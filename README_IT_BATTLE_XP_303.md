# PLAYMATE #303 — IT Battle XP 지급 연동

## 적용 순서

Step 4~6 파일이 이미 적용된 프로젝트 루트 playmate/에 이 ZIP을 풀어 폴더를 병합한다.
기존 폴더 전체 교체 금지. 아래 명시된 파일만 추가/덮어쓴다.

### 덮어쓰기 (5개)
- backend/app/services/it_battle_service.py
- backend/app/repositories/it_battle_repository.py
- frontend/src/components/game/it-quiz/index.jsx
- frontend/src/components/game/it-quiz/RankingsPanel.jsx
- frontend/src/components/game/it-quiz/itBattle.css

### 신규 추가 (5개)
- backend/app/services/it_battle_xp_service.py
- backend/tests/test_it_battle_xp.py
- frontend/src/components/game/it-quiz/xpPresentation.mjs
- frontend/src/components/game/it-quiz/it-battle-xp.test.mjs
- database/sql/086_it_battle_xp_policy.sql

main.py, battleClient.mjs, useITBattle.js, 이전 테스트 및 공용 XP 서비스는 변경하지 않는다.
기존 게임존 공통 랭킹과 전체 게임의 XP 정책도 수정하지 않는다.

## DB 적용

팀원과 migration 번호 중복 여부를 확인 후 DBeaver 개발 DB에서
086_it_battle_xp_policy.sql 전체 실행. 084/085를 재실행할 필요는 없다.
새 테이블 없이 아래 정책 4행만 추가한다. 같은 정책이 있으면 유지하고
이미 다른 값이 들어 있다면 덮어쓰지 않고 에러/롤백한다.

```sql
SELECT activity_type,xp_amount
FROM public.xp_award_policies
WHERE activity_type IN ('IT_BATTLE_EASY','IT_BATTLE_NORMAL','IT_BATTLE_HARD')
ORDER BY xp_amount;
SELECT limit_key,limit_value FROM public.xp_limit_policies
WHERE limit_key='IT_BATTLE_DAILY_XP';
```

예상: 10 / 20 / 30, 일일 한도 60.
마이그레이션 자체는 회원 XP를 지급하지 않는다.
PUBLISHED 전환도 실행하지 않는다.

## XP 규칙

- 공식 경기에서 최종 보스 5단계 승리 시 Easy=10, Normal=20, Hard=30 XP.
- KST 자정 기준 회원/날짜/난이도별 최초 성공 보상 한 번, IT Battle 일일 총 60 XP.
- 지급액·상한은 DB 정책에서 읽는다. 상한 잔여량이 지급액보다 적으면 부분 지급 없이 DAILY_LIMIT.
- 다른 게임의 정책이나 보상에는 영향 없음.
- 패배/포기/만료/문제 소진/DRAFT 경기에는 지급하지 않는다.
- APP_ENV=production에서 시작·종료된 공식 랭킹 경기만 XP 대상.
  개발/test 환경은 게임이 PUBLISHED여도 지급하지 않는다.
- Step 6 이전 종료 기록 및 XP 연동 전에 시작한 경기는 소급 지급하지 않는다.
- 기존 member_levels 행 FOR UPDATE → member_xp_history UNIQUE(member_id,event_key).
  키는 IT_BATTLE:DAILY:IT_BATTLE_<난이도>:YYYY-MM-DD.
  activity_date는 서버의 게임 종료 시각을 Asia/Seoul 날짜로 바꾼 값.
- 공용 calculate_level, read_xp_amount, read_xp_limit 재사용.
- 경기 정상 종료와 XP 지급/지급 결과 기록을 동일 트랜잭션으로 처리.
  정책/컬럼/권한 등 복구 가능한 오류는 XP savepoint만 롤백하고
  게임 종료 및 UNAVAILABLE 상태는 유지. 해당 경기 자동 소급 재지급 없음.
  연결 실패/잠금/교착 등 불명확한 오류는 전체 트랜잭션 롤백, 같은 요청 UUID 재시도.
- XP 원장 및 종합 레벨(member_levels)에 반영, 개별 스킬 XP는 변경 안 함.
- it_battle_runs.state JSON에 xp_candidate, xp_outcome 저장. 기존 DB 테이블 유지.
- API config에 xp_policy, xp_enabled 추가; run에 xp 결과 추가; 내 기록에 XP 추가.

## 단위 테스트 (프로젝트 루트 PowerShell)

```powershell
cd backend
python -m unittest discover -s tests -p "test_it_battle*.py" -v
cd ..
node --test frontend/src/components/game/it-quiz/it-battle.test.mjs frontend/src/components/game/it-quiz/it-battle-ranking.test.mjs frontend/src/components/game/it-quiz/it-battle-xp.test.mjs
cd frontend
npm run build
```

예상: Python 49개 / Node 28개 PASS. 실제 Vite build는 사용자 Windows 환경에서 확인.

## 통합 검증

현재 개발 DB는 DRAFT 유지. 개발 실행 환경에서 /config의 xp_enabled=false,
xp_policy 지급량 존재, 경기 종료 후 XP 미지급 표시 확인.
팀원이 승인한 격리된 테스트 PostgreSQL과 테스트 회원으로만 공식 보상 검증:
- PUBLISHED 신규 공식 Easy/Normal/Hard 클리어 시 XP 10/20/30, 합계 60.
- 같은 날 동일 난이도 재클리어 및 제출 재요청에 XP 중복 없음.
- DB 원장과 member_levels 누적값 일치, 실제 레벨 기준 반영.
- 개발/연습, 패배, 포기 시 원장 변화 없음.
- KST 00:00 이후 새로운 날짜 보상 가능.

공유 DB에서 테스트하려고 운영 모드로 올리거나 임의로 PUBLISHED로 바꾸지 않는다.
실제 Discord 로그인과 PostgreSQL 통합 검증은 아직 남아 있다.
Python 49개(19 XP 추가, fake cursor/서비스 mock), Node 28개(6 XP 추가) 검증 완료.
