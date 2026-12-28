# 파이썬 타자 게임 XP (#306)

## 지급 정책

- 정확도 100%: 서버의 예제 문자열과 제출 문자열이 공백·줄바꿈까지 완전히 같아야 합니다. 화면에 반올림해 표시한 정확도는 지급 판단에 쓰지 않습니다.
- 화면에서 붙여넣기 또는 드롭한 판은 연습으로 처리하며 XP를 지급하지 않습니다. 다시 시작하면 새 판입니다.
- 하/중/상 최초 예제 완료에 10/20/30 XP, 타자게임만의 한국 시간 하루 상한은 150 XP입니다.
- 남은 한도가 5 XP라면 5 XP만 지급하고 해당 문제의 최초 보상은 완료됩니다. 남은 차액을 다음날 추가 지급하지 않습니다(코드 셔플과 동일).
- 일일 한도가 0이면 원장을 쓰지 않습니다. 아직 보상받지 않은 문제는 다음날 다시 완료해 보상받을 수 있습니다.
- `TYPING:PROBLEM:<문제 ID>`는 버전·문제 순서·날짜와 무관합니다. 동일 회원은 같은 예제에서 평생 한 번만 보상받습니다.
- 종합 XP·레벨만 반영합니다. Python 스킬 XP 집계와 과거 플레이 소급 지급은 포함하지 않습니다.

## 문제 원본과 API

`shared/typingBank.json`을 프런트엔드와 서버가 함께 사용합니다. 기존 30개 예제의 코드·제목·난이도는 유지했습니다. 기존 ID를 다른 문제에 재사용하거나 순서 변경을 이유로 다시 번호 매기지 않습니다. 내용을 바꾸면 ID는 유지하고 `version`을 올립니다. 새 문제에는 새 ID를 발급합니다.

- `GET /api/gamezone/typing/progress`: 지급 정책, 오늘 타자게임 XP, 남은 한도, 보상받은 문제 ID
- `POST /api/gamezone/typing/complete`: `problem_id`, `version`, `difficulty`, `code`, `pasted`만 받습니다.
- 로그인 세션으로 회원을 결정합니다. 클라이언트의 회원 ID·XP·시간·정확도 필드는 허용하지 않습니다.
- 결과: `AWARDED`, `ALREADY`, `DAILY_LIMIT`, `PASTED`, `UNAVAILABLE`. 예제/입력 불일치는 422, 오래된 문제 버전은 409입니다.
- `PASTED`와 정확도 미달은 화면에서 바로 안내합니다. 서버도 `pasted=true`를 받으면 지급하지 않습니다.
- 결과 응답을 잃어도 같은 제출로 재시도할 수 있습니다. `ALREADY`는 추가 지급 없이 이미 저장된 원장 상태를 뜻합니다.

`pasted`는 클라이언트의 신고 값입니다. 화면의 paste/drop 이벤트는 연습 판을 구분하기 위한 기능이며 개발자 도구·자동 입력을 이용한 위조를 막는 증거가 아닙니다. 서버는 제출 코드의 일치 여부만 확인하고 사용자 코드를 실행하지 않습니다. 실제 수동 타이핑의 증명이나 부정 입력 완전 차단을 보장하지 않습니다.

## DB 적용

새 테이블은 없습니다. 기존 `xp_award_policies`, `xp_limit_policies`, `member_xp_history`, `member_levels`, `level_policies`를 사용합니다. `member_xp_history`에는 `(member_id, event_key)` UNIQUE 제약이 있어야 합니다.

1. 대상 DB와 DB 계정 및 기존 XP 스키마를 확인합니다. 최신 마이그레이션 번호가 여전히 084인지 확인합니다.
2. `database/sql/084_typing_xp_policy.sql` 전체를 적용합니다. 기존 동일 키의 운영 설정값은 덮어쓰지 않습니다.
3. 아래 조회로 양수 정책 3행과 양수 한도 1행을 확인합니다.
4. 백엔드·프런트엔드 코드를 배포합니다. `develop` 병합만으로 운영 적용 완료로 기록하지 않습니다.

```sql
SELECT activity_type, xp_amount FROM public.xp_award_policies
WHERE activity_type IN ('TYPING_EASY', 'TYPING_NORMAL', 'TYPING_HARD');

SELECT limit_key, limit_value FROM public.xp_limit_policies
WHERE limit_key = 'TYPING_DAILY_XP';

SELECT activity_type, count(*), sum(xp_change)
FROM public.member_xp_history WHERE source_type = 'TYPING'
GROUP BY activity_type;
```

정책이 없거나 0 이하이면 타자 연습은 계속되고 보상은 `UNAVAILABLE`입니다. 기본 정책값을 코드에서 임의로 지급하지 않습니다. 기동 시 공통 스키마 검사는 타자 정책의 적용 완료를 보장하지 않으므로 별도로 위 조회와 타자게임 진행 현황 API를 확인합니다.

잔액 행 잠금으로 같은 회원의 다른 XP 활동과 직렬화합니다. 잠금을 획득한 뒤 DB 시각으로 한국 날짜를 결정합니다. 지급 이력과 누적 XP·레벨 갱신은 한 트랜잭션입니다. 정책·권한·레벨 기준 누락은 SAVEPOINT로 되돌려 `UNAVAILABLE`로 응답하며 연결 종료·교착 등 알 수 없는 실패는 전체 롤백합니다. 커밋 결과가 불명확하면 지급 성공으로 표시하지 않습니다.

## 되돌리기

1. 타자 보상 요청을 중단하거나 이전 코드로 되돌리고, 진행 중인 지급 트랜잭션이 끝났는지 확인합니다.
2. `084_typing_xp_policy_rollback.sql`을 실행하면 타자게임 정책 4행만 제거합니다. 운영자가 조정한 같은 이름의 정책도 제거하므로 필요 시 값을 먼저 기록합니다.
3. 원장·총 XP·레벨은 삭제하거나 차감하지 않습니다. 재적용해도 기존 보상 대상은 UNIQUE 키로 재지급되지 않습니다.

## 검증

```powershell
# 단위·HTTP 테스트: 운영 DB에 연결하지 않음
uv run --no-sync python -m pytest backend/tests/test_typing_306.py -q

# 실제 트랜잭션 테스트: localhost + DB 이름에 test인 일회용 DB만 허용
# 해당 계정에 일회용 테스트 DB 생성 권한이 필요합니다.
$env:PLAYMATE_LOCAL_TEST_DB_URL = '<local disposable PostgreSQL test URL>'
uv run --no-sync python -m pytest backend/tests/integration/test_postgres_typing_306.py -q

cd frontend
node --test src/components/game/typing/*.test.js src/utils/xpLabels.test.js
npm run build
```
