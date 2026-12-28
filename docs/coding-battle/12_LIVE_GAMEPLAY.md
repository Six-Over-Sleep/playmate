# 12. 실시간 대결 및 제출 관리

## 1. 개발 개요

- Issue: #274
- Branch: feature/274-battle-gameplay
- Base: feature/coding-battle
- Version: v0.5

## 2. 구현 범위

### Backend

- 공식 제출 관리 Repository
- 사용자별 유효 제출 최대 3회 검증
- 제출 기회 예약 및 차감
- UUID 기반 요청 멱등성
- 경기 행 잠금 기반 제출 접수 순번 부여
- 동일 사용자 동시 채점 방지
- 서버 기준 시작 및 마감 시간 검증
- Pyodide 실행 결과 서버 검증
- 채점 결과 저장 및 중복 보고 방지
- 채점 예약 만료 처리
- 참가자별 제출 상태 조회
- 상대방 비공개 제출 정보 보호
- Redis Pub/Sub 기반 변경 알림
- 기존 WebSocket 경기 스냅샷 확장

### Frontend

- 실제 공식 제출 REST API 연동
- 브라우저 Python Runner 공식 채점 연동
- 제출 진행률 표시
- 서버 기준 제출 기회 하트 표시
- 상대방 채점 상태 및 남은 기회 표시
- 동일 요청 UUID 재사용
- 결과 보고 실패 시 기존 결과 재사용
- 일반 실행과 공식 제출 구분
- 개발용 데모와 실제 매칭 분리

## 3. 시스템 흐름

1. 사용자 정답 제출
2. FastAPI 세션 및 참가자 권한 검증
3. PostgreSQL 경기 행 잠금 획득
4. 서버 시간 및 제출 기회 검증
5. 제출 기록 생성 및 순번 부여
6. 브라우저에 전체 TC 입력값 전달
7. Pyodide 및 Web Worker 실행
8. 실행 결과 서버 보고
9. 서버 기대 출력 비교
10. PostgreSQL 채점 상태 확정
11. Redis Pub/Sub 변경 알림
12. WebSocket 및 REST 경기 상태 동기화

## 4. REST API

Prefix: /api/coding-battle

| Method | Endpoint | Description |
|---|---|---|
| POST | /matches/{match_id}/submissions | 공식 제출 접수 |
| GET | /matches/{match_id}/submissions/{submission_id} | 본인 제출 상태 조회 |
| POST | /matches/{match_id}/submissions/{submission_id}/report | 채점 결과 보고 |

제출 요청은 request_id와 code를 사용한다.
회원 ID 및 채점 결과는 클라이언트가 직접 결정할 수 없다.

## 5. 제출 정책

| 항목 | 설정 |
|---|---|
| 유효 제출 최대 횟수 | 3회 |
| 물리적 제출 최대 횟수 | 9회 |
| 신규 제출 최소 간격 | 2초 |
| 브라우저 공식 채점 제한 | 180초 |
| 서버 채점 예약 만료 | 210초 |
| Python 코드 최대 길이 | 30000자 |
| 제출 JSON 저장 예산 | 60000 bytes |
| 제출 요청 최대 크기 | 256 KiB |
| 채점 보고 요청 최대 크기 | 3 MiB |
| TC별 stdout 최대 크기 | 32 KiB |

물리적 제출 횟수와 유효 제출 횟수는 구분한다.

## 6. 채점 상태

| 상태 | 차감 정책 |
|---|---|
| QUEUED | 기회 예약 |
| RUNNING | 기회 예약 |
| ACCEPTED | 차감 |
| WRONG_ANSWER | 차감 |
| SYNTAX_ERROR | 차감 |
| RUNTIME_ERROR | 차감 |
| TIME_LIMIT | 차감 |
| MEMORY_LIMIT | 차감 |
| OUTPUT_LIMIT | 차감 |
| SYSTEM_ERROR | 미차감 |
| CANCELLED | 미차감 |

브라우저 실행 방식에서는 실제 메모리 사용량을
신뢰할 수 있는 방식으로 강제 검증하지 못한다.

## 7. 참가자별 실시간 상태

- remaining_attempts
- used_attempts
- can_submit
- submission_pending
- submission_status
- pending_submission_id: 본인에게만 제공

기존 경기 스냅샷을 확장하여 사용한다.
상대방의 코드, 제출 식별자, 비공개 TC 및 실행 출력은
상대방 상태 응답에 포함하지 않는다.

## 8. 데이터베이스

기존 game_attempts 테이블을 재사용한다.

- request_id: 요청 멱등성
- attempt_no: 사용자별 물리적 제출 순번
- accepted_seq: 경기 전체 제출 접수 순번
- judge_status: 채점 상태
- submission: 원본 코드 및 채점 요약
- submitted_at: 서버 기준 접수 시각

신규 테이블 및 추가 DB 마이그레이션은 없다.

## 9. 검증 결과

- 코딩 배틀 백엔드 테스트: 188 PASS
- 프론트엔드 전체 테스트: 209 PASS
- 실제 PostgreSQL 제출 통합 테스트: PASS
- 실제 PostgreSQL 채점 결과 저장: PASS
- 실제 PostgreSQL 동시 커밋 검증: PASS
- 동일 요청 동시 접수: PASS
- 마지막 제출 기회 동시 요청: PASS
- 동시 결과 보고 멱등성: PASS
- 상대방 제출 접근 차단: PASS
- 임시 검증 DB 삭제: PASS
- 기존 DRAFT 문제 2000개 보존: PASS
- Vite Production Build: PASS

## 10. 보안 및 한계

기존 로그인 세션 및 Origin 검증을 재사용한다.
비공개 테스트의 기대 출력과 모범 답안은 서버에 보관한다.
원본 stdout은 DB에 저장하지 않는다.

브라우저 기반 실행 결과는 클라이언트에서 조작될 수 있다.
따라서 서버의 출력 비교는 신뢰 가능한 서버 측 코드 실행과
동일한 보안 수준을 제공하지 않는다.

공식 순위, 금전적 보상, 상금 및 평가 용도로 사용하려면
별도의 신뢰 가능한 격리 채점 서버가 필요하다.

## 11. 후속 작업

- #275: 접수 순번 기반 승패 판정, 경기 종료, 기권, 결과 및 전적
- #276: 재접속, 제출 복구, 연결 종료 및 예약 정리 강화
- #277: AWS 배포 및 운영 환경 활성화
- #278: 실제 사용자 2명 통합 QA 및 부하 검증

정답 제출 완료는 경기 승리를 의미하지 않는다.
최종 승패는 별도 서버 판정으로 확정한다.

실제 브라우저를 사용하는 전체 통합 검증은
AWS 배포 이후 진행한다.
