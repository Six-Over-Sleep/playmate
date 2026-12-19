# 03. 코딩 배틀 데이터베이스 설계

- 관련 이슈: #271
- DBMS: PostgreSQL 18
- 작성 기준일: 2026-12-19
- 상태: 개발 및 로컬 검증 완료
- 운영 DB 적용: 미적용

## 1. 설계 목적

1:1 실시간 코딩 배틀에 필요한 문제 출제, 경기 관리, 참가자 관리, 코드 제출 및 채점 결과 저장 구조를 구축한다.

기존 GameZone 테이블을 최대한 재사용하여 데이터 중복과 스키마 확장을 최소화한다.

## 2. 기존 테이블 활용

| 테이블 | 활용 목적 | 변경 |
|---|---|---|
| games | 게임 정보 및 난이도별 규칙 | 기존 데이터 확장 |
| game_questions | 문제, 정답, 테스트 케이스 | 기존 구조 유지 |
| game_matches | 경기 상태, 출제 문제, 승패 | 컬럼 5개 추가 |
| game_match_players | 경기 참가자 및 결과 | 기존 구조 유지 |
| game_attempts | 코드 제출 및 채점 결과 | 컬럼 2개 추가 |
| game_events | 기존 이벤트 관리 | 변경 없음 |
| game_event_entries | 기존 이벤트 참가 관리 | 변경 없음 |

신규 테이블은 생성하지 않으며 기존 7개 테이블을 유지한다.

## 3. ERD

```mermaid
erDiagram
    games ||--o{ game_questions : contains
    games ||--o{ game_matches : hosts
    game_questions ||--o{ game_matches : assigned_to
    game_matches ||--o{ game_match_players : participants
    game_match_players ||--o{ game_attempts : submits
    game_questions ||--o{ game_attempts : evaluated_by
    games ||--o{ game_events : organizes
    game_events ||--o{ game_event_entries : entries
```

## 4. 게임 설정

기존 code-challenge 게임을 재사용한다.

| 항목 | 설정 |
|---|---|
| game_id | 7 (현재 검증 환경 기준) |
| slug | code-challenge |
| category_code | PYTHON |
| game_type | CODE |
| supported_modes | SOLO, DUEL |
| status | DRAFT |
| 최대 참가자 | 2명 |
| 최대 유효 제출 | 3회 |
| 카운트다운 | 3초 |

코딩 배틀은 DUEL 모드만 사용하며 기존 SOLO 모드는 유지한다. 실제 조회에서는 환경별 game_id 차이를 고려해 slug를 사용한다.

### 난이도별 규칙

| 구분 | DB difficulty | 제한 시간 | 공개 TC | 비공개 TC |
|---|---:|---:|---:|---:|
| EASY | 1 | 180초 | 2 | 5 |
| NORMAL | 3 | 300초 | 3 | 7 |
| HARD | 5 | 600초 | 3 | 10 |

원천 CSV의 MEDIUM은 서비스의 normal 및 DB difficulty 3에 대응한다.

## 5. 신규 컬럼 정의

### game_matches

| 컬럼 | 타입 | 설명 |
|---|---|---|
| question_id | BIGINT | 경기 출제 문제 |
| deadline_at | TIMESTAMPTZ | 제출 마감 시각 |
| winner_member_id | BIGINT | 승리한 참가자 |
| finish_reason | VARCHAR(30) | 경기 종료 사유 |
| rules_snapshot | JSONB | 출제 문제 및 게임 규칙 스냅샷 |

### game_attempts

| 컬럼 | 타입 | 설명 |
|---|---|---|
| judge_status | VARCHAR(30) | 코드 채점 상태 |
| accepted_seq | BIGINT | 경기 내 전체 제출 접수 순번 |

기존 게임과의 호환성을 유지하기 위해 추가 컬럼은 NULL을 허용한다.

## 6. 문제 데이터 구축

원천 데이터는 PLAYMATE_coding_problems_2000(1).csv를 사용한다.

