# 03. 데이터베이스 설계 (초안)

## 1. 기존 스키마 활용 원칙

PLAYMATE 게임 영역의 기존 PostgreSQL 테이블을 우선 활용한다. 기준 소스는 `database/sql/033_gamezone_schema.sql` 및 후속 게임 관련 마이그레이션(특히 055, 065, 067)이다. #271에서는 실제 개발 DB의 컬럼·제약·인덱스를 조회한 후 마이그레이션을 작성한다. 아래 추가 컬럼은 제안이며 적용된 스키마가 아니다. 과거 검증용 마이그레이션을 운영 DB에 무조건 재실행하지 않는다.

| 기존 테이블 | 활용 목적 |
|---|---|
| games | 코딩 배틀 게임 등록 및 규칙 |
| game_questions | 문제·공개 데이터·서버 전용 정답/채점 데이터 |
| game_matches | 1:1 경기와 진행/종료 상태 |
| game_match_players | 참가자·준비·최종 결과 |
| game_attempts | 제출 원문·접수 순서·채점 결과 |
| game_events / game_event_entries | 기존 이벤트 관련 테이블, 이번 1:1 범위에서 미사용 |

```mermaid
erDiagram
  games ||--o{ game_questions : contains
  games ||--o{ game_matches : hosts
  game_matches ||--|{ game_match_players : participants
  game_match_players ||--o{ game_attempts : submits
  game_questions ||--o{ game_attempts : evaluated_by
```

## 2. 재사용 및 확장 후보

| 테이블 | 기존 핵심 컬럼/제약 | 추가 또는 확정할 항목 |
|---|---|---|
| games | game_id, slug, game_type, status, rules, supported_modes | `coding-battle` slug, CODE 유형, DUEL 모드, 난이도 정책 |
| game_questions | question_id, game_id, difficulty, prompt, public_payload, answer_key, judge_config | 공개 TC와 비공개 TC 스키마, 버전, 해설, 모범 답안 |
| game_matches | match_id, game_id, mode, max_players, status, started_at, finished_at | question_id, problem_snapshot/version, countdown_at, deadline_at, next_accepted_seq, result_reason, winner_member_id, state_version |
| game_match_players | match_id/member_id 복합키, cohort_id, player_status, finalized_at | outcome, charged_attempts, 예약 상태 또는 파생값, 연결 유예 상태 |
| game_attempts | attempt_id, match_id, member_id, question_id, attempt_no, request_id, submission, submitted_at | accepted_seq, judge_status, judge_job_id, received_at, judged_at, charged, 공개 가능한 결과 요약 |

기존 `difficulty`는 1~5 범위의 smallint이므로 easy/normal/hard ↔ DB 값 매핑은 #271에서 확정한다(예: 1/3/5, 미확정). 기존 `game_matches.status` WAITING/RUNNING/FINISHED/CANCELLED/EXPIRED 및 시작·종료 시각 제약과 충돌하지 않도록 세부 단계는 별도 phase 또는 명시적 매핑을 정의한다. 경기 시작 전 취소 및 무효의 전적 제외를 보장한다.

문제는 경기 시작 전에 하나를 확정하고 버전 또는 불변 스냅샷을 저장한다. 진행 중 문제 수정이 채점에 영향을 주면 안 된다. 공개 데이터 조회 경로에서 `answer_key`, `judge_config`, 비공개 스냅샷을 제외한다. 기존 `submission` JSONB 크기 제약(65,536바이트)과 서버 코드 입력 바이트 제한을 정합하게 관리한다.

## 3. 무결성 및 동시성

- DUEL 경기는 최대 2명, 실제 시작 전 참가자 2명 검증. 동일 사용자 중복 참가 및 활성 경기 중복 진입 차단.
- `(match_id, member_id, attempt_no)`, `(member_id, request_id)` 기존 유일성 재사용. 멱등 키 재사용 시 원래 경기 및 요청 payload 일치 여부 검증.
- `attempt_no`는 물리 제출 레코드 순번, 차감 횟수와 별개. 시스템 오류가 발생해도 이미 사용한 순번 재사용 금지. `(match_id, accepted_seq)` 유일성으로 경기 전체 순서 보장.
- 사용자별 채점 중 레코드 최대 1건(부분 유일 인덱스 등). 유효 제출 접수와 기회 예약을 같은 트랜잭션에서 처리한다.
- 정답 후보 및 최종 결과는 경기 행 잠금 아래 계산한다. 종료 결과와 참가자 outcome을 한 트랜잭션으로 저장한다.
- 결과 조회용 인덱스 후보: 참가자 `(member_id, finalized_at)` 및 경기/상태, 제출 `(match_id, accepted_seq)`. 기존 인덱스와 중복 여부 및 실행계획 확인 후 추가한다.

## 4. 데이터 구조 예시 (개념)

```json
{
  "public_payload": {
    "title": "두 정수의 합",
    "description": "두 정수의 합을 출력하세요.",
    "input": "공백으로 구분된 두 정수",
    "output": "합",
    "constraints": "-1000 <= A, B <= 1000",
    "public_tests": [{"stdin": "3 5\n", "expected_stdout": "8\n"}]
  },
  "judge_config": {
    "hidden_tests": "서버 전용 참조 또는 데이터",
    "runtime_profile": "서버 정책 식별자"
  }
}
```

예시는 스키마 형태만 제시하며 실제 문제는 난이도별 TC 개수를 충족해야 한다. 답안과 해설은 서버 권한으로 관리하며 종료된 경기 참가자에게만 허용된 범위에서 제공한다.

## 5. 전적 집계

완료된 유효 경기의 사용자별 outcome을 기준으로 승·패·무승부를 계산한다. 초기에는 별도 전적 테이블 없이 기존 경기 및 참가자 테이블을 집계한다. 성능 측정 후 필요한 경우 캐시 또는 집계 테이블을 고려한다. 취소/무효는 제외하고, 최종 결과가 변경되지 않도록 한다. 승률은 전체 유효 경기 중 승리 비율이다.

## 6. #271 검증 항목

실제 스키마·외래키·enum·제약 확인, 기존 게임 호환성, 문제 데이터 품질 및 TC 개수, 문제 중복/정답 검증, 마이그레이션 롤백/백업, 공개 API 비공개 필드 누락 검증을 수행한다. 현재 로컬 #269에는 DB 변경이 없다.