| 난이도 | 문제 수 | 공개 TC | 비공개 TC |
|---|---:|---:|---:|
| EASY | 800 | 1,600 | 4,000 |
| NORMAL | 800 | 2,400 | 5,600 |
| HARD | 400 | 1,200 | 4,000 |
| 합계 | 2,000 | 5,200 | 13,600 |

전체 테스트 케이스는 18,800개다.

문제는 80개 유형의 변형 문제로 구성되며 초기 상태는 DRAFT로 설정한다.

### 공개 데이터

public_payload에 저장한다.

- problem_code
- problem_family
- title
- category
- input_description
- output_description
- constraints
- sample_input
- sample_output
- starter_code
- public_tests
- version

문제 본문은 prompt 컬럼에 저장한다.

### 비공개 데이터

answer_key에 저장한다.

- solution_code
- explanation
- hidden_tests

judge_config에 저장한다.

- language
- time_limit_ms
- memory_limit_kb

전체 경기 스냅샷과 기대 출력은 서버에 보관한다. 공식 제출 시 TC 입력값만 전달한다.

## 7. 경기 상태 관리

| 상태 | 설명 |
|---|---|
| WAITING | 매칭 이후 경기 시작 대기 |
| RUNNING | 카운트다운 및 경기 진행 |
| FINISHED | 정상적인 승리, 패배 또는 무승부 확정 |
| CANCELLED | 경기 시작 전 취소 또는 경기 무효 |

카운트다운은 서버가 설정한 미래 started_at을 기준으로 계산한다.

실제 코드 제출 가능 시간은 started_at 이상, deadline_at 미만으로 제한한다.

시간 검증과 상태 전이의 상세 제어는 후속 백엔드 구현에서 보장한다.

### 종료 사유

| 값 | 설명 |
|---|---|
| ACCEPTED | 정답 제출로 승리 |
| TIMEOUT | 제한 시간 종료에 따른 무승부 |
| BOTH_EXHAUSTED | 양측 제출 기회 소진에 따른 무승부 |
| FORFEIT | 상대방 기권 |
| DISCONNECT | 상대방 연결 종료 및 유예 시간 만료 |
| VOID | 무효 경기 |
| CANCELLED | 시작 전 취소 |

## 8. 채점 상태

| 상태 | 제출 기회 차감 정책 |
|---|---|
| QUEUED | 차감 전 예약 |
| RUNNING | 차감 전 예약 |
| ACCEPTED | 차감 |
| WRONG_ANSWER | 차감 |
| SYNTAX_ERROR | 차감 |
| RUNTIME_ERROR | 차감 |
| TIME_LIMIT | 차감 |
| MEMORY_LIMIT | 차감 |
| OUTPUT_LIMIT | 차감 |
| SYSTEM_ERROR | 미차감 |
| CANCELLED | 미차감 |

attempt_no는 물리적인 제출 기록 순번이며 실제 차감 횟수와 분리한다.

채점 상태별 차감 및 예약 해제는 후속 서비스 트랜잭션에서 구현한다.

## 9. 인덱스 및 무결성

| 객체 | 목적 |
|---|---|
| uq_game_questions_game_question_271 | 게임과 문제의 복합 외래키 지원 |
| uq_game_attempts_accepted_seq_271 | 경기 내 제출 접수 순서 중복 방지 |
| uq_game_attempts_pending_271 | 동일 참가자의 동시 채점 방지 |
| trg_validate_coding_battle_match_271 | 경기 구성 및 상태, 스냅샷 검증 |
| trg_validate_coding_battle_attempt_271 | 출제 문제 일치 및 채점 결과 검증 |

기존 외래키와 CHECK 제약조건은 유지한다.

출제 문제의 스냅샷 및 확정된 채점 결과의 변경을 차단한다.

승자는 해당 경기 참가자만 등록할 수 있다.

## 10. 랜덤 문제 출제

게임 및 문제 상태가 모두 PUBLISHED이고, 요청 난이도가 일치하는 문제 중 하나를 서버에서 선택한다.

초기 2,000개 규모에서는 ORDER BY RANDOM() LIMIT 1을 사용한다.

문제 조회와 경기 스냅샷 저장은 동일한 트랜잭션에서 수행한다.

기존 문제 풀 인덱스를 활용하며 추가적인 성능 최적화는 실제 부하 측정 후 결정한다.

## 11. 보안 정책

- 모범 답안과 기대 출력은 서버 전용으로 관리한다. 공식 제출 시 필요한 TC 입력값만 전달한다.
- 공개 응답은 PublicCodingProblem 스키마를 사용한다.
- 허용된 공개 필드만 명시적으로 반환한다.
- 원본 CSV는 Git 저장소 외부의 playmate_data 디렉터리에 보관한다.
- 제출 원문 및 경기 결과는 인가된 참가자만 접근하도록 구현한다.
- 브라우저 실행 Origin 격리와 공식 채점 모듈을 사용한다.
- WebSocket 인증과 경기 참가자 인가 검증은 #273 이후 구현한다.

## 12. 마이그레이션 및 롤백

### 마이그레이션

database/sql/080_coding_battle_expand.sql

- 신규 컬럼 7개 추가
- 신규 인덱스 3개 추가
- 신규 트리거 2개 추가
- 기존 게임 행 재사용
- 신규 테이블 0개

### 롤백

database/sql/080_coding_battle_expand_rollback.sql

명시적인 대상 DB 및 사용자 지정이 필요하다.

코딩 배틀 관련 데이터가 존재하면 롤백을 중단한다.

롤백은 기존 구조와 게임 설정을 복원하며 updated_at의 이전 시각까지 복원하지는 않는다.

운영 적용은 DB 담당자 승인, 최신 스키마 대조, 백업 및 점검 시간 확보 후 별도로 진행한다.

## 13. 테스트 환경

| 용도 | 데이터베이스 |
|---|---|
| 기존 스키마 원본 | playmate_migration_176 |
| 코딩 배틀 개발 및 데이터 검증 | playmate_battle_271 |
| 마이그레이션 리허설 | playmate_battle_271_rehearsal |

기존 PostgreSQL Docker 컨테이너를 재사용한다.

## 14. 검증 결과

| 검증 항목 | 결과 |
|---|---|
| 전체 백엔드 회귀 | 1,986 passed |
| 백엔드 실행 제외 | 689 skipped |
| 백엔드 경고 | 1 warning |
| 코딩 배틀 단위 테스트 | 16/16 PASS |
| 문제 데이터 무결성 | 13/13 PASS |
| 경기 및 제출 무결성 | 17/17 PASS |
| PostgreSQL 통합 테스트 | 8/8 PASS |
| 랜덤 문제 출제 | 60/60 PASS |
| 마이그레이션 리허설 | 3/3 PASS |
| 데이터 존재 시 롤백 차단 | PASS |
| 데이터 및 스키마 보존 | PASS |

## 15. 후속 개발 및 제한 사항

- #272: Pyodide 공식 채점 및 실행 Origin 격리
- #273: Redis 매칭 및 WebSocket
- #274: 경기 및 코드 제출 연동
- #275: 제출 횟수 차감, 접수 순서 기반 승패 판정, 전적 관리
- #276: 재접속 및 장애 복구
- #277: AWS 배포 및 운영 DB 적용 준비
- #278: 전체 통합 QA

실제 참가 인원 제한, 제출 횟수 제한, 마감 시각, 경기 종료 결과의 불변성, 동시성 제어는 후속 구현 및 검증이 필요하다.

현재 공개 응답 변환 테스트는 통과했으나 실제 HTTP 및 WebSocket 전송 경로의 비공개 데이터 유출 검증은 아직 수행하지 않았다.

운영 DB에는 변경사항을 적용하지 않았으며 모든 게임 및 문제는 검증 환경에서 DRAFT 상태로 유지한다.